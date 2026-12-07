from decimal import Decimal

import pytest

from jev_screening import screening
from jev_screening.schemas import ResponseError


def test_requests_preserve_state_and_instructions_with_equivalent_criteria():
    args = {
        "title": "Étude on control",
        "abstract": "A line.\nAnother line.",
        "instructions": "Use `title` and `abstract`.\r\n  Retain when uncertain.\r\n",
        "model": "typesafe/jev-1.14",
    }
    noul = screening.build_request(**args, primitive="noul")
    choice = screening.build_request(**args, primitive="choice")
    for request, primitive in ((noul, "noul"), (choice, "choice")):
        assert request["state"] == {"title": args["title"], "abstract": args["abstract"]}
        assert request["model"] == args["model"]
        assert request["provider"] == {"allow_fallbacks": False}
        assert set(request["questions"]) == {"screening"}
        assert request["questions"]["screening"]["type"] == primitive
        assert request["questions"]["screening"]["instructions"] == args["instructions"]
    yes_no = noul["questions"]["screening"]["criteria"]
    named = choice["questions"]["screening"]["criteria"]
    assert set(yes_no) == {"true", "false"}
    assert named == {"INCLUDE": yes_no["true"], "EXCLUDE": yes_no["false"]}
    assert "full-text screening" in named["INCLUDE"]
    assert "title and abstract screening" in named["EXCLUDE"]


@pytest.mark.parametrize("probability, threshold, decision", [
    ("0.49999999999999999", "0.5", "EXCLUDE"),
    ("0.5000", "0.5", "INCLUDE"),
    ("0", "0", "INCLUDE"),
    ("1", "1", "INCLUDE"),
])
def test_noul_probability_and_threshold_boundary(probability, threshold, decision):
    probability = Decimal(probability)
    prediction = screening.normalize(
        {"screening": {"type": "noul", "noul": probability}},
        primitive="noul", threshold=Decimal(threshold),
    )
    assert prediction.probability_include == prediction.native_noul == probability
    assert prediction.probability_exclude == 1 - probability
    assert prediction.decision == decision
    assert prediction.native_choice is None
    assert prediction.native_confidence is None


def choice_answer(include="0.61", exclude="0.39", choice="INCLUDE"):
    return {
        "type": "choice", "choice": choice,
        "probabilities": {"INCLUDE": Decimal(include), "EXCLUDE": Decimal(exclude)},
        "confidence": Decimal("0.28"),
    }


@pytest.mark.parametrize("include, exclude, native, threshold, decision", [
    ("0.61", "0.39", "INCLUDE", "0.8", "EXCLUDE"),
    ("0.51", "0.50", "INCLUDE", "0.51", "INCLUDE"),
    ("0.49", "0.50", "EXCLUDE", "0.5", "EXCLUDE"),
    ("0.5", "0.5", "EXCLUDE", "0.5", "INCLUDE"),
    ("0.49001", "0.50999", "EXCLUDE", "0.49001", "INCLUDE"),
])
def test_native_choice_distribution_and_confidence_are_independent_of_threshold(
    include, exclude, native, threshold, decision,
):
    answer = choice_answer(include, exclude, native)
    prediction = screening.normalize({"screening": answer}, primitive="choice", threshold=Decimal(threshold))
    assert prediction.probability_include == Decimal(include)
    assert prediction.probability_exclude == Decimal(exclude)
    assert prediction.native_noul is None
    assert prediction.native_choice == native
    assert prediction.native_confidence == answer["confidence"]
    assert prediction.decision == decision


@pytest.mark.parametrize("answers, error", [
    ({"another_id": {"type": "noul", "noul": 1}}, "exactly one answer with ID screening"),
    ({"screening": {"type": "noul", "noul": 1}, "extra": {}}, "exactly one answer with ID screening"),
    ({"screening": []}, "Screening answer must be a JSON object"),
    ({"screening": {"type": "choice", "noul": 1}}, "Expected answer type noul"),
])
def test_invalid_screening_answer_envelope(answers, error):
    with pytest.raises(ResponseError, match=error):
        screening.normalize(answers, primitive="noul", threshold=Decimal("0.5"))


@pytest.mark.parametrize("number, error", [
    (None, "JSON number"), ("1", "JSON number"), (True, "JSON number"),
    (Decimal("1.00000000000000001"), "between 0 and 1"),
    (Decimal("-0.1"), "between 0 and 1"),
    (Decimal("NaN"), "finite"),
])
def test_invalid_noul_probability(number, error):
    answer = {"type": "noul", "noul": number}
    with pytest.raises(ResponseError, match=f"noul must be (?:a )?{error}"):
        screening.normalize({"screening": answer}, primitive="noul", threshold=Decimal("0.5"))


@pytest.mark.parametrize("field, mutations", [
    ("choice", (("include", "requested options"), ([], "requested options"))),
    ("confidence", ((None, "confidence must be a JSON number"), (Decimal("1.01"), "confidence must be between 0 and 1"))),
    ("probabilities", (
        ([0, 1], "JSON object"),
        ({"INCLUDE": 1}, "exactly the requested option keys"),
        ({"INCLUDE": 1, "EXCLUDE": 0, "REVIEW": 0}, "exactly the requested option keys"),
        ({"INCLUDE": 1, "EXCLUDE": "0"}, "probabilities.EXCLUDE must be a JSON number"),
        ({"INCLUDE": 2, "EXCLUDE": -1}, "probabilities.INCLUDE must be between 0 and 1"),
        ({"INCLUDE": Decimal("0.6"), "EXCLUDE": Decimal("0.38")}, "sum to 1 within rounding tolerance"),
        ({"INCLUDE": 0, "EXCLUDE": 1}, "highest probability"),
    )),
])
def test_invalid_choice_answers(field, mutations):
    for value, error in mutations:
        with pytest.raises(ResponseError, match=error):
            screening.normalize({"screening": choice_answer() | {field: value}},
                                primitive="choice", threshold=Decimal("0.5"))
