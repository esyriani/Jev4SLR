import csv
import hashlib
import json
from decimal import Decimal

import pytest

from jev_screening import client, evaluation as policy, evaluation_reports as reports, experiment_db as store, screening
from scripts import sample_articles
from scripts.trustse_validation_reports import _point_thresholds, pool_confusion, ranking_metrics
from scripts.validate_trustse import choose_d1_cutoff, inference_signature, verify_request


def test_disjoint_sampling_reuses_allocator_and_preserves_ordered_d1(research_database, tmp_path):
    with store.open_database(research_database) as db:
        db.execute("INSERT INTO Dataset VALUES ('trust', 'TRUSTSE')")
        db.executemany("INSERT INTO Articles VALUES (?, 'trust', 'Title', ?, ?, ?)",
                       [(f"A{i}", "Abstract" if i < 10 else None, label, label)
                        for i in range(11) for label in ("Included" if i % 2 else "Excluded",)])
    common = ["--input", str(research_database), "--dataset", "TRUSTSE", "--require-complete-text",
              "--stratify-by", "screening"]
    d1, d2, repeat = (tmp_path / name for name in ("d1.csv", "d2.csv", "repeat.csv"))
    assert sample_articles.main([*common, "--size", "2", "--sample-id", "D1", "--output", str(d1)]) == 0
    args = [*common, "--size", "4", "--seed", "43", "--exclude-sample", "D1"]
    assert sample_articles.main([*args, "--sample-id", "D2", "--output", str(d2)]) == 0
    assert sample_articles.main([*args, "--output", str(repeat)]) == 0
    assert d2.read_bytes() == repeat.read_bytes()
    with store.open_database(research_database, writable=False) as db:
        members = [{row["article_id"] for row in store.sample_references(db, name)} for name in ("D1", "D2")]
        assert len(members[0]) == 2 and len(members[1]) == 4 and not members[0] & members[1]
        assert store.sample_composition(db, "D2") == {"INCLUDE": 2, "EXCLUDE": 2}
        with d1.open(encoding="utf-8") as file:
            assert [row["article_id"] for row in store.sample_references(db, "D1")] == [
                row["article_id"] for row in csv.DictReader(file)]
    metadata = json.loads(d2.with_suffix(".json").read_bytes())
    assert metadata["excluded_article_ids"] == sorted(members[0])
    assert metadata["sample_sha256"] == hashlib.sha256(d2.read_bytes()).hexdigest()
    assert metadata["source_population_sha256"] == json.loads(repeat.with_suffix(".json").read_bytes())["source_population_sha256"]


def test_frozen_cutoff_minimizes_d1_workload_and_breaks_ties_by_smaller_cutoff():
    def example(tau, fn, retention, workload):
        return {"confidence_threshold": Decimal(tau), "FN": fn, "retention_recall": retention, "workload": workload}
    rows = [example(".40", 0, 1, .9), example(".31", 0, 1, .8), example(".30", 0, 1, .8), example(".20", 1, .9, .1)]
    assert choose_d1_cutoff(rows) == rows[2]
    assert choose_d1_cutoff(rows[-1:]) is None
    assert _point_thresholds({"Jev-Binary": {"selected_threshold": "0.30"}}, "Jev-Binary")["frozen"] == Decimal(".30")
    assert _point_thresholds({"Jev-Binary": {"selected_threshold": "0.00"}}, "Jev-Binary")["frozen"] == Decimal(0)
    assert "frozen" not in _point_thresholds({"Jev-Binary": {"selected_threshold": None}}, "Jev-Binary")
    assert policy.decide(".40", _point_thresholds({"Jev-Binary": {"selected_threshold": "0.30"}}, "Jev-Binary")["frozen"]).screening_decision == "UK"


def test_only_article_text_changes_the_configuration_fingerprint_as_allowed():
    kwargs = dict(instructions="Frozen protocol", primitive="choice", model=client.DEFAULT_MODEL, choice_options=4)
    first = screening.build_request(title="D1 article", abstract="Abstract", **kwargs)
    second = screening.build_request(title="D2 article", abstract="Different abstract", **kwargs)
    signature = inference_signature(screening.encode_request(first))
    ref = {"article_id": "A2", "Title": "D2 article", "Abstract": "Different abstract", "ScreenedDecision": "Included"}
    verify_request(screening.encode_request(second), ref, signature)
    second["questions"]["screening"]["criteria"]["MAYBE_EXCLUDE"] = "Different"
    with pytest.raises(ValueError, match="Unfrozen inference"):
        verify_request(screening.encode_request(second), ref, signature)
    second["state"]["reference_decision"] = "INCLUDE"
    with pytest.raises(ValueError, match="unexpected fields"):
        inference_signature(screening.encode_request(second))


def test_ranking_ties_average_precision_and_brier():
    scores = [(Decimal(value), label) for value, label in ((".9", True), (".6", False), (".6", True), (".3", False))]
    result = ranking_metrics(scores, brier=True)
    assert result["AUROC"] == .875 and result["average_precision"] == pytest.approx(5 / 6)
    assert result["Brier"] == Decimal(".155")
    unsupported = ranking_metrics(scores[:1], brier=True)
    assert unsupported["AUROC"] is None and unsupported["average_precision"] is None
    assert unsupported["Brier"] == Decimal(".01")
    assert ranking_metrics([], brier=True)["Brier"] is None


def _report(articles, **changes):
    context = dict(dataset="TRUSTSE", backend="mock", model="typesafe/jev-1.14", primitive="choice",
                   choice_options=2, prompt="COT", prompt_sha256="prompt-sha", reference_source="Articles.ScreenedDecision",
                   evaluation_policy="binary", confidence_threshold=Decimal(".4"))
    rows = [dict(article_id=key, confusion_category=category, reference_decision=ref, model_returned="same-build",
                 evaluation_status="evaluated") for key, category, ref in articles]
    return reports.Report({**context, **changes}, rows)


def test_pooling_recomputes_metrics_from_disjoint_article_counts():
    left = _report([("A", "TP", "INCLUDE"), ("B", "FP", "EXCLUDE")])
    right = _report([("C", "FN", "INCLUDE"), ("D", "TN", "EXCLUDE"), ("E", "UK", "INCLUDE")])
    matrix = pool_confusion(left, right)
    assert matrix == policy.Confusion(tp=1, tn=1, fp=1, fn=1, uk_pos=1)
    assert policy.metrics(matrix)["MCC"] == 0
    assert policy.metrics(matrix)["retention_recall"] == pytest.approx(2/3)
    with pytest.raises(ValueError, match="distinct articles"):
        pool_confusion(left, left)
    with pytest.raises(ValueError, match="incompatible"):
        pool_confusion(left, _report(right.articles[:0], prompt_sha256="different"))
