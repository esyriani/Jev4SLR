import csv
import hashlib
import json
import platform
import random
import sqlite3
from collections import Counter
from contextlib import closing

import pytest

from scripts.sample_articles import CATEGORIES, allocate_sample, main

FIELDS = ("Prompt", "Dataset", "Article", "Decision")


def population(counts, *, prompt="SELECTION", dataset="TRUSTSE"):
    return [(prompt, dataset, f"{category}-{index:03d}", category)
            for category, count in zip(CATEGORIES, counts) for index in range(count)]


def write_csv(path, rows, *, header=FIELDS):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(header)
        writer.writerows(rows)
    return path


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.reader(file))


def run_sample(source, output, *, size=30, seed=42, prompt="SELECTION", dataset="TRUSTSE"):
    args = ["--input", str(source), "--prompt", prompt, "--dataset", dataset,
            "--size", str(size), "--output", str(output)]
    if seed is not None:
        args.extend(("--seed", str(seed)))
    return main(args)


@pytest.mark.parametrize("counts, size, expected", [
    ((8, 9, 10, 11, 12), 30, (6, 6, 6, 6, 6)),
    ((8, 9, 10, 11, 12), 32, (6, 6, 6, 7, 7)),
    ((69, 41, 156, 5, 259), 30, (5, 6, 6, 6, 7)),
    ((2, 11, 11, 1, 11), 24, (1, 2, 7, 7, 7)),
    ((11, 0, 11, 11, 11), 22, (0, 5, 5, 6, 6)),
    ((11, 0, 11, 11, 11), 3, (0, 0, 1, 1, 1)),
    ((3, 2, 0, 1, 4), 10, (0, 1, 2, 3, 4)),
])
def test_capacity_aware_allocation(counts, size, expected):
    available = dict(zip(CATEGORIES, counts))
    selected = allocate_sample(available, size, random.Random(42))
    assert sorted(selected.values()) == list(expected)
    assert sum(selected.values()) == size
    for category in CATEGORIES:
        assert selected[category] <= available[category]


def test_allocation_rejects_oversize_request():
    with pytest.raises(ValueError, match="maximum available sample size of 5 unique articles"):
        allocate_sample(dict.fromkeys(CATEGORIES, 1), 6, random.Random(42))


def test_export_uses_source_schema_metadata_and_current_filters(tmp_path, capsys):
    matching = [("Selection with spaces", "OTHER", "00007", "TP"),
                ("Selection with spaces", "OTHER", "  Étude, 1  ", "UK")]
    source = write_csv(tmp_path / "population.csv", [
        *matching,
        ("Selection with spaces", "UNRELATED", "00007", "FN"),
        ("COT", "OTHER", "00007", "TN"),
        ("COT", "OTHER", "", "invalid"),
    ])
    original = source.read_bytes()
    output = tmp_path / "samples" / "selection.csv"
    assert run_sample(source, output, size=2, seed=None, prompt="Selection with spaces", dataset="OTHER") == 0
    header, *sampled = read_csv(output)
    assert header == list(FIELDS)
    assert sorted(map(tuple, sampled)) == sorted(matching)
    assert source.read_bytes() == original
    assert json.loads(output.with_suffix(".json").read_text(encoding="utf-8")) == {
        "source_filename": "population.csv",
        "source_sha256": hashlib.sha256(original).hexdigest(),
        "prompt": "Selection with spaces",
        "dataset": "OTHER",
        "requested_size": 2,
        "actual_size": 2,
        "seed": 42,
        "available_counts": {"TP": 1, "TN": 0, "FP": 0, "FN": 0, "UK": 1},
        "selected_counts": {"TP": 1, "TN": 0, "FP": 0, "FN": 0, "UK": 1},
        "algorithm": "balanced-stratified-random-v1",
        "python_version": platform.python_version(),
    }
    summary = capsys.readouterr().out
    assert "Warning: TN has no available articles." in summary
    assert str(output) in summary
    assert str(output.with_suffix(".json")) in summary


def test_reproducible_sample_and_shuffle_after_reordering(tmp_path):
    rows = population((12, 10, 9, 3, 15))
    source = write_csv(tmp_path / "original.csv", rows)
    reordered = write_csv(tmp_path / "reordered.csv", reversed(rows))
    first = tmp_path / "first.csv"
    repeat = tmp_path / "repeat.csv"
    permuted = tmp_path / "permuted.csv"
    for input_path, output in ((source, first), (source, repeat), (reordered, permuted)):
        assert run_sample(input_path, output, seed=80) == 0
    assert first.read_bytes() == repeat.read_bytes() == permuted.read_bytes()
    _, *sampled = read_csv(first)
    assert len({row[2] for row in sampled}) == len(sampled) == 30
    categories = [row[3] for row in sampled]
    assert categories != sorted(categories, key=CATEGORIES.index)
    assert Counter(categories)["FN"] == 3


