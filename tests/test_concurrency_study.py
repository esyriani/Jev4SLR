import json
from collections import defaultdict
from decimal import Decimal

import pytest

from scripts.concurrency_trustse import LEVELS, PARENTS, SEED, STUDY_BLOCKS, execution_evidence, schedule
from jev_screening.execution_log import log_path
from scripts.profile_execution import intervals
from scripts.trustse_concurrency_reports import MEASUREMENTS, _scalability, percentile
from scripts.trustse_stability_reports import _native_and_numeric


def test_seeded_blocks_are_complete_and_reproducible():
    identifiers = set()
    for increment, blocks in STUDY_BLOCKS.items():
        rows = schedule(SEED, increment)
        assert schedule(SEED, increment) == rows != schedule(SEED + 1, increment)
        names = {row["experiment_id"] for row in rows}
        assert len(names) == 10 * blocks and identifiers.isdisjoint(names)
        identifiers.update(names)
        for block in range(1, blocks + 1):
            selected = [row for row in rows if row["block"] == block]
            assert [row["block_position"] for row in selected] == list(range(1, 11))
            assert {(row["parent_experiment"], row["concurrency"]) for row in selected} == {
                (parent, level) for parent in PARENTS for level in LEVELS}


def test_overlap_clips_to_window_and_ends_at_shared_boundaries():
    assert intervals([(0, 1), (1, 2), (2, 5), (5, 5)], 0, 4) == (1, 1)
    assert intervals([(0, 4), (2, 3), (3, 6)], 1, 5) == (1.5, 2)


@pytest.mark.parametrize("alteration", ["order", "mixed_concurrency", "over_limit"])
def test_execution_audit_rejects_off_protocol_runs(tmp_path, alteration):
    rows = [{**row, "experiment_input_sha256": "frozen"} for row in schedule(SEED)[:2]]
    events = [{"event": "session_started", "experiment_id": row["experiment_id"], "backend": "openrouter",
               "experiment_input_sha256": "frozen", "configured_concurrency": row["concurrency"]} for row in rows]
    if alteration == "order":
        events.reverse()
    elif alteration == "mixed_concurrency":
        events[0]["configured_concurrency"] += 1
    else:
        events[0]["actual_maximum_in_flight"] = events[0]["configured_concurrency"] + 1
    database = tmp_path / "test.sqlite"
    log_path(database).write_text("\n".join(map(json.dumps, events)), encoding="utf-8")
    with pytest.raises(ValueError, match="frozen plan|randomized block"):
        execution_evidence(database, tmp_path, {"runs": rows})


def test_percentiles_use_observations_with_linear_interpolation():
    assert percentile([], .95) is None
    assert percentile([12], .95) == 12
    assert percentile([10, 1], .95) == pytest.approx(9.55)


def test_recommendation_uses_the_smallest_reliable_near_peak_level():
    tables = defaultdict(list)
    speeds = {1: 4, 2: 9, 4: 10, 8: 10, 16: 30}
    for setup in schedule(SEED):
        level = setup["concurrency"]
        tables["execution-summary"].append({**dict.fromkeys(MEASUREMENTS, 0), **setup, "complete": True,
                        "used_in_scalability": True, "accepted_predictions_per_second": speeds[level],
                        "expected_articles": 30, "accepted": 30, "dispatched": 30, "wall_seconds": 30 / speeds[level],
                        "rate_limit_responses": int(level == 16), "response_cache_hits": 0,
                        "http_latency_ms_median": 100, "http_latency_ms_p95": 150, "cache_token_usage_reported": 0,
                        "response_cache_status_reported": 0, "cost_usd": 3,
                        **{f"{field}_reported_attempts": 30 for field in ("input_tokens", "output_tokens", "cost_usd")}})
    _scalability(tables, "test-build")
    choices = [r for r in tables["scalability-summary"] if r["recommended"]]
    assert len(choices) == 2 and all(r["concurrency"] == 2 and r["speedup"] == pytest.approx(2.25) for r in choices)
    assert all(r["estimated_cost_usd"] == pytest.approx(r["requests"] / 10) for r in tables["benchmark-projections"])


def test_binary_tie_counts_in_policy_screening_agreement_without_changing_native_choice():
    tables = defaultdict(list)
    base = {"ordinal": 1, "request_sha256": "fixed", "reference_decision": "INCLUDE", "evaluation_status": "evaluated",
            "model_returned": "build", "native_choice": "EXCLUDE", "derived_confidence": Decimal("0.00"), "native_confidence": "0.00",
            "probability_include": ".50", "probability_exclude": ".50", "screening_decision": "INCLUDE", "repetition": 1}
    changes = {"derived_confidence": Decimal(".02"), "native_confidence": ".02", "probability_include": ".49", "probability_exclude": ".51",
               "screening_decision": "EXCLUDE", "repetition": 2}
    _native_and_numeric(tables, {"returned_build": "build"}, {"r1": {"a": base}, "r2": {"a": base | changes}},
                        {"a": base}, ("r1", "r2"), 2, policy_screening=True)
    assert tables["decision-stability"][0]["pairwise_agreement"] == 1
    assert tables["decision-stability"][0]["screening_agreement"] == 0
