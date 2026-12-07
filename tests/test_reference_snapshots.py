import csv
import json

import pytest

from jev_screening import (evaluation_reports as reports, experiment_db as store, experiments, reference_snapshots as snapshots,
                           research, screening, screening_protocols)
from jev_screening.cli import main


@pytest.fixture
def registered(research_database, tmp_path):
    protocol = tmp_path / "protocol.txt"
    protocol.write_text("Screen studies of model-driven development.", encoding="utf-8")
    with store.open_database(research_database) as db:
        with store.transaction(db):
            db.execute("INSERT INTO Dataset VALUES ('new', 'OTHER-SLR')")
            db.executemany("INSERT INTO Articles VALUES (?, 'new', ?, ?, ?, ?)", [
                ("1", "Study one", "A first abstract.", "Included", "Excluded"),
                ("2", "Study two", "A second abstract.", "Excluded", "Included"),
            ])
            store.register_sample(db, "sample", [("2", "INCLUDE"), ("1", "EXCLUDE")],
                                  {"dataset": "OTHER-SLR", "stratify_by": "final", "actual_size": 2})
        store.register_prompt(db, "OTHER-SLR", "protocol", protocol, protocol)
    return research_database


def execute(path):
    with store.open_database(path) as db:
        config = experiments.Config("run", "OTHER-SLR", "sample", "protocol", backend="mock")
        assert experiments.execute(db, path, config) == 0


def capture(path, db, basis="screening"):
    return snapshots.capture_dataset(db, "OTHER-SLR", basis, "documented stage", path, None)


def test_capture_dataset_before_experiment_registry_exists(research_database, tmp_path):
    with research.connect(research_database, writable=True) as db:
        db.execute("INSERT INTO Dataset VALUES ('new', 'OTHER-SLR')")
    before = research_database.read_bytes()
    output = tmp_path / "reference.json"
    assert main(["capture-reference", "--database", str(research_database), "--dataset", "OTHER-SLR",
                 "--dataset-version", "test-release", "--output", str(output)]) == 0
    assert snapshots.load(output).dataset_version == "test-release"
    assert research_database.read_bytes() == before


def test_snapshot_freezes_labels_and_text_and_dataset_identity_survives_inference(registered):
    with store.open_database(registered, writable=False) as db:
        before = capture(registered, db)
    disk = registered.read_bytes()
    execute(registered)
    assert registered.read_bytes() != disk
    with store.open_database(registered) as db:
        assert capture(registered, db).dataset_sha256 == before.dataset_sha256
        original = reports.evaluate(db, "run", include_text=True, reference_mode="reproduce")
        assert original.summary["reference_snapshot_sha256"]
        assert original.summary["reference_source"] == "Articles.ScreenedDecision"
        assert original.summary["N_automatic_exclusions"] == original.summary["TN"] + original.summary["FN"]
        assert original.summary["corpus_workload"] == original.summary["workload"]
        assert [row["article_id"] for row in original.articles] == ["2", "1"]
        db.execute("UPDATE Articles SET Title='Edited manuscript', ScreenedDecision='Excluded' WHERE Key='1'")
        assert capture(registered, db).dataset_sha256 != before.dataset_sha256
        assert reports.evaluate(db, "run", include_text=True, reference_mode="reproduce") == original
        with pytest.raises(ValueError, match="differs from its frozen content"):
            experiments.prepare(db, experiments.load_config(db, "run"))


def test_reevaluation_explicitly_changes_reference_stage_and_rejects_content_edits(registered, tmp_path):
    execute(registered)
    path = tmp_path / "revised.json"
    output = tmp_path / "reevaluated"
    assert main(["capture-reference", "--database", str(registered), "--dataset", "OTHER-SLR", "--basis", "final",
                 "--output", str(path)]) == 0
    before = registered.read_bytes()
    args = ["--database", str(registered), "--experiment", "run", "--reference-snapshot", str(path)]
    assert main(["reproduce", *args]) == 1
    assert main(["reevaluate", *args, "--output", str(output)]) == 0
    assert registered.read_bytes() == before
    with (output / "summary.csv").open(newline="", encoding="utf-8-sig") as file:
        revised, = csv.DictReader(file)
    assert revised["reference_source"] == "Articles.FinalDecision" and revised["reference_mode"] == "reevaluate"
    with store.open_database(registered) as db:
        original = reports.evaluate(db, "run", reference_mode="reproduce")
        assert revised["predictions_sha256"] == original.summary["predictions_sha256"]
        assert revised["references_sha256"] != original.summary["references_sha256"]
        assert revised["evaluation_sha256"] != original.summary["evaluation_sha256"]
        db.execute("UPDATE Articles SET Abstract='Edited text.' WHERE Key='2'")
        changed = capture(registered, db)
        with pytest.raises(ValueError, match="Article content changed.*2"):
            reports.evaluate(db, "run", reference_snapshot=changed, reference_mode="reevaluate")


