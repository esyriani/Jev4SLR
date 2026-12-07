import math
from decimal import Decimal
from fractions import Fraction

import pytest

from jev_screening.evaluation import Confusion, choice_confidence, classify, confidence_tolerance, decide, decide_categorical, metrics
from jev_screening.screening import FOUR_CHOICE_CRITERIA


@pytest.mark.parametrize("direction, cases", [
    ("INCLUDE", ((.5, 0, "0", "INCLUDE"), (.5, .6, "0", "UK"),
                 (.75, .6, ".5", "UK"), (.8, .6, ".6", "INCLUDE"), (1, 1, "1", "INCLUDE"))),
    ("EXCLUDE", ((.25, .6, ".5", "UK"), (.2, .6, ".6", "EXCLUDE"), (0, 1, "1", "EXCLUDE"))),
])
def test_binary_policy_matches_choice_margin_and_applies_confidence_gate(direction, cases):
    for p, threshold, confidence, screening in cases:
        decision = decide(p, threshold)
        expected_reason = f"LOW_CONFIDENCE_{direction}" if screening == "UK" else None
        assert decision.binary_decision == direction, (p, threshold)
        assert (decision.screening_decision, decision.abstention_reason) == (screening, expected_reason), (p, threshold)
        include = Decimal(str(p))
        assert decision.derived_confidence == Decimal(confidence), p
        assert choice_confidence({"INCLUDE": include, "EXCLUDE": 1 - include}) == Decimal(confidence), p


def test_adjacent_float_probabilities_are_distinct_at_boundary():
    assert decide(math.nextafter(0.8, 0), 0.6).screening_decision == "UK"
    assert decide(math.nextafter(0.8, 1), 0.6).screening_decision == "INCLUDE"


def test_binary_policy_preserves_precision_beyond_decimal_context_at_boundary():
    below = decide("0.799999999999999999999999999999999", "0.6")
    above = decide("0.800000000000000000000000000000001", "0.6")
    assert (below.binary_decision, below.screening_decision) == ("INCLUDE", "UK")
    assert below.derived_confidence == Decimal("0.599999999999999999999999999999998")
    assert (above.binary_decision, above.screening_decision) == ("INCLUDE", "INCLUDE")
    assert above.derived_confidence == Decimal("0.600000000000000000000000000000002")


@pytest.mark.parametrize("choice,values,threshold,confidence,expected,reason", [
    ("INCLUDE", (".40", ".20", ".25", ".15"), None, Fraction(1, 5), "INCLUDE", None),
    ("EXCLUDE", (".20", ".40", ".25", ".15"), None, Fraction(1, 5), "EXCLUDE", None),
    ("MAYBE_INCLUDE", ("0", "0", "1", "0"), "1", Fraction(1), "UK", "NATIVE_MAYBE_INCLUDE"),
    ("MAYBE_EXCLUDE", ("0", "0", "0", "1"), "1", Fraction(1), "UK", "NATIVE_MAYBE_EXCLUDE"),
    ("INCLUDE", (".40", ".20", ".25", ".15"), ".21", Fraction(1, 5), "UK", "LOW_CONFIDENCE_INCLUDE"),
    ("EXCLUDE", (".20", ".40", ".25", ".15"), ".21", Fraction(1, 5), "UK", "LOW_CONFIDENCE_EXCLUDE"),
    ("INCLUDE", (".40", ".20", ".25", ".15"), ".20", Fraction(1, 5), "INCLUDE", None),
    ("EXCLUDE", (".25", ".25", ".25", ".25"), "0", Fraction(0), "EXCLUDE", None),
    ("MAYBE_EXCLUDE", (".40", ".10", ".10", ".40"), None, Fraction(1, 5), "UK", "NATIVE_MAYBE_EXCLUDE"),
    ("INCLUDE", ("1", "0", "0", "0"), "1", Fraction(1), "INCLUDE", None),
    ("EXCLUDE", (".1", ".6", ".1", ".2"), ".46666666666666666666666666667", Fraction(7, 15), "UK", "LOW_CONFIDENCE_EXCLUDE"),
])
def test_four_way_categorical_decisions(choice, values, threshold, confidence, expected, reason):
    distribution = dict(zip(FOUR_CHOICE_CRITERIA, map(Decimal, values)))
    decision, exact = decide_categorical(choice, distribution, None if threshold is None else Decimal(threshold))
    assert exact == confidence == choice_confidence(distribution)
    assert decision.binary_decision is None
    assert (decision.screening_decision, decision.abstention_reason) == (expected, reason)


@pytest.mark.parametrize("choice,values", [
    ("EXCLUDE", (".4", ".2", ".2", ".2")),
    ("OTHER", (".25", ".25", ".25", ".25")),
    ("INCLUDE", (".4", ".2", ".2", ".3")),
    ("INCLUDE", (".4", ".2", ".4", "-.01")),
    ("INCLUDE", (".245", ".245", ".245", ".245")),
    ("INCLUDE", (".4", ".6")),
])
def test_four_way_rejects_invalid_native_distribution(choice, values):
    with pytest.raises(ValueError):
        decide_categorical(choice, dict(zip(FOUR_CHOICE_CRITERIA, map(Decimal, values))), None)


