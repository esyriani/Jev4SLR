from types import SimpleNamespace

import pytest

from jev_screening import exclusion_policy, experiment_db as store, experiments, reference_snapshots as refs, screening
from jev_screening.study_provenance import digest, json_bytes
from scripts import compare_trustse as trustse, cross_slr_benchmark as runner
from scripts.prepare_cross_slr import aggregate_baselines, historical_summary, inventory, transfer_prompt, verify_transfer_source


def test_candidate_workflow_verifies_blocks_interrupts_and_resumes(research_database, tmp_path, monkeypatch):
    directory = tmp_path / "root" / "TEST"
    directory.mkdir(parents=True)
    source = directory / runner.DATABASE
    research_database.replace(source)
    prompt = directory / "prompt.txt"
    prompt.write_text("Screen by title and abstract.", encoding="utf-8")
    with store.open_database(source) as db:
        db.execute("INSERT INTO Dataset VALUES ('T', 'TEST')")
        db.executemany("INSERT INTO Articles VALUES (?, 'T', ?, ?, 'Included', 'Included')",
                       [(str(i), f"Title {i}", f"Abstract {i}") for i in range(12)])
        with store.transaction(db):
            store.register_sample(db, "cohort", [(str(i), "INCLUDE") for i in range(12)],
                                  {"dataset": "TEST", "actual_size": 12, "stratify_by": "screening",
                                   "require_complete_text": True})
        reference = store.sample_snapshot(store.sample_record(db, "cohort"))
        plans, policies = {}, []
        for key, (option_count, score, threshold) in trustse.EXPECTED.items():
            store.register_prompt(db, "TEST", key, prompt, prompt)
            config = experiments.Config(key, "TEST", "cohort", key, primitive="choice", choice_options=option_count)
            prepared = experiments.prepare(db, config)
            plans[key] = {"experiment_id": key, "experiment_input_sha256": prepared.fingerprint,
                          "request_sha256": {article: digest(body) for article, body in prepared.requests.items()}}
            policies.append({"configuration": key, "choice_options": option_count, "score": score,
                             "threshold_exact": str(threshold), "formula": exclusion_policy.FORMULAS[option_count][score],
                             "backend": "openrouter", "model": config.model, "primitive": config.primitive,
                             "returned_build": config.model + "-20261014",
                             "native_outcomes": [{"identifier": name, "description": description}
                                                 for name, description in screening.choice_criteria(option_count).items()]})
    frozen = {"policy": exclusion_policy.POLICY_ID, "policies": policies}
    frozen["policy_sha256"] = refs.fingerprint(frozen)
    files = {"reference-snapshot.json": json_bytes(reference.document()), trustse.FROZEN: json_bytes(frozen)}
    for name, body in files.items():
        (directory / name).write_bytes(body)
    manifest = {"study": "10", "dataset": "TEST", "concurrency": 8, "blockers": ["Research review pending."],
                "policy_sha256": frozen["policy_sha256"], "sample_id": "cohort", "dataset_sha256": reference.dataset_sha256,
                "reference_snapshot_sha256": reference.sha256, "membership_sha256": refs.fingerprint([str(i) for i in range(12)]),
                "plans": plans, "immutable_files": {name: digest(body) for name, body in files.items()}}
    manifest["plan_sha256"] = refs.fingerprint(manifest)
    (directory / runner.MANIFEST).write_bytes(json_bytes(manifest))
    source_sha = digest(source.read_bytes())
    mock = tmp_path / "mock"
    options = ["--root", str(directory.parent), "--dataset", "TEST", "--configuration", "Jev-Binary", "--mock-output", str(mock)]
    assert runner.main(["validate", *options]) == 0
    assert runner.main(["run", *options]) == 2

    execute = experiments.execute

    def interrupt(db, database, config, *, concurrency, on_attempt):
        def after_attempt(*args):
            on_attempt(*args)
            raise KeyboardInterrupt
        return execute(db, database, config, concurrency=concurrency, on_attempt=after_attempt)

    with monkeypatch.context() as patch:
        patch.setattr(experiments, "execute", interrupt)
        assert runner.main(["mock", *options]) == 130
    with store.open_database(mock / "TEST" / runner.DATABASE, writable=False) as db:
        committed = {row["article_id"]: row["request_json"] for row in
                     experiments.selected_attempts(db, "Jev-Binary-MOCK").values() if row["status"] == "ok"}
        assert 0 < len(committed) < 12
    assert runner.main(["mock", *options]) == 0
    assert runner.main(["mock", *options]) == 0
    with store.open_database(mock / "TEST" / runner.DATABASE, writable=False) as db:
        attempts = db.execute("SELECT * FROM jev_attempts").fetchall()
        assert len(attempts) == 12 and all(r["status"] == "ok" and r["response_id"].startswith("mock-") for r in attempts)
        assert all(r["request_json"] == committed[r["article_id"]] for r in attempts if r["article_id"] in committed)
    assert digest(source.read_bytes()) == source_sha
    (directory / trustse.FROZEN).write_bytes(json_bytes({**frozen, "frozen_utc": "changed"}))
    with pytest.raises(ValueError, match="artifact has changed"):
        runner.load_plan(directory)


