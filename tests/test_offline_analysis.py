from decimal import Decimal
from fractions import Fraction
from random import Random

import pytest

from jev_screening import evaluation as policy
from jev_screening.operating_points import OperatingPoint, exact_confidence, nondominated, observed_points
from jev_screening.screening_analysis import confusion, ranking_metrics
from jev_screening.stability import policy_agreement


def test_tied_auroc_matches_pairwise_oracle():
    random = Random(42)
    for labels in ([True] * 10, [False] * 10, [i % 3 == 0 for i in range(500)]):
        scores = [Decimal(random.randrange(11)) / 10 for _ in labels]
        values = list(zip(scores, labels))
        positive = [score for score, label in values if label]
        negative = [score for score, label in values if not label]
        pairs = len(positive) * len(negative)
        expected = sum(2 * (pos > neg) + (pos == neg) for pos in positive for neg in negative) / (2 * pairs) if pairs else None
        result = ranking_metrics(values, brier=True)
        assert result["AUROC"] == expected
        assert result["N_positive"] == len(positive) and result["N_negative"] == len(negative)
        assert result["Brier"] == sum((score - int(label)) ** 2 for score, label in values) / len(values)


@pytest.mark.parametrize("options", [2, 4])
def test_swept_operating_points_match_full_classification_at_each_endpoint(options):
    random = Random(67)
    rows = []
    for i in range(50):
        outcome = ("INCLUDE", "EXCLUDE", "UK")[i % 3]
        row = {"article_id": str(i), "reference_decision": random.choice(("INCLUDE", "EXCLUDE")),
               "choice_options": options, "screening_decision": outcome, "evaluation_status": "evaluated"}
        if options == 2:
            row["derived_confidence"] = Decimal(random.randrange(6)) / 5
        else:
            high = Decimal(random.randrange(25, 101)) / 100
            row.update({f"probability_{key}": str(high if key == "include" else (1 - high) / 3)
                        for key in ("include", "exclude", "maybe_include", "maybe_exclude")})
        rows.append(row)
    confidence = [exact_confidence(row) for row in rows]
    thresholds = {Fraction(0), Fraction(1), *(p for row, p in zip(rows, confidence) if row["screening_decision"] != "UK")}
    expected, last = [], None
    for threshold in sorted(thresholds):
        decisions = tuple("UK" if p < threshold else row["screening_decision"] for row, p in zip(rows, confidence))
        distinct = decisions != last
        if not distinct and threshold != 1:
            continue
        last = decisions
        articles = [{**row, "confusion_category": policy.classify(row["reference_decision"], decision)}
                    for row, decision in zip(rows, decisions)]
        excluded = frozenset(row["article_id"] for row in articles if row["confusion_category"] in ("TN", "FN"))
        correct = frozenset(row["article_id"] for row in articles if row["confusion_category"] == "TN")
        expected.append(OperatingPoint(threshold, confusion(articles), excluded, correct, distinct))
    result = observed_points(rows)
    assert result == expected
    assert nondominated(result) == nondominated(expected)


def test_policy_agreement_uses_binary_ties_and_inclusive_confidence():
    high = policy.decide(".80", ".6")
    low = policy.decide(".20", ".6")
    tie = policy.decide(".5", "0")
    assert high.screening_decision == tie.screening_decision == "INCLUDE"
    assert low.screening_decision == "EXCLUDE"
    rows = [{"native_choice": "EXCLUDE", "screening_decision": result.screening_decision} for result in (tie, low)]
    assert policy_agreement(rows) == {"native_agreement": 1, "directional_agreement": 1,
                                      "screening_agreement": 0, "operational_agreement": 0}
    assert policy_agreement([{"native_choice": "MAYBE_INCLUDE", "screening_decision": "UK"},
                             {"native_choice": "INCLUDE", "screening_decision": high.screening_decision}]) == {
        "native_agreement": 0, "directional_agreement": 1, "screening_agreement": 0, "operational_agreement": 1}
