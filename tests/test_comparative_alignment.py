import csv
import json
from pathlib import Path

from jev_screening import experiment_db, research
from jev_screening.comparative_alignment import Record, align, field_difference
from jev_screening.study_provenance import digest
from scripts.audit_trustse_alignment import main


def test_alignment_requires_distinct_bibliographic_evidence_and_never_uses_reference_labels():
    source = {
        "a": Record("old-a", "Package trust", doi="https://doi.org/10.1234/ABC", bibtex="Entry A", screening="Included"),
        "b": Record("old-b", "Package trust", doi="10.1234/abc", bibtex="Entry B", screening="Excluded"),
        "c": Record("old-c", "Matching a software package for its trustworthiness"),
        "d": Record("old-d", "Distinct result", doi="10.1234/conflict"),
        "e": Record("old-e", "Indistinguishable copies", doi="10.1234/duplicate"),
    }
    target = {
        "1": Record("new-1", "Package trust", doi="10.1234/abc", bibtex="Entry A", screening="Excluded"),
        "2": Record("new-2", "Package trust", doi="10.1234/abc", bibtex="Entry B", screening="Included"),
        "3": Record("new-3", "Matching software packages for their trustworthiness"),
        "4": Record("new-4", "Distinct result", doi="10.1234/other"),
        "5": Record("new-5", "Indistinguishable copies", doi="10.1234/duplicate"),
        "6": Record("new-6", "Indistinguishable copies", doi="10.1234/duplicate"),
    }
    matches = align(source, target)
    assert {(m.source, m.target, m.method) for m in matches if m.status == "matched"} == {
        ("a", "1", "shared_doi_title_bibtex"), ("b", "2", "shared_doi_title_bibtex")}
    assert {(m.source, m.target, m.method) for m in matches if m.status == "ambiguous"} == {
        ("c", "3", "approximate_title"), ("d", "4", "conflicting_doi"),
        ("e", "5", "normalized_doi"), ("e", "6", "normalized_doi")}
    assert field_difference("A \r\n B", "A B") == "formatting_only"
    assert field_difference("A B", "A C") == "substantive"


def test_audit_keeps_unverified_history_out_of_the_held_out_population(research_database, tmp_path):
    titles = ("Software provenance", "Package maintainers", "Ecosystem trust")
    with research.connect(research_database, writable=True) as db:
        db.execute("INSERT INTO Dataset VALUES ('dataset', 'trustse')")
        db.executemany("INSERT INTO Articles VALUES (?, 'dataset', ?, 'Abstract.', ?, ?)", [
            (f"revised-{i}", title, label, label) for i, (title, label) in enumerate(zip(
                titles, ("Excluded", "Included", "Included")))])
        db.execute("CREATE TABLE LLMDecisions (LLMID INTEGER, ProjectID TEXT, ArticleKey TEXT, Confidence TEXT, RawOutput TEXT)")
    with experiment_db.open_database(research_database) as db, experiment_db.transaction(db):
        experiment_db.register_sample(db, "D1", [("revised-0", "EXCLUDE")],
                                      {"dataset": "trustse", "stratify_by": "screening", "actual_size": 1})
    original = tmp_path / "original.csv"
    historical = tmp_path / "historical.csv"
    matrices = tmp_path / "matrices.csv"
    original.write_text("article_id,title,abstract,screened_decision,final_decision\n" + "\n".join(
        f"old-{i},{title},Abstract.,{label},{label}" for i, (title, label) in enumerate(
            zip(titles, ("Excluded", "Included", "Included")))), encoding="utf-8")
    historical.write_text("Prompt,Dataset,Article,Decision\n" + "\n".join(
        f"{p},TRUSTSE,old-{i},{c}" for p, c in (("COT", ("TN", "UK", "TP")),
                                                ("SELECTION", ("UK", "UK", "TP"))) for i, c in enumerate(c)),
        encoding="utf-8")
    matrices.write_text("dataset,prompt,llm_outcome,gold_include,gold_exclude,total\n" + "\n".join(
        f"TRUSTSE,{p},{key},{a},{b},{a+b}" for p, c in (("COT", ((1, 0), (0, 1), (1, 0), (0, 0), (2, 1))),
                                                         ("SELECTION", ((1, 0), (0, 0), (1, 0), (0, 1), (2, 1))))
        for key, (a, b) in zip(("INCLUDE", "EXCLUDE", "MAYBE_INCLUDE", "MAYBE_EXCLUDE", "TOTAL"), c)),
        encoding="utf-8")
    before = research_database.read_bytes()
    command = ["--database", str(research_database), "--historical", str(historical), "--matrices", str(matrices),
               "--revised-export", str(original)]
    for verified in (False, True):
        output = tmp_path / str(verified)
        arguments = command + ["--output", str(output)]
        if verified:
            arguments += ["--original", str(original)]
        assert main(arguments) == 0
        manifest = json.loads((output / "reference-snapshot-manifest.json").read_bytes())
        assert manifest["original_membership_verification"] == verified
        for name, sha in manifest["output_sha256"].items():
            assert digest((output / name).read_bytes()) == sha
        populations = {r["population"]: r for r in json.loads((output / "evaluation-populations.json").read_bytes())}
        assert populations["historical_verified_unseen_eligible"]["membership"] == (["old-1", "old-2"] if verified else None)
        assert populations["historical_verified_development_matches"]["count"] == int(verified)
        with (output / "normalized-historical-predictions.csv").open(newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        assert all(row["native_confidence"] == row["native_decision"] == "" for row in rows)
        assert all(not row["reference_from_either_outcome"] for row in rows if row["historical_article_id"] == "old-1")
    assert Path(research_database).read_bytes() == before
