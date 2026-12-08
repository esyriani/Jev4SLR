from fractions import Fraction as F

import pytest

from jev_screening import consensus, evaluation, exclusion_policy
from scripts.analyze_consensus import gpt_pairs
from scripts.consensus_tables import bounds, matched_rows, pooled_values


def test_expected_counts_keep_fractions_and_use_full_reference_denominators():
    a = evaluation.Confusion(5, 6, 2, 1, 3, 2)
    b = evaluation.Confusion(3, 7, 1, 4, 2, 2)
    actual = consensus.independence(a, b)
    assert actual == evaluation.Confusion(F(5, 3), F(21, 5), F(1, 5), F(4, 9), F(62, 9), F(28, 5))
    assert actual.evaluated == 19
    assert evaluation.metrics(actual)["prefiltering_loss"] == F(4, 81)
    assert evaluation.metrics(actual)["coverage"] == actual.classified / 19
    with pytest.raises(ValueError, match="common class totals"):
        consensus.independence(a, evaluation.Confusion(5, 6, 2, 1, 0, 5))


def test_gpt_consensus_keeps_conflicting_and_both_uk_references_unassigned():
    left = dict(shared_exc="TN", shared_inc="TP", conflict="TN", opposite="FN", both_uk="UK", only_one="UK")
    right = dict(shared_exc="TN", shared_inc="TP", conflict="TP", opposite="TP", both_uk="UK", only_one="TN")
    pairs = gpt_pairs({"COT": left, "SELECTION": right})
    mapped = {p.article_id: (p.reference, p.decision, p.reference_source) for p in pairs}
    assert mapped["shared_exc"][:2] == ("EXCLUDE", "EXCLUDE")
    assert mapped["shared_inc"][:2] == ("INCLUDE", "INCLUDE")
    assert mapped["only_one"][:2] == ("EXCLUDE", "UK")
    assert mapped["opposite"][:2] == ("INCLUDE", "UK")
    assert mapped["conflict"] == (None, "UK", "conflicting_definite_gold")
    assert mapped["both_uk"] == (None, "UK", "both_uk")
    a, b = evaluation.Confusion(1, 2, 0, 1, 0, 2), evaluation.Confusion(3, 2, 0, 0, 0, 1)
    cases = list(consensus.scenarios(pairs, (a, b), positives=3))
    assert len(cases) == 2
    assert {row[2] for row in cases} == {evaluation.Confusion(1, 1, 0, 0, 2, 2)}
    assert {consensus.overlap(row[0], "INCLUDE")["left_only"] for row in cases} == {1, 2}
    assert {(row[1][0].uk_pos, row[1][1].uk_pos) for row in cases} == {(1, 0)}
    assert not list(consensus.scenarios(pairs, (a, b), positives=2))
    with pytest.raises(ValueError, match="same article identifiers"):
        gpt_pairs({"COT": left, "SELECTION": {"both_uk": "UK"}})


def test_missing_invalid_and_uncertain_jev_predictions_stay_in_the_workload():
    a = exclusion_policy.Evidence("a", "INCLUDE", "valid", "EXCLUDE", None, (F(1, 20), F(19, 20)))
    missing = exclusion_policy.Evidence("a", "INCLUDE", "invalid", "EXCLUDE")
    maybe = exclusion_policy.Evidence("b", "EXCLUDE", "valid", "UK", "NATIVE_MAYBE_EXCLUDE")
    refs = {"a": "INCLUDE", "b": "EXCLUDE"}
    full = [exclusion_policy.route(a, F(19, 20), F(9, 10)), exclusion_policy.route(maybe, None, F(0))]
    for other in ([], [exclusion_policy.route(missing, F(1), F(0))]):
        pairs = consensus.jev_pairs(refs, [full, other])
        assert [(p.article_id, p.decision) for p in pairs] == [("a", "UK"), ("b", "UK")]
    with pytest.raises(ValueError, match="reference snapshot disagree"):
        consensus.jev_pairs({"a": "EXCLUDE", "b": "EXCLUDE"}, [full, []])


def test_exact_paired_grid_agrees_with_explicit_routing_and_keeps_pareto_tradeoffs():
    references = {"a": "EXCLUDE", "b": "INCLUDE", "c": "EXCLUDE", "d": "INCLUDE"}
    a = [exclusion_policy.Evidence(key, references[key], "valid", "EXCLUDE", None, (1 - score, score))
         for key, score in zip("abc", (F(9, 10), F(8, 10), F(7, 10)))]
    b = [exclusion_policy.Evidence(key, references[key], "valid", "EXCLUDE", None, (1 - score, score, F(0), F(0)))
         for key, score in zip("abc", (F(7, 10), F(9, 10), F(8, 10)))]
    arms = a, b
    scores = exclusion_policy.PROBABILITY, exclusion_policy.TOP_TWO
    points = list(consensus.paired_points(references, arms, scores))
    assert len(points) == 16
    for point in points:
        routes = [[exclusion_policy.route(row, row.score(score), threshold) for row in arm]
                  for arm, score, threshold in zip(arms, scores, point.thresholds)]
        pairs = consensus.jev_pairs(references, routes)
        explicit = evaluation.Confusion(tn=sum(p.decision == "EXCLUDE" and p.reference == "EXCLUDE" for p in pairs),
                                        fn=sum(p.decision == "EXCLUDE" and p.reference == "INCLUDE" for p in pairs),
                                        uk_pos=sum(p.decision == "UK" and p.reference == "INCLUDE" for p in pairs),
                                        uk_neg=sum(p.decision == "UK" and p.reference == "EXCLUDE" for p in pairs))
        assert point.matrix == explicit
    assert consensus.frontier(points) == {(1, 0), (3, 1)}


def test_unknown_bounds_and_matched_fractional_work_saved_do_not_pick_a_label_split():
    variants = [evaluation.Confusion(2, 1, 0, 1, p, 2 - p) for p in range(3)]
    number, totals = pooled_values([variants, variants])
    assert number == 5
    assert totals["UK_POS"] is None and (totals["UK_POS_min"], totals["UK_POS_max"]) == (0, 4)
    assert totals["prefiltering_loss_min"] == pytest.approx(0.2)
    assert totals["FN"] == 2
    unavailable = bounds([{"MCC": None}, {"MCC": 0.2}])
    assert unavailable["MCC"] is None and unavailable["MCC_defined_cases"] == 1

    initial = consensus.Point((None,), evaluation.Confusion(uk_pos=3, uk_neg=3))
    one = consensus.Point((F(1),), evaluation.Confusion(tn=1, uk_pos=3, uk_neg=2))
    three = consensus.Point((F(0),), evaluation.Confusion(tn=2, fn=1, uk_pos=2, uk_neg=1))
    expected = evaluation.Confusion(tn=F(3, 2), fn=F(1, 4), uk_pos=F(11, 4), uk_neg=F(3, 2))
    targets = dict.fromkeys(("GPT-COT", "GPT-SELECTION", "GPT-Consensus", "GPT-Independence"), [expected])
    matches = matched_rows("review", {"Jev-Consensus": [initial, one, three]}, targets)
    row = next(r for r in matches if r["target"] == "GPT-Independence")
    assert row["max_exclusions_at_FN_budget"] == 1
    assert row["min_FN_at_matched_work_saved"] == 1
    assert not row["dominates_on_rates"]