def test_duplicates_count_once_when_sampling_the_entire_population(tmp_path, capsys):
    rows = population((5, 4, 5, 1, 4))
    source = write_csv(tmp_path / "population.csv", rows + rows[::2] + rows[::3])
    output = tmp_path / "sample.csv"
    assert run_sample(source, output, size=len(rows)) == 0
    _, *sampled = read_csv(output)
    assert sorted(map(tuple, sampled)) == sorted(rows)
    metadata = json.loads(output.with_suffix(".json").read_text(encoding="utf-8"))
    assert metadata["available_counts"] == dict(zip(CATEGORIES, (5, 4, 5, 1, 4)))
    assert metadata["available_counts"] == metadata["selected_counts"]
    assert "Warning: FN was exhausted after 1 articles." in capsys.readouterr().out


@pytest.mark.parametrize("rows, header, prompt, size, message", [
    ([], ("Prompt", "Dataset", "Article"), "SELECTION", 1, "Missing required CSV columns: Decision"),
    ([], (*FIELDS, "Article"), "SELECTION", 1, "duplicate column names"),
    (population((1, 1, 1, 1, 1)), FIELDS, "OTHER", 1, "Maximum available sample size is 0"),
    (population((1, 1, 1, 1, 1)), FIELDS, "SELECTION", 6, "maximum available sample size of 5"),
    ([("SELECTION", "TRUSTSE", " ", "UK")], FIELDS, "SELECTION", 1, "Missing Article identifier"),
    ([("SELECTION", "TRUSTSE")], FIELDS, "SELECTION", 1, "Missing Article identifier"),
    ([("SELECTION", "TRUSTSE", "A", "other")], FIELDS, "SELECTION", 1, "Invalid Decision 'other'"),
    ([("SELECTION", "TRUSTSE", "A", "")], FIELDS, "SELECTION", 1, "Invalid Decision ''"),
    ([("SELECTION", "TRUSTSE", "A", "TP"), ("SELECTION", "TRUSTSE", "A", "UK")],
     FIELDS, "SELECTION", 1, "Conflicting decisions for Article 'A'"),
])
def test_rejects_invalid_population(tmp_path, capsys, rows, header, prompt, size, message):
    source = write_csv(tmp_path / "population.csv", rows, header=header)
    output = tmp_path / "sample.csv"
    assert run_sample(source, output, prompt=prompt, size=size) == 1
    assert message in capsys.readouterr().err
    assert not output.exists()
    assert not output.with_suffix(".json").exists()


def test_missing_input_reports_source_path(tmp_path, capsys):
    source = tmp_path / "missing.csv"
    output = tmp_path / "sample.csv"
    assert run_sample(source, output) == 1
    assert str(source) in capsys.readouterr().err
    assert not output.exists()


@pytest.mark.parametrize("args, message", [
    ({"size": 0}, "--size must be a positive integer"),
    ({"size": -3}, "--size must be a positive integer"),
    ({"prompt": " "}, "--prompt must be a nonempty identifier"),
    ({"dataset": ""}, "--dataset must be a nonempty identifier"),
])
def test_rejects_invalid_cli_values(tmp_path, capsys, args, message):
    with pytest.raises(SystemExit) as exc:
        run_sample(tmp_path / "missing.csv", tmp_path / "sample.csv", **args)
    assert exc.value.code == 2
    assert message in capsys.readouterr().err


@pytest.mark.parametrize("existing_suffix", [".csv", ".json"])
def test_output_conflict_preserves_existing_file_and_leaves_no_partial_sample(
    tmp_path, capsys, existing_suffix,
):
    source = write_csv(tmp_path / "population.csv", population((6, 6, 6, 6, 6)))
    output = tmp_path / "sample.csv"
    existing = output.with_suffix(existing_suffix)
    other = output.with_suffix(".json" if existing_suffix == ".csv" else ".csv")
    existing.write_bytes(b"existing output")
    assert run_sample(source, output) == 1
    assert "output already exists" in capsys.readouterr().err
    assert existing.read_bytes() == b"existing output"
    assert not other.exists()


def test_refuses_to_write_sample_over_source(tmp_path, capsys):
    source = write_csv(tmp_path / "population.csv", population((1, 1, 1, 1, 1)))
    raw = source.read_bytes()
    assert run_sample(source, source, size=4) == 1
    assert "output already exists" in capsys.readouterr().err
    assert source.read_bytes() == raw


@pytest.fixture
def ground_truth_database(research_database):
    with closing(sqlite3.connect(research_database)) as db:
        db.executescript('''INSERT INTO Dataset VALUES ('D1', 'trustse'), ('D2', 'other');
            INSERT INTO Articles (Key, DatasetID, ScreenedDecision, FinalDecision)
                                  VALUES ('A1', 'D1', 'Included', 'Excluded'),
                                         ('A2', 'D1', 'Included', 'Included'),
                                         ('A3', 'D1', 'Excluded', 'Included'),
                                         ('A4', 'D1', 'Excluded', 'Included'),
                                         ('A5', 'D1', 'Excluded', NULL),
                                         ('A6', 'D1', 'Excluded', ' '),
                                         ('B1', 'D2', 'Included', 'Included');''')
    return research_database