def test_invalid_four_way_threshold_is_rejected_for_native_maybes():
    distribution = dict(zip(FOUR_CHOICE_CRITERIA, map(Decimal, ("0", "0", "1", "0"))))
    with pytest.raises(ValueError, match="confidence_threshold"):
        decide_categorical("MAYBE_INCLUDE", distribution, Decimal("NaN"))


def test_choice_confidence_rounding_tolerances():
    assert confidence_tolerance(2) == Fraction(15, 1000)
    assert confidence_tolerance(4) == Fraction(7, 600)


@pytest.mark.parametrize("value", [None, True, "invalid", float("inf"), Decimal("NaN"), -0.01, 1.01])
def test_invalid_probabilities_and_thresholds(value):
    with pytest.raises(ValueError, match="probability_include"):
        decide(value, 0)
    with pytest.raises(ValueError, match="confidence_threshold"):
        decide(0.5, value)


def test_confusion_categories():
    decisions = ("INCLUDE", "EXCLUDE", "UK")
    assert {ref: tuple(classify(ref, decision) for decision in decisions) for ref in decisions[:2]} == {
        "INCLUDE": ("TP", "FN", "UK"),
        "EXCLUDE": ("FP", "TN", "UK"),
    }


def test_confusion_fixture_and_all_metrics():
    matrix = Confusion(8, 12, 3, 2, uk_pos=2, uk_neg=3)
    assert matrix.counts() == {"N": 30, "N_classified": 25, "TP": 8, "TN": 12, "FP": 3, "FN": 2,
                               "UK": 5, "UK_POS": 2, "UK_NEG": 3, "N_positive": 12, "N_negative": 18}
    assert metrics(matrix) == pytest.approx({
        "MCC": 90 / math.sqrt(23100), "balanced_accuracy": 0.8, "precision": 8 / 11, "recall": 0.8,
        "specificity": 0.8, "NPV": 12 / 14, "workload": 16 / 30, "abstention_rate": 5 / 30, "coverage": 25 / 30,
        "retention_recall": 10 / 12,
        "negative_exclusion_rate": 12 / 18,
        "workload_reduction": 14 / 30,
        "work_saved": 14 / 30, "prefiltering_loss": 2 / 12, "classification_loss": 2 / 10,
        "correctly_excluded_fraction": 12 / 30, "exclusion_error_rate": 2 / 14,
        "human_validation_fraction": 11 / 30, "human_screening_fraction": 5 / 30,
    })
    classified_only = metrics(Confusion(8, 12, 3, 2))
    assert {k: metrics(matrix)[k] for k in ("MCC", "balanced_accuracy", "precision", "recall", "specificity", "NPV")} == {
        k: classified_only[k] for k in ("MCC", "balanced_accuracy", "precision", "recall", "specificity", "NPV")}


@pytest.mark.parametrize("matrix,expected", [
    (Confusion(tp=2, tn=3), {"MCC": 1, "balanced_accuracy": 1, "precision": 1, "recall": 1, "specificity": 1, "NPV": 1}),
    (Confusion(fp=2, fn=3), {"MCC": -1, "balanced_accuracy": 0, "precision": 0, "recall": 0, "specificity": 0, "NPV": 0}),
    (Confusion(tp=2, fp=3), {"MCC": None, "balanced_accuracy": 0.5, "precision": 0.4, "recall": 1, "specificity": 0, "NPV": None}),
    (Confusion(tn=3, fn=2), {"MCC": None, "balanced_accuracy": 0.5, "precision": None, "recall": 0, "specificity": 1, "NPV": 0.6}),
    (Confusion(tn=3, fp=1), {"MCC": None, "balanced_accuracy": None, "precision": 0, "recall": None, "specificity": 0.75, "NPV": 1}),
    (Confusion(tp=3, fn=1), {"MCC": None, "balanced_accuracy": None, "precision": 1, "recall": 0.75, "specificity": None, "NPV": 0}),
])
def test_metrics_for_degenerate_binary_matrices(matrix, expected):
    measured = metrics(matrix)
    assert {name: measured[name] for name in expected} == expected


def test_no_evaluated_and_all_unknown_populations():
    assert all(value is None for value in metrics(Confusion()).values())
    result = metrics(Confusion(uk_pos=2, uk_neg=3))
    assert result == {"MCC": None, "balanced_accuracy": None, "precision": None, "recall": None,
                      "specificity": None, "NPV": None, "workload": 1, "abstention_rate": 1, "coverage": 0,
                      "retention_recall": 1, "negative_exclusion_rate": 0, "workload_reduction": 0, "work_saved": 0,
                      "prefiltering_loss": 0, "classification_loss": None, "correctly_excluded_fraction": 0,
                      "exclusion_error_rate": None, "human_validation_fraction": 0, "human_screening_fraction": 1}
    assert metrics(Confusion(tn=1, uk_neg=1))["retention_recall"] is None
