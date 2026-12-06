import sqlite3
from contextlib import closing

import pytest

from jev_screening.datasets import Article, load_articles, load_references
from scripts.export_reference_dataset import main


@pytest.fixture
def database(research_database):
    with closing(sqlite3.connect(research_database)) as db:
        db.executescript('''CREATE TABLE LLMDecisions (ArticleKey TEXT, Decision TEXT);
            INSERT INTO Dataset VALUES ('DATA-1', 'first'), ('DATA-2', 'second');
            INSERT INTO Articles (Key, Title, Abstract, ScreenedDecision, FinalDecision, DatasetID)
                                  VALUES ('A02', 'Article two', 'Abstract', 'Excluded', 'Included', 'DATA-1'),
                                         ('A01', 'Article one', NULL, 'Included', 'Excluded', 'DATA-1'),
                                         ('B01', 'Article three', 'Abstract', 'Included', 'Included', 'DATA-2');
            INSERT INTO LLMDecisions VALUES ('A01', 'TN'), ('A02', 'FN');''')
    return research_database


def export(database, output, dataset="FIRST"):
    return main(["--database", str(database), "--dataset", dataset, "--output", str(output)])


def test_exports_source_ids_text_and_screened_decisions_only(database, tmp_path):
    output = tmp_path / "nested" / "export"
    original = database.read_bytes()
    assert export(database, output) == 0
    articles, _ = load_articles(output / "articles.csv")
    references, _ = load_references(output / "references.csv")
    assert list(articles) == ["A01", "A02"]
    assert articles == {"A01": Article("Article one", ""), "A02": Article("Article two", "Abstract")}
    assert references == {"A01": "INCLUDE", "A02": "EXCLUDE"}
    assert database.read_bytes() == original


def test_export_rejects_existing_directory(database, tmp_path, capsys):
    output = tmp_path / "export"
    assert export(database, output) == 0
    originals = {file.name: file.read_bytes() for file in output.iterdir()}
    assert export(database, output) == 1
    assert "output already exists" in capsys.readouterr().err
    assert {file.name: file.read_bytes() for file in output.iterdir()} == originals


@pytest.mark.parametrize("dataset, error", [
    ("missing", "found 0"), ("ambiguous", "found 2"), ("empty", "contains no articles"),
    ("FIRST", "unsupported ScreenedDecision 'ConflictIncluded'"),
])
def test_export_rejects_unknown_datasets_and_unsupported_labels(database, tmp_path, capsys, dataset, error):
    with closing(sqlite3.connect(database)) as db, db:
        db.executemany("INSERT INTO Dataset VALUES (?, ?)",
                       [("D3", "ambiguous"), ("D4", "AMBIGUOUS"), ("D5", "empty")])
        db.execute("UPDATE Articles SET ScreenedDecision = 'ConflictIncluded' WHERE Key = 'A02'")
    output = tmp_path / "export"
    assert export(database, output, dataset) == 1
    assert error in capsys.readouterr().err
    assert not output.exists()


def test_missing_database_is_not_created(tmp_path, capsys):
    database = tmp_path / "missing.sqlite"
    output = tmp_path / "export"
    assert export(database, output) == 1
    assert "unable to open database file" in capsys.readouterr().err
    assert not database.exists()
    assert not output.exists()
