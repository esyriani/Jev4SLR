import json
from decimal import Decimal
from fractions import Fraction

import pytest

from jev_screening import evaluation, exclusion_policy, experiments
from scripts.analyze_cross_slr import COHORTS, TRANSFER_COHORTS, UNKNOWN_GOLD, _native, aggregate, matched_comparisons, populations
from scripts.prepare_cross_slr import aggregate_baselines


def test_cross_review_pooling_preserves_unknown_gold_counts():
    left = evaluation.Confusion(tp=2, tn=5, fp=1, fn=1, uk_pos=1, uk_neg=1)
    right = evaluation.Confusion(tp=8, tn=18, fp=4, fn=1, uk_pos=1, uk_neg=4)
    rows = [{"family": "GPT-4-Turbo", "configuration": "COT", "execution_coverage": None,
             **matrix.counts(), **evaluation.metrics(matrix)} for matrix in (left, right)]
    for key in UNKNOWN_GOLD:
        rows[1][key] = None
    pooled, stats = aggregate(rows, "both_reviews")
    measures = {row["metric"]: row for row in stats}
    expected = evaluation.Confusion(10, 23, 5, 2, 2, 5)
    assert pooled["MCC"] == pytest.approx(evaluation.metrics(expected)["MCC"])
    assert pooled["UK"] == 7 and pooled["work_saved"] == pytest.approx(25 / 47)
    assert pooled["UK_POS"] is pooled["prefiltering_loss"] is pooled["execution_coverage"] is None
    assert measures["prefiltering_loss"]["datasets_defined"] == 1
    assert measures["prefiltering_loss"]["macro_mean"] is None
    assert measures["MCC"]["IQR"] > 0


def test_matching_uses_study_specific_budget_and_preserves_uk_uncertainty():
    items = [
        exclusion_policy.Evidence(str(i), label, "valid", decision, probabilities=(1 - p, p))
        for i, (label, decision, p) in enumerate((
            ("EXCLUDE", "EXCLUDE", Fraction("0.95")), ("EXCLUDE", "EXCLUDE", Fraction("0.93")),
            ("INCLUDE", "EXCLUDE", Fraction("0.92")), ("INCLUDE", "INCLUDE", Fraction("0.3")),
        ))
    ]
    score = exclusion_policy.PROBABILITY
    frozen = exclusion_policy.evaluate(items, score, "0.94")
    points = exclusion_policy.observed_points(items, score)
    base, _ = aggregate_baselines({"COT": {"TP": 1, "TN": 1, "FP": 0, "FN": 1, "UK": 1}}, 2, 2)
    observed, retro = matched_comparisons({"dataset": "fixture", "configuration": "Jev-Binary"}, points, frozen,
                                         [{**base, "configuration": "COT", "exclusions": 2}])
    assert observed["jev_exclusions"] == 1 and not observed["jev_dominates_on_FN_counts"]
    assert (retro["zero_FN_exclusions"], retro["max_exclusions_at_historical_FN"], retro["historical_FN"]) == (2, 3, 1)
    assert retro["min_FN_at_historical_work_saved"] == 0
    assert retro["jev_rate_dominance_robust_to_historical_UK_split"]


def test_response_audit_checks_native_probabilities_and_recorded_usage(api_body):
    config = experiments.Config("Jev-Binary", "test", "test", "COT", primitive="choice")
    raw = api_body({"type": "choice", "choice": "EXCLUDE", "probabilities": {"INCLUDE": .04, "EXCLUDE": .96},
                   "confidence": .92})
    row = {"response_json": json.dumps(raw), "model_returned": raw["model"], "response_id": raw["id"],
           "provider": raw["provider"], "input_tokens": 475, "output_tokens": 0, "cost_usd": Decimal(".00001995"),
           "probability_include": ".04", "probability_exclude": ".96", "native_confidence": ".92", "native_choice": "EXCLUDE",
           "native_noul": None, "probability_maybe_include": None, "probability_maybe_exclude": None,
           "predicted_decision": "EXCLUDE"}
    assert _native(row, config, raw["model"]) == raw["id"]
    for field, value in (("probability_exclude", ".97"), ("output_tokens", 1)):
        with pytest.raises(ValueError, match=field):
            _native({**row, field: value}, config, raw["model"])


def test_population_groups_preserve_legacy_scope_and_separate_transfer_reviews():
    assert populations(COHORTS) == {"both_reviews": ("TRUSTSE", "BEHAVE"), "without_TRUSTSE": ("BEHAVE",)}
    all_cohorts = COHORTS | TRANSFER_COHORTS
    five = populations(all_cohorts)
    assert five["all_reviews"] == tuple(all_cohorts)
    assert five["without_TRUSTSE"] == ("BEHAVE", *TRANSFER_COHORTS)
    assert five["new_reviews"] == tuple(TRANSFER_COHORTS)
    assert sum(all_cohorts[review][0] for review in five["new_reviews"]) == 690