def run_reference_sample(source, output, *, basis="screening", size=4, dataset="TRUSTSE", extra=()):
    return main(["--input", str(source), "--stratify-by", basis, "--dataset", dataset,
                 "--size", str(size), "--output", str(output), *extra])


@pytest.mark.parametrize("basis, size, column, missing, labels", [
    ("screening", 6, "ScreenedDecision", 0,
     {"A1": "INCLUDE", "A2": "INCLUDE", "A3": "EXCLUDE", "A4": "EXCLUDE", "A5": "EXCLUDE", "A6": "EXCLUDE"}),
    ("final", 4, "FinalDecision", 2, {"A1": "EXCLUDE", "A2": "INCLUDE", "A3": "INCLUDE", "A4": "INCLUDE"}),
])
def test_reference_mode_uses_only_selected_stage_and_dataset(
    ground_truth_database, tmp_path, capsys, basis, size, column, missing, labels,
):
    source_bytes = ground_truth_database.read_bytes()
    output = tmp_path / f"{basis}.csv"
    assert run_reference_sample(ground_truth_database, output, basis=basis, size=size) == 0
    header, *rows = read_csv(output)
    assert header == ["article_id", "reference_decision"]
    assert len(rows) == size
    assert dict(rows) == labels
    assert ground_truth_database.read_bytes() == source_bytes

    metadata = json.loads(output.with_suffix(".json").read_text(encoding="utf-8"))
    assert metadata["dataset"] == "TRUSTSE"
    assert metadata["stratify_by"] == basis
    assert metadata["decision_column"] == column
    assert metadata["source_filename"] == ground_truth_database.name
    assert metadata["source_sha256"] == hashlib.sha256(source_bytes).hexdigest()
    assert metadata["unlabeled_articles"] == missing
    assert metadata["available_counts"] == metadata["selected_counts"] == Counter(labels.values())
    assert metadata["requested_size"] == metadata["actual_size"] == size
    assert "prompt" not in metadata
    summary = capsys.readouterr().out
    assert f"Ground truth: {column}" in summary
    if missing:
        assert f"Skipped {missing} articles with a missing {column}." in summary


def test_reference_sampling_balances_binary_labels_and_is_reproducible(ground_truth_database, tmp_path):
    first, second = (tmp_path / name for name in ("first.csv", "second.csv"))
    assert run_reference_sample(ground_truth_database, first) == 0
    assert run_reference_sample(ground_truth_database, second) == 0
    assert first.read_bytes() == second.read_bytes()
    assert first.with_suffix(".json").read_bytes() == second.with_suffix(".json").read_bytes()
    _, *rows = read_csv(first)
    assert len({article for article, _ in rows}) == 4
    assert Counter(label for _, label in rows) == {"INCLUDE": 2, "EXCLUDE": 2}


@pytest.mark.parametrize("basis, size, dataset, error", [
    ("screening", 1, "missing", "found 0"),
    ("final", 5, "TRUSTSE", "maximum available sample size of 4"),
    ("screening", 7, "TRUSTSE", "maximum available sample size of 6"),
])
def test_reference_sampling_reports_missing_dataset_and_available_labelled_population(
    ground_truth_database, tmp_path, capsys, basis, size, dataset, error,
):
    output = tmp_path / "sample.csv"
    assert run_reference_sample(ground_truth_database, output, basis=basis, size=size, dataset=dataset) == 1
    assert error in capsys.readouterr().err
    assert not output.exists()
    assert not output.with_suffix(".json").exists()


def test_reference_mode_rejects_confusion_codes_as_human_labels(ground_truth_database, tmp_path, capsys):
    with closing(sqlite3.connect(ground_truth_database)) as db, db:
        db.execute("UPDATE Articles SET FinalDecision = 'UK' WHERE Key = 'A1'")
    output = tmp_path / "sample.csv"
    assert run_reference_sample(ground_truth_database, output, basis="final") == 1
    assert "unsupported FinalDecision 'UK'" in capsys.readouterr().err
    assert not output.exists()


def test_reference_mode_does_not_accept_prompt_filter(ground_truth_database, tmp_path, capsys):
    with pytest.raises(SystemExit) as exc:
        run_reference_sample(ground_truth_database, tmp_path / "output.csv", extra=("--prompt", "COT"))
    assert exc.value.code == 2
    assert "--prompt is only supported for confusion sampling" in capsys.readouterr().err


def test_reference_mode_does_not_create_a_missing_database(tmp_path, capsys):
    source = tmp_path / "missing.sqlite"
    assert run_reference_sample(source, tmp_path / "sample.csv") == 1
    assert "unable to open database file" in capsys.readouterr().err
    assert not source.exists()
