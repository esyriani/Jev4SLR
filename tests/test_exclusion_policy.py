from dataclasses import replace
from fractions import Fraction as F

import pytest

from jev_screening import evaluation, exclusion_policy as policy
from jev_screening.operating_points import nondominated


def prediction(article_id, include, exclude, *, choice="EXCLUDE", reference="EXCLUDE", uncertain=None, status="ok"):
    row = {"article_id": article_id, "probability_include": include, "probability_exclude": exclude,
           "native_choice": choice, "reference_decision": reference, "execution_status": status}
    if uncertain is not None:
        row["probability_maybe_include"], row["probability_maybe_exclude"] = uncertain
    return policy.from_prediction(row, 2 if uncertain is None else 4)


def test_native_score_formulas_and_affine_equivalence():
    item = prediction("four", ".10", ".45", uncertain=(".21", ".24"))
    assert {name: item.score(name) for name in policy.FORMULAS[4]} == {
        policy.PROBABILITY: F(".45"), policy.CONFIDENCE: F(4, 15),
        "inclusion_exclusion_margin": F(".35"), policy.TOP_TWO: F(".21"),
        "directional_margin": F(".38"), "non_exclusion_margin": F(".14")}
    for articles, options in (([item, prediction("other", ".2", ".4", uncertain=(".2", ".2"))], 4),
                              ([prediction("binary", ".1", ".91"), prediction("normal", ".2", ".8")], 2)):
        probability = policy.observed_points(articles, policy.PROBABILITY)
        confidence = policy.observed_points(articles, policy.CONFIDENCE)
        for left, right in zip(probability[:-1], confidence[:-1]):
            assert right.point.threshold == policy.confidence_equivalent(left.point.threshold, options)
            assert left.excluded == right.excluded
        assert probability[-1].excluded == confidence[-1].excluded == frozenset()
    rounded = prediction("rounding", ".1", ".91")
    assert rounded.score(policy.CONFIDENCE) == F(".82")
    assert evaluation.decide(".1", "0").derived_confidence == F(".80")


def test_inclusive_negative_threshold_keeps_ties_and_both_maybes_are_retained():
    articles = [prediction("tie-a", ".30", ".31", uncertain=(".25", ".14")),
                prediction("tie-b", ".30", ".31", uncertain=(".25", ".14"), reference="INCLUDE"),
                prediction("could-include", ".05", ".08", uncertain=(".85", ".02"), choice="MAYBE_INCLUDE"),
                prediction("could-exclude", ".05", ".08", uncertain=(".02", ".85"), choice="MAYBE_EXCLUDE")]
    points = policy.observed_points(articles, "non_exclusion_margin")
    assert [row.point.threshold for row in points] == [F("-.24"), None]
    exact = points[0]
    assert exact.excluded == {"tie-a", "tie-b"} and exact.point.matrix.fn == 1
    assert exact.point.matrix.uk_neg == 2
    assert {row.reason for row in exact.rows[2:]} == {"NATIVE_MAYBE_INCLUDE", "NATIVE_MAYBE_EXCLUDE"}
    assert not policy.evaluate(articles, "non_exclusion_margin", F("-.239999999")).excluded


def test_binary_zero_cutoff_route_preserves_include_and_separates_execution_failures():
    articles = [prediction("native-exclude-tie", ".50", ".50", reference="INCLUDE"),
                prediction("weak-include", ".52", ".48", choice="INCLUDE"),
                prediction("missing", None, None, status=None),
                prediction("failed", ".01", ".99", status="error", reference="INCLUDE"),
                prediction("invalid", ".01", ".13", reference="INCLUDE"),
                prediction("pending", None, None, status="running"),
                prediction("no-reference", ".02", ".98", reference=None)]
    outcome = policy.evaluate(articles, policy.PROBABILITY, F(".90"))
    assert outcome.excluded == {"no-reference"}
    assert [row.route for row in outcome.rows[:2]] == ["human_validation", "human_validation"]
    assert evaluation.decide(".52", ".80").screening_decision == evaluation.UK
    metrics = outcome.metrics()
    assert (metrics["TP"], metrics["FP"], metrics["UK"], metrics["N_unevaluated"]) == (1, 1, 0, 5)
    assert [metrics[f"N_{key}"] for key in ("missing", "failed", "invalid", "pending")] == [1, 1, 1, 1]
    assert metrics["N_retained_without_valid_prediction"] == 4
    assert metrics["N_automatic_exclusions_without_reference"] == 1
    assert metrics["work_saved"] == 0 and metrics["corpus_work_saved"] == pytest.approx(1 / 7)
    with pytest.raises(ValueError, match="complete predictions"):
        policy.best_zero_fn(policy.observed_points(articles, policy.PROBABILITY))


def test_operating_points_and_transfer_preserve_observed_boundaries_and_fallback():
    first = [prediction("correct", ".1", ".9"), prediction("wrong", ".2", ".8", reference="INCLUDE"),
             prediction("right-tied", ".2", ".8"), prediction("retain", ".55", ".45", choice="INCLUDE", reference="INCLUDE")]
    second = [prediction("correct-transfer", ".05", ".95"), prediction("wrong-transfer", ".1", ".9", reference="INCLUDE")]
    points = policy.observed_points(first, policy.PROBABILITY)
    assert [point.point.threshold for point in points] == [F(".8"), F(".9"), None]
    frontier = nondominated([result.point for result in points], include_no_prefiltering=True)
    assert {p.threshold for p in frontier} == {F(".8"), F(".9")}
    source, target = policy.transfer(points, second, policy.PROBABILITY)
    assert source.point.threshold == target.point.threshold == F(".9")
    assert source.excluded == {"correct"} and target.point.matrix.fn == 1
    assert target.excluded == {"correct-transfer", "wrong-transfer"}
    train, test = policy.transfer(policy.observed_points(second, policy.PROBABILITY), first, policy.PROBABILITY)
    assert train.point.threshold == test.point.threshold == F(".95") and not test.excluded
    infeasible = [prediction("wrong-first", ".1", ".9", reference="INCLUDE"),
                  prediction("right-lower", ".2", ".8"), first[-1]]
    options = policy.observed_points(infeasible, policy.PROBABILITY)
    fallback, applied = policy.transfer(options, second, policy.PROBABILITY)
    assert fallback.point.threshold is None and not applied.excluded
    assert fallback.point.matrix.tp == 1
    assert None in {point.threshold for point in nondominated([r.point for r in options], include_no_prefiltering=True)}
    identical = replace(source, point=replace(source.point, threshold=F(".89")))
    assert policy.best_zero_fn([source, identical]).point.threshold == F(".89")
