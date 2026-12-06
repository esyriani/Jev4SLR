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
    ("0.5001", "0.5", "INCLUDE"),
    ("0", "0", "INCLUDE"),
    ("1", "1", "INCLUDE"),
    ("0.9999", "1", "EXCLUDE"),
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


@pytest.mark.parametrize("answers", [
    {},
    {"another_id": {"type": "noul", "noul": 1}},
    {"screening": {"type": "noul", "noul": 1}, "extra": {}},
    {"screening": []},
    {"screening": {"type": "choice", "noul": 1}},
    {"screening": {"type": "noul"}},
    {"screening": {"type": "noul", "noul": "1"}},
    {"screening": {"type": "noul", "noul": True}},
    {"screening": {"type": "noul", "noul": Decimal("1.00000000000000001")}},
    {"screening": {"type": "noul", "noul": Decimal("-0.1")}},
    {"screening": {"type": "noul", "noul": Decimal("NaN")}},
])
def test_invalid_noul_answers(answers):
    with pytest.raises(ResponseError):
        screening.normalize(answers, primitive="noul", threshold=Decimal("0.5"))


@pytest.mark.parametrize("field, value", [
    ("type", "refusal"), ("type", None), ("choice", "include"), ("choice", []), ("choice", None),
    ("confidence", None), ("confidence", Decimal("1.01")), ("confidence", False),
    ("probabilities", None), ("probabilities", [0, 1]), ("probabilities", {"INCLUDE": 1}),
    ("probabilities", {"INCLUDE": 1, "EXCLUDE": 0, "REVIEW": 0}),
    ("probabilities", {"INCLUDE": 1, "EXCLUDE": "0"}),
    ("probabilities", {"INCLUDE": 2, "EXCLUDE": -1}),
    ("probabilities", {"INCLUDE": Decimal("0.6"), "EXCLUDE": Decimal("0.38")}),
    ("probabilities", {"INCLUDE": 0, "EXCLUDE": 1}),
])
def test_invalid_choice_answers(field, value):
    answer = choice_answer()
    answer[field] = value
    with pytest.raises(ResponseError):
        screening.normalize({"screening": answer}, primitive="choice", threshold=Decimal("0.5"))
