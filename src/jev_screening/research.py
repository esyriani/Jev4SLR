"""Read article and reference data from the PromptSR research snapshot."""

import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from .screening import EXCLUDE, INCLUDE

DECISION_COLUMNS = {"screening": "ScreenedDecision", "final": "FinalDecision"}
REFERENCE_LABELS = {"Included": INCLUDE, "Excluded": EXCLUDE}


@contextmanager
def connect(path: Path, *, writable: bool = False):
    mode = "rw" if writable else "ro"
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode={mode}", uri=True, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        yield db


def find_dataset(db: sqlite3.Connection, name: str) -> sqlite3.Row:
    matches = db.execute("SELECT DatasetID, Name FROM Dataset WHERE Name = ? COLLATE NOCASE", (name,)).fetchall()
    if len(matches) != 1:
        raise ValueError(f"Expected one dataset named {name!r}, found {len(matches)}.")
    return matches[0]


def read_reference_rows(path: Path, dataset: str, basis: str, *, with_text: bool) -> dict[str, sqlite3.Row]:
    column = DECISION_COLUMNS[basis]
    fields = f'"Key", {column} AS label'
    if with_text:
        fields += ', "Title", "Abstract"'
    with connect(path) as db:
        dataset_id = find_dataset(db, dataset)["DatasetID"]
        rows = db.execute(f'SELECT {fields} FROM Articles WHERE DatasetID = ? ORDER BY "Key"', (dataset_id,))
        articles = {}
        for row in rows:
            article_id = row["Key"]
            if not isinstance(article_id, str) or not article_id.strip() or article_id in articles:
                raise ValueError("Database contains a blank, invalid, or duplicate article ID.")
            articles[article_id] = row
    return articles


def reference_label(article_id: str, raw: str | None, basis: str) -> str:
    label = REFERENCE_LABELS.get(raw)
    if label is None:
        raise ValueError(f"Article {article_id!r} has unsupported {DECISION_COLUMNS[basis]} {raw!r}.")
    return label
