import csv
import json
from decimal import Decimal

import httpx
import pytest

from jev_screening import client, experiment_db as store, experiments
from scripts.repeat_trustse import freeze_parent, names, prepare_repetitions, verify_group, verify_requests
from scripts.stability_metrics import decision_stability, distribution_stability, numeric_summary, operational_stability
from scripts.validate_trustse import digest
from scripts import trustse_stability_reports


@pytest.fixture
def historical(research_database, tmp_path):
    path = tmp_path / "cot.txt"
    path.write_text("Screen for literature about software reuse.", encoding="utf-8")
    with store.open_database(research_database) as db:
        db.execute("INSERT INTO Dataset VALUES ('d', 'TRUSTSE')")
        db.execute("INSERT INTO Articles VALUES ('a', 'd', 'Study A', 'Design of software libraries', 'Included', 'Included')")
        db.execute("INSERT INTO Articles VALUES ('b', 'd', 'Study B', 'Ceramic bowls', 'Excluded', 'Excluded')")
        with store.transaction(db):
            store.register_sample(db, "D2", [("b", "EXCLUDE"), ("a", "INCLUDE")],
                                  {"dataset": "TRUSTSE", "stratify_by": "screening", "actual_size": 2})
        store.register_prompt(db, "TRUSTSE", "COT", path, path)
        config = experiments.Config("parent", "TRUSTSE", "D2", "COT", primitive="choice", backend="mock")
        assert experiments.execute(db, research_database, config) == 0
        yield db, research_database


def test_repetition_preserves_order_and_request_bytes_but_has_independent_success(historical):
    db, path = historical
    parent = freeze_parent(db, "parent")
    copies = prepare_repetitions(db, "parent", parent)
    assert list(copies) == names("parent") and len(set(copies.values()) | {parent["experiment_input_sha256"]}) == 6
    assert [row["article_id"] for row in parent["members"]] == ["b", "a"]
    assert all(not experiments.selected_attempts(db, name) for name in copies)
    originals = experiments.selected_attempts(db, "parent")
    callback = []
    for name in copies:
        config = experiments.load_config(db, name)
        assert experiments.execute(db, path, config, on_attempt=lambda key, attempt, _: callback.append((key, attempt))) == 0
        before = experiments.selected_attempts(db, name)
        assert before.keys() == originals.keys()
        for key, attempt in before.items():
            original = originals[key]
            assert attempt["attempt"] == original["attempt"] == attempt["attempt_count"] == original["attempt_count"] == 1
            assert attempt["experiment_id"] == name and original["experiment_id"] == "parent"
            assert attempt["request_json"] == original["request_json"]
            assert attempt["response_json"] == original["response_json"]
        assert experiments.execute(db, path, config, on_attempt=lambda *_: pytest.fail("Resume submitted an accepted attempt")) == 0
    assert callback == [("b", 1), ("a", 1)] * 5
    verify_group(db, "parent", {"historical": parent, "repetitions": copies})
    assert experiments.selected_attempts(db, "parent").keys() == originals.keys()


def test_request_verification_rejects_reordered_articles_changed_bytes_and_reference_leakage(historical):
    db, _ = historical
    parent = freeze_parent(db, "parent")
    requests = experiments.prepare(db, experiments.load_config(db, "parent")).requests
    with pytest.raises(ValueError, match="ordered articles"):
        verify_requests(parent["request_sha256"], dict(reversed(tuple(requests.items()))))
    body = json.loads(requests["a"])
    body["state"]["ScreenedDecision"] = "Included"
    changed = requests | {"a": json.dumps(body).encode()}
    with pytest.raises(ValueError, match="inference payloads"):
        verify_requests(parent["request_sha256"], changed)
    with pytest.raises(ValueError, match="Unexpected inference fields"):
        verify_requests({k: digest(v) for k, v in changed.items()}, changed)