def test_build_drift_stops_dispatch_and_history_keeps_contradictory_gold_separate(monkeypatch, research_database):
    policy = {"returned_build": "typesafe/jev-1.14-20261014"}
    config = experiments.Config("Jev-Binary", "TEST", "cohort", "COT")
    with store.open_database(research_database) as db:
        def changed_model(_db, _path, _config, *, concurrency, on_attempt):
            for model, error in ((config.model, None), ("typesafe/jev-1.15", "Model version mismatch")):
                outcome = SimpleNamespace(error=error, exchange=SimpleNamespace(metadata={"model_returned": model}))
                with pytest.raises(KeyboardInterrupt):
                    on_attempt("one", 1, outcome)
            return 130

        monkeypatch.setattr(experiments, "execute", changed_model)
        code, _ = runner.run_one(db, research_database, config, {"one": "hash"}, policy, 8)
    assert code == 3
    history = historical_summary({"COT": {"one": "TN", "two": "UK"}, "SELECTION": {"one": "TP", "two": "UK"}})
    assert history["historical_id_sets_match"] and history["historical_both_uk"] == 1
    assert history["historical_conflicting_gold"] == 1
    observed, conditional = aggregate_baselines(
        {"COT": {"TP": 4, "TN": 10, "FP": 3, "FN": 2, "UK": 7}}, 9, 17)
    assert observed["UK_POS"] is observed["UK_NEG"] is observed["prefiltering_loss"] is None
    assert observed["MCC"] == conditional["MCC"] and observed["work_saved"] == pytest.approx(12 / 26)
    assert (conditional["UK_POS"], conditional["UK_NEG"]) == (3, 4)


def test_inventory_keeps_historical_only_curation_and_aliases(tmp_path):
    local = tmp_path / "local.csv"
    local.write_text("dataset,complete_text_eligible\nesm_2,3\n", encoding="utf-8")
    history = tmp_path / "historical.csv"
    history.write_text("Dataset,Prompt,Article,Decision\nESM2,COT,x,TP\nESM2,SELECTION,x,UK\n"
                       "OTHER,COT,y,TP\nOTHER,SELECTION,y,UK\n", encoding="utf-8")
    (tmp_path / "Other.tsv").write_text("key\ttitle\tabstract\tscreened_decision\n"
                                         "1\tTitle\tAbstract\tIncluded\n"
                                         "2\tTitle\t\tExcluded\n", encoding="utf-8")
    esm, other = inventory(local, history, tmp_path)
    assert esm["historical_name"] == "ESM2" and esm["COT_n"] == 1
    assert other["dataset"] == "OTHER" and other["total_articles"] is None
    assert (other["submitted_total"], other["submitted_eligible"], other["submitted_include"]) == (2, 1, 1)


def test_transfer_curation_and_historical_workbook_gate(tmp_path):
    path = tmp_path / "Review.tsv"
    path.write_text("key\ttitle\tabstract\tscreened_decision\tfinal_decision\n"
                    "1\tOne\tAbstract\tIncluded\tExcluded\n"
                    "2\tTwo\tAbstract\tExcluded\tExcluded\n"
                    "3\tThree\t\tIncluded\tIncluded\n", encoding="utf-8")
    history = historical_summary({"COT": {"x": "TP", "y": "TN"}, "SELECTION": {"x": "TP", "y": "TN"}})
    definite = {"definite_counts": {"TP": 1, "TN": 1, "FP": 0, "FN": 0}, "definite_count": 2}
    audit = {"dataset": "REVIEW", "submitted_sha256": digest(path.read_bytes()), "historical_csv_sha256": "frozen",
             "submitted_rows": 3, "eligible_labels": {"INCLUDE": 1, "EXCLUDE": 1},
             "historical_workbook": {"points": {"COT": definite, "SELECTION": definite}}}
    assert verify_transfer_source("REVIEW", path, history, audit, "frozen") == audit["eligible_labels"]
    with pytest.raises(ValueError, match="historical workbook"):
        history["points"]["COT"]["FN"] = 1
        verify_transfer_source("REVIEW", path, history, audit, "frozen")

    review = {"overview": "Verified domain", "topic": "Scope", "questions": "Questions", "eligibility": "Criteria"}
    template = ("Previous overview\n\nFrozen task.\n\nFollow these steps when making your decisions:\n"
                "1. Old topic\n2. Old questions\n3. Old criteria\n4. Make a decision.\nFrozen outcome definitions.\n")
    assert transfer_prompt(review, template) == (
        "Verified domain\n\nFrozen task.\n\nFollow these steps when making your decisions:\n"
        "1. Determine topic relevance. Scope\n2. Consider the research questions. Questions\n"
        "3. Check study eligibility. Criteria\n4. Make a decision.\nFrozen outcome definitions.\n")
