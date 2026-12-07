"""Initialize the experiment schema and store samples and prompts."""

import hashlib
import json
import sqlite3
from collections import Counter
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from functools import cache
from importlib.resources import files
from pathlib import Path
from time import perf_counter

from .datasets import load_protocol
from .research import DECISION_COLUMNS, REFERENCE_LABELS, connect, find_dataset

DEFAULT_DATABASE = Path("data/results.sqlite")

SCHEMA = files(__package__).joinpath("schema.sql")


def _schema_objects(db: sqlite3.Connection) -> dict[str, str]:
    return {row[0]: row[1] for row in db.execute(
        "SELECT name, sql FROM sqlite_schema WHERE name GLOB 'jev_*'"
    )}


@cache
def _final_schema() -> dict[str, str]:
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(SCHEMA.read_text(encoding="utf-8"))
        return _schema_objects(db)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def open_database(path: Path, *, writable: bool = True):
    with connect(path, writable=writable) as db:
        actual = _schema_objects(db)
        if not actual and writable:
            db.execute("SELECT DatasetID, Name FROM Dataset LIMIT 0")
            db.execute("SELECT Key, DatasetID, Title, Abstract, ScreenedDecision FROM Articles LIMIT 0")
            db.executescript(SCHEMA.read_text(encoding="utf-8"))
            actual = _schema_objects(db)
        if actual != _final_schema():
            raise ValueError("The database does not have the current Jev schema.")
        yield db


@contextmanager
def transaction(db: sqlite3.Connection, *, timing: Counter | None = None, operation: str = ""):
    started = perf_counter()
    db.execute("BEGIN IMMEDIATE")
    acquired = perf_counter()
    with db:
        yield
        committing = perf_counter()
    if timing is not None:
        timing[f"{operation}_begin"] += acquired - started
        timing[f"{operation}_statements"] += committing - acquired
        timing[f"{operation}_commit"] += perf_counter() - committing
        timing[f"{operation}_transactions"] += 1


def register_sample(db: sqlite3.Connection, sample_id: str, selection: list[tuple[str, str]], metadata: dict):
    """Store the existing sampler's ordered output inside the caller's transaction."""
    if db.execute("SELECT 1 FROM jev_samples WHERE sample_id = ?", (sample_id,)).fetchone():
        raise ValueError(f"Sample {sample_id!r} already exists.")
    dataset = find_dataset(db, metadata["dataset"])
    dataset_id = dataset["DatasetID"]
    if not selection or len({article_id for article_id, _ in selection}) != len(selection):
        raise ValueError("A sample must contain unique articles.")
    column = DECISION_COLUMNS[metadata["stratify_by"]]
    for article_id, label in selection:
        article = db.execute(f'SELECT DatasetID, ScreenedDecision, {column} AS sample_label '
                             'FROM Articles WHERE Key = ?', (article_id,)).fetchone()
        if article is None or article["DatasetID"] != dataset_id:
            raise ValueError(f"Article {article_id!r} does not belong to sample dataset {dataset['Name']!r}.")
        if REFERENCE_LABELS.get(article["sample_label"]) != label or article["ScreenedDecision"] not in REFERENCE_LABELS:
            raise ValueError(f"Article {article_id!r} has inconsistent or unsupported reference labels.")
    db.execute("INSERT INTO jev_samples VALUES (?, ?, ?)", (sample_id, dataset_id, json.dumps(metadata)))
    db.executemany("INSERT INTO jev_sample_articles VALUES (?, ?, ?)",
                   ((sample_id, i, article_id) for i, (article_id, _) in enumerate(selection, 1)))


def sample_record(db: sqlite3.Connection, sample_id: str) -> sqlite3.Row:
    sample = db.execute("""SELECT s.*, d.Name AS dataset
                           FROM jev_samples s JOIN Dataset d ON d.DatasetID = s.dataset_id
                           WHERE s.sample_id = ?""", (sample_id,)).fetchone()
    if sample is None:
        raise ValueError(f"Unknown sample {sample_id!r}.")
    return sample


def sample_composition(db: sqlite3.Connection, sample_id: str) -> Counter:
    return Counter(REFERENCE_LABELS.get(row["ScreenedDecision"], "unavailable")
                   for row in sample_references(db, sample_id))


def sample_references(db: sqlite3.Connection, sample_id: str, *, include_text: bool = False) -> list[sqlite3.Row]:
    fields = "m.article_id, a.ScreenedDecision"
    if include_text:
        fields += ", a.Title, a.Abstract"
    return db.execute(f"""SELECT {fields} FROM jev_sample_articles m
        LEFT JOIN Articles a ON a.Key = m.article_id WHERE m.sample_id = ? ORDER BY m.ordinal""", (sample_id,)).fetchall()


def register_prompt(db: sqlite3.Connection, dataset: str, prompt: str, original: Path, adapted: Path) -> str:
    original_text, original_hash = load_protocol(original)
    instructions, adapted_hash = load_protocol(adapted)
    dataset_id = find_dataset(db, dataset)["DatasetID"]
    with transaction(db):
        row = db.execute("""SELECT original_sha256, adapted_sha256 FROM jev_prompts
                            WHERE dataset_id = ? AND prompt_id = ?""", (dataset_id, prompt)).fetchone()
        if row is not None:
            if tuple(row) != (original_hash, adapted_hash):
                raise ValueError(f"Prompt {prompt!r} is already registered with different text.")
        else:
            db.execute("""INSERT INTO jev_prompts
                (dataset_id, prompt_id, original_file, original_text, original_sha256,
                 adapted_file, instructions, adapted_sha256) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (dataset_id, prompt, original.name, original_text, original_hash,
                 adapted.name, instructions, adapted_hash))
    return adapted_hash


def read_prompt(db: sqlite3.Connection, dataset_id: str, prompt: str) -> sqlite3.Row:
    row = db.execute("SELECT * FROM jev_prompts WHERE dataset_id = ? AND prompt_id = ?",
                     (dataset_id, prompt)).fetchone()
    if row is None:
        raise ValueError(f"Prompt {prompt!r} is not registered for this dataset.")
    instructions = row["instructions"]
    if (not instructions.removeprefix("\ufeff").strip()
            or hashlib.sha256(instructions.encode("utf-8")).hexdigest() != row["adapted_sha256"]):
        raise ValueError(f"Prompt {prompt!r} has invalid or changed instructions.")
    return row