def test_stability_distinguishes_native_direction_and_screening_agreements():
    choices = ["INCLUDE", "MAYBE_INCLUDE", "MAYBE_EXCLUDE", "MAYBE_EXCLUDE", "INCLUDE"]
    stats = decision_stability(choices, 4)
    assert stats["pairwise_agreement"] == .2
    assert stats["directional_agreement"] == .4
    assert stats["screening_agreement"] == .4
    assert stats["modal_categories"] == "INCLUDE|MAYBE_EXCLUDE" and not stats["unanimous"]
    assert decision_stability(["INCLUDE", "EXCLUDE", "MAYBE_INCLUDE", "MAYBE_EXCLUDE"], 4)["normalized_entropy"] == 1


def test_jsd_uses_base_two_and_normalizes_without_rounding_away_differences():
    left, right = (Decimal(".99"), Decimal(0)), (Decimal(0), Decimal(1))
    stats = distribution_stability([left, left, right])
    assert stats["mean_pairwise_jsd"] == pytest.approx(2 / 3)
    assert stats["max_pairwise_jsd"] == 1 and stats["argmax_set_changed"]
    rounded = distribution_stability([left, (Decimal(1), Decimal(0))])
    assert rounded["max_pairwise_jsd"] == 0 and not rounded["identical_distribution"]
    tied = distribution_stability([(Decimal(".5"), Decimal(".5")), left])
    assert tied["argmax_tied"] and tied["argmax_set_changed"]


def test_operational_stability_detects_confidence_crossings_and_missing_repetitions():
    rows = [{"native_choice": "EXCLUDE", "screening_decision": decision, "abstention_reason": reason}
            for decision, reason in [("EXCLUDE", None), ("UK", "LOW_CONFIDENCE_EXCLUDE")]]
    limited = operational_stability(rows, 5)
    assert limited["confidence_only_crossing"] and not limited["native_category_changes"]
    assert limited["always_excluded"] is limited["always_retained"] is None and not limited["complete"]
    assert operational_stability(rows[:1], 1)["operational_agreement"] is None
    assert numeric_summary([None])["defined"] == 0 and numeric_summary([1, None])["sample_stddev"] is None
    assert numeric_summary([0, 2, None])["sample_stddev"] == pytest.approx(2 ** .5)


def test_transport_captures_only_cache_response_headers_without_request_changes(api_body):
    request = b'{"test":true}'

    def respond(incoming):
        assert incoming.content == request and "x-openrouter-cache" not in incoming.headers
        return httpx.Response(200, json=api_body({}), headers={"X-OpenRouter-Cache-Status": "HIT", "Set-Cookie": "private"})

    result = client.submit(request, model=client.DEFAULT_MODEL, timeout=1, transport=httpx.MockTransport(respond))
    assert result.cache_headers == {"x-openrouter-cache-status": "HIT"}
    assert json.loads(result.response_json) == api_body({})


def test_reports_keep_incomplete_repetitions_out_of_complete_statistics(historical, tmp_path, monkeypatch):
    db, database = historical
    parent = freeze_parent(db, "parent")
    copies = prepare_repetitions(db, "parent", parent)
    for name in list(copies)[:2]:
        assert experiments.execute(db, database, experiments.load_config(db, name)) == 0
    group = {"historical": parent, "repetitions": copies, "frozen_threshold": "0.81"}
    monkeypatch.setattr(trustse_stability_reports, "read_manifest", lambda _: {"groups": {"parent": group},
                        "sample_id": "D2", "sample_sha256": "sample-hash"})
    trustse_stability_reports.report(database, tmp_path)

    def read(name):
        with (tmp_path / f"{name}.csv").open(encoding="utf-8", newline="") as source:
            return list(csv.DictReader(source))

    predictions = read("repeated-predictions")
    assert len(predictions) == 10
    assert sum(row["evaluation_status"] == "pending" for row in predictions) == 6
    rows = read("decision-stability")
    assert all(r["observed"] == "2" and r["complete"] == "False" for r in rows if r["level"] == "article")
    assert all(r["articles_complete"] == "0" and r["unanimous"] == "" for r in rows if r["level"] == "summary")
    rows = read("effectiveness-variability")
    assert any(row["complete_repetitions"] == "2" and row["defined"] == "2" for row in rows if row["metric"] == "FN")
    assert all(row["confidence_threshold"] for row in rows)
