import hashlib
import pytest

from jev_screening import experiment_db as store, experiments
from scripts.prepare_trustse_relevance_prompts import REPLACEMENT, SOURCE_PASSAGE, VARIANTS, broaden_relevance, prepare


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_relevance_transformation_preserves_everything_outside_the_passage(newline):
    prefix = "\ufeffEcosystem definition. "
    suffix = newline.join(("", "", "Be lenient.", "Secondary studies are excluded.", "Choose MAYBE_EXCLUDE if uncertain."))
    parent = prefix + SOURCE_PASSAGE + suffix
    revised = broaden_relevance(parent)
    assert revised == prefix + (newline * 2).join(REPLACEMENT) + suffix
    assert revised.replace((newline * 2).join(REPLACEMENT), SOURCE_PASSAGE, 1).encode("utf-8") == parent.encode("utf-8")


@pytest.mark.parametrize("parent", ["Unknown passage.", SOURCE_PASSAGE * 2, SOURCE_PASSAGE.replace("“", '"')])
def test_relevance_transformation_rejects_unreviewed_or_ambiguous_source(parent):
    with pytest.raises(ValueError, match="exactly one copy"):
        broaden_relevance(parent)


def test_prompt_export_and_registration_keep_exact_parent_provenance(research_database, tmp_path):
    parent_paths = (tmp_path / "binary.txt", tmp_path / "four.txt")
    with store.open_database(research_database) as db:
        db.execute("INSERT INTO Dataset VALUES ('trust', 'TRUSTSE')")
        db.execute("INSERT INTO Articles VALUES ('A1', 'trust', 'Title', 'Abstract', 'Included', 'Included')")
        with store.transaction(db):
            store.register_sample(db, "shared", [("A1", "INCLUDE")],
                                  {"dataset": "TRUSTSE", "stratify_by": "screening", "actual_size": 1})
        for (name, _, _), prompt, path in zip(VARIANTS, ("COT", "COT-4WAY"), parent_paths):
            options = 4 if prompt == "COT-4WAY" else 2
            path.write_bytes(f"Introduction. {SOURCE_PASSAGE}\r\n\r\nRemaining {prompt} instructions.\r\n".encode())
            store.register_prompt(db, "TRUSTSE", prompt, path, path)
            experiments.prepare(db, experiments.Config(name, "TRUSTSE", "shared", prompt,
                                                       primitive="choice", choice_options=options, backend="mock"))
    original = research_database.read_bytes()
    output = tmp_path / "variants"
    records = prepare(research_database, output)
    assert research_database.read_bytes() == original
    with pytest.raises(FileExistsError):
        prepare(research_database, output)
    with store.open_database(research_database) as db:
        for record, parent in zip(records, parent_paths):
            variant = output / record["filename"]
            assert record["parent_sha256"] == hashlib.sha256(parent.read_bytes()).hexdigest()
            assert record["sha256"] == hashlib.sha256(variant.read_bytes()).hexdigest()
            assert store.register_prompt(db, "TRUSTSE", record["prompt"], parent, variant) == record["sha256"]
            row = store.read_prompt(db, "trust", record["prompt"])
            assert row["original_sha256"] == record["parent_sha256"] and row["original_text"].encode() == parent.read_bytes()
            diff = (output / record["diff"]).read_text(encoding="utf-8")
            assert SOURCE_PASSAGE in diff and REPLACEMENT[1] in diff
            assert row["adapted_sha256"] == record["sha256"] and row["instructions"].encode() == variant.read_bytes()