def test_legacy_reproduction_requires_trusted_archive_and_recovers_archived_raw_labels(registered, tmp_path):
    execute(registered)
    with store.open_database(registered) as db:
        metadata = json.loads(store.sample_record(db, "sample")["metadata_json"])
        del metadata["reference_snapshot"]
        db.execute("UPDATE jev_samples SET metadata_json=? WHERE sample_id='sample'", (json.dumps(metadata),))
        old = reports.evaluate(db, "run")
        assert old.summary["reference_mode"] == "legacy_current_unverified"
        with pytest.raises(ValueError, match="Historical references are unverified"):
            reports.evaluate(db, "run", reference_mode="reproduce")
    archive = tmp_path / "historical"
    assert main(["evaluate", "--database", str(registered), "--experiment", "run", "--output", str(archive)]) == 0
    with store.open_database(registered) as db:
        db.execute("UPDATE Articles SET ScreenedDecision='Excluded', Title='Edited manuscript' WHERE Key='1'")
        with pytest.raises(ValueError, match="do not verify"):
            reports.capture_verified_reference(db, "run", archive / "articles.csv", "unverified-digest")
        verified = reports.capture_verified_reference(db, "run", archive / "articles.csv", old.summary["references_sha256"])
        reproduced = reports.evaluate(db, "run", reference_snapshot=verified, reference_mode="reproduce", include_text=True)
        assert reproduced.summary["references_sha256"] == old.summary["references_sha256"]
        assert reproduced.summary["predictions_sha256"] == old.summary["predictions_sha256"]
        assert reproduced.articles[1]["reference_decision_raw"] == "Included"
        assert reproduced.articles[1]["title"] == "Study one"
        assert all(row.article.final is None for row in verified.references)
        assert reports.evaluate(db, "run").articles[1]["reference_decision_raw"] == "Excluded"
    tampered = json.loads(json.dumps(verified.document()))
    tampered["references"][0]["article"]["title"] = "Tampered"
    with pytest.raises(ValueError, match="fingerprint"):
        snapshots.from_document(tampered)


def test_only_new_experiments_on_legacy_samples_get_a_snapshot(registered):
    execute(registered)
    with store.open_database(registered) as db:
        saved = json.loads(store.sample_record(db, "sample")["metadata_json"])
        del saved["reference_snapshot"]
        db.execute("UPDATE jev_samples SET metadata_json=? WHERE sample_id='sample'", (json.dumps(saved),))
        config = experiments.Config("new-run", "OTHER-SLR", "sample", "protocol", backend="mock")
        assert experiments.execute(db, registered, config) == 0
        result = reports.evaluate(db, "new-run", reference_mode="reproduce")
        assert result.summary["reference_mode"] == "reproduce"
        db.execute("UPDATE Articles SET ScreenedDecision='Excluded' WHERE Key='1'")
        assert reports.evaluate(db, "new-run", reference_mode="reproduce") == result
        assert reports.evaluate(db, "run").summary["reference_mode"] == "legacy_current_unverified"


def test_explicit_native_protocol_preserves_order_and_verifies_archive(registered, tmp_path):
    source = tmp_path / "protocol.txt"
    manifest = tmp_path / "protocol.json"
    outcomes = [{"identifier": key, "description": screening.CHOICE_CRITERIA[key]} for key in ("EXCLUDE", "INCLUDE")]
    document = {"version": 1, "instructions": source.read_text(encoding="utf-8"), "primitive": "choice",
                "outcomes": outcomes, "parent": "protocol"}
    manifest.write_text(json.dumps(document), encoding="utf-8")
    with store.open_database(registered) as db:
        store.register_prompt(db, "OTHER-SLR", "configured", source, source, configuration=manifest)
        config = experiments.Config("ordered", "OTHER-SLR", "sample", "configured", primitive="choice", backend="mock")
        plan = experiments.prepare(db, config)
        for body in plan.requests.values():
            assert list(json.loads(body)["questions"]["screening"]["criteria"]) == ["EXCLUDE", "INCLUDE"]
        assert experiments.execute(db, registered, config) == 0
        manifest.unlink()
        assert experiments.prepare(db, config) == plan
        registered_protocol = store.read_prompt(db, "new", "configured")
        protocol = screening_protocols.for_request(db, registered_protocol, "choice", 2)
        assert reports.evaluate(db, "ordered").summary["protocol_sha256"] == protocol.sha256
        archive = screening_protocols.archive_path(db, protocol.sha256)
        document["outcomes"].reverse()
        archive.write_text(json.dumps(document), encoding="utf-8")
        with pytest.raises(ValueError, match="archived protocol configuration"):
            experiments.prepare(db, config)
