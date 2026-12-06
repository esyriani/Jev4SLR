import math
from decimal import Decimal

import pytest

from jev_screening.evaluation import Confusion, classify, decide, metrics


@pytest.mark.parametrize("p,tau,expected,binary,screening", [
    (0, 1, "1", "EXCLUDE", "EXCLUDE"),
    (1, 1, "1", "INCLUDE", "INCLUDE"),
    (0.5, 0, "0", "INCLUDE", "INCLUDE"),
    (0.5, 0.6, "0", "INCLUDE", "UK"),
    (0.95, 0.6, "0.90", "INCLUDE", "INCLUDE"),
    (0.75, 0.6, "0.50", "INCLUDE", "UK"),
    (0.25, 0.6, "0.50", "EXCLUDE", "UK"),
    (0.05, 0.6, "0.90", "EXCLUDE", "EXCLUDE"),
    (0.8, 0.6, "0.60", "INCLUDE", "INCLUDE"),
    (0.2, 0.6, "0.60", "EXCLUDE", "EXCLUDE"),
    ("0.799999999999999999999999999999999", "0.6", "0.599999999999999999999999999999998", "INCLUDE", "UK"),
    ("0.800000000000000000000000000000001", "0.6", "0.600000000000000000000000000000002", "INCLUDE", "INCLUDE"),
])
def test_confidence_and_boundary_policy(p, tau, expected, binary, screening):
    decision = decide(p, tau)
    assert decision.derived_confidence == Decimal(expected)
    assert decision.binary_decision == binary
    assert decision.screening_decision == screening


@pytest.mark.parametrize("p,expected", [(math.nextafter(0.8, 0), "UK"), (math.nextafter(0.8, 1), "INCLUDE")])
def test_adjacent_float_probabilities_are_distinct_at_boundary(p, expected):
    assert decide(p, 0.6).screening_decision == expected


@pytest.mark.parametrize("value", [None, True, "invalid", float("inf"), Decimal("NaN"), -0.01, 1.01])
def test_invalid_probabilities_and_thresholds(value):
    with pytest.raises(ValueError, match="probability_include"):
        decide(value, 0)
    with pytest.raises(ValueError, match="confidence_threshold"):
        decide(0.5, value)


@pytest.mark.parametrize("reference,decision,category", [
    ("INCLUDE", "INCLUDE", "TP"), ("EXCLUDE", "EXCLUDE", "TN"),
    ("EXCLUDE", "INCLUDE", "FP"), ("INCLUDE", "EXCLUDE", "FN"),
    ("INCLUDE", "UK", "UK"), ("EXCLUDE", "UK", "UK"),
])
def test_confusion_categories(reference, decision, category):
    assert classify(reference, decision) == category


def test_confusion_fixture_and_all_metrics():
    matrix = Confusion(8, 12, 3, 2, uk_pos=2, uk_neg=3)
    assert matrix.counts() == {"N": 30, "N_classified": 25, "TP": 8, "TN": 12, "FP": 3, "FN": 2,
                               "UK": 5, "UK_POS": 2, "UK_NEG": 3}
    assert metrics(matrix) == pytest.approx({
        "MCC": 90 / math.sqrt(23100), "balanced_accuracy": 0.8, "precision": 8 / 11, "recall": 0.8,
        "specificity": 0.8, "NPV": 12 / 14, "workload": 16 / 30, "abstention_rate": 5 / 30, "coverage": 25 / 30,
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
                      "specificity": None, "NPV": None, "workload": 1, "abstention_rate": 1, "coverage": 0}
