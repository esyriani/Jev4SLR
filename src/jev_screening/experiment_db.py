"""Initialize the experiment schema and store samples and prompts."""

import hashlib
import json
import sqlite3
from collections import Counter
from contextlib import ExitStack, closing, contextmanager
from dataclasses import asdict
from datetime import datetime, timezone
from functools import cache
from importlib.resources import files
from pathlib import Path
from time import perf_counter

from . import reference_snapshots as snapshots
from . import screening_protocols as protocols
from .datasets import load_protocol
from .research import REFERENCE_LABELS, connect, find_dataset
from .storage import new_artifacts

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
    basis = metadata["stratify_by"]
    population = snapshots.dataset_articles(db, dataset_id)
    for article_id, label in selection:
        article = population.get(article_id)
        if article is None:
            raise ValueError(f"Article {article_id!r} does not belong to sample dataset {dataset['Name']!r}.")
        if REFERENCE_LABELS.get(getattr(article, basis)) != label or article.screening not in REFERENCE_LABELS:
            raise ValueError(f"Article {article_id!r} has inconsistent or unsupported reference labels.")
    ids = [article_id for article_id, _ in selection]
    rules = snapshots.eligibility(basis, bool(metadata.get("require_complete_text")))
    source = {key: metadata[key] for key in ("source_filename", "source_sha256", "source_population_sha256",
                                             "excluded_sample_id", "excluded_article_ids") if key in metadata}
    frozen = snapshots.capture(dataset, population, rules, ids=ids, source=source,
                               stage=metadata.get("documented_screening_stage", "unverified"),
                               dataset_version=metadata.get("dataset_version"))
    if metadata.get("dataset_sha256", frozen.dataset_sha256) != frozen.dataset_sha256:
        raise ValueError("The logical dataset changed while the sample was being drawn.")
    saved = {**metadata, "dataset_sha256": frozen.dataset_sha256, "sample_membership_sha256": snapshots.fingerprint(ids),
             "reference_snapshot": frozen.document()}
    db.execute("INSERT INTO jev_samples VALUES (?, ?, ?)", (sample_id, dataset_id, json.dumps(saved)))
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


def sample_snapshot(sample: sqlite3.Row) -> snapshots.Snapshot | None:
    saved = json.loads(sample["metadata_json"])
    if "reference_snapshot" not in saved:
        return None
    snapshot = snapshots.from_document(saved["reference_snapshot"])
    ids = [ref.article.article_id for ref in snapshot.references]
    if (snapshot.dataset_id != sample["dataset_id"] or snapshot.dataset_sha256 != saved.get("dataset_sha256")
            or snapshots.fingerprint(ids) != saved.get("sample_membership_sha256")):
        raise ValueError("The sample's reference snapshot and provenance differ.")
    return snapshot


def experiment_snapshot(sample: sqlite3.Row, experiment: str) -> snapshots.Snapshot | None:
    original = sample_snapshot(sample)
    if original is not None:
        return original
    document = json.loads(sample["metadata_json"]).get("new_experiment_references", {}).get(experiment)
    if document is None:
        return None
    snapshot = snapshots.from_document(document)
    if snapshot.dataset_id != sample["dataset_id"] or snapshot.source.get("new_experiment") != experiment:
        raise ValueError("The experiment's reference snapshot and provenance differ.")
    return snapshot


def freeze_new_experiment_reference(db: sqlite3.Connection, sample: sqlite3.Row, experiment: str, ids: list[str]) -> None:
    """Add a reference binding for a new experiment using a pre-snapshot sample."""
    saved = json.loads(sample["metadata_json"])
    attached = saved.setdefault("new_experiment_references", {})
    if experiment in attached:
        raise ValueError(f"Experiment {experiment!r} already has a reference snapshot.")
    population = snapshots.dataset_articles(db, sample["dataset_id"])
    basis = saved["stratify_by"]
    dataset = {"DatasetID": sample["dataset_id"], "Name": sample["dataset"]}
    frozen = snapshots.capture(dataset, population, snapshots.eligibility(basis, bool(saved.get("require_complete_text"))),
                               ids=ids, source={"new_experiment": experiment, "sample_id": sample["sample_id"],
                                                "provenance": "current research tables at new experiment registration"})
    attached[experiment] = frozen.document()
    db.execute("UPDATE jev_samples SET metadata_json=? WHERE sample_id=?", (json.dumps(saved), sample["sample_id"]))


def _current_references(db: sqlite3.Connection, sample_id: str, *, include_text: bool) -> list[sqlite3.Row]:
    fields = "m.article_id, a.ScreenedDecision"
    if include_text:
        fields += ", a.Title, a.Abstract"
    return db.execute(f"""SELECT {fields} FROM jev_sample_articles m
        LEFT JOIN Articles a ON a.Key = m.article_id WHERE m.sample_id = ? ORDER BY m.ordinal""", (sample_id,)).fetchall()


def references_with_snapshot(db: sqlite3.Connection, saved: sqlite3.Row, *, include_text: bool = False,
                             experiment: str | None = None) -> tuple[list, snapshots.Snapshot | None]:
    frozen = experiment_snapshot(saved, experiment) if experiment is not None else sample_snapshot(saved)
    if frozen is None:
        return _current_references(db, saved["sample_id"], include_text=include_text), None
    members = db.execute("SELECT article_id FROM jev_sample_articles WHERE sample_id=? ORDER BY ordinal",
                         (saved["sample_id"],))
    if [row["article_id"] for row in members] != [item.article.article_id for item in frozen.references]:
        raise ValueError("The sample membership differs from its frozen reference snapshot.")
    return [reference_row(ref, frozen.basis, include_text=include_text) for ref in frozen.references], frozen


def sample_references(db: sqlite3.Connection, sample_id: str, *, include_text: bool = False,
                      experiment: str | None = None) -> list:
    rows, _ = references_with_snapshot(db, sample_record(db, sample_id), include_text=include_text, experiment=experiment)
    return rows


def reference_row(ref: snapshots.Reference, basis: str, *, include_text: bool) -> dict:
    row = {"article_id": ref.article.article_id, "ScreenedDecision": ref.raw(basis)}
    if include_text:
        row.update(Title=ref.article.title, Abstract=ref.article.abstract)
    return row


def register_prompt(db: sqlite3.Connection, dataset: str, prompt: str, original: Path, adapted: Path,
                    *, configuration: Path | None = None) -> str:
    original_text, original_hash = load_protocol(original)
    instructions, adapted_hash = load_protocol(adapted)
    dataset_id = find_dataset(db, dataset)["DatasetID"]
    protocol = protocols.read(configuration) if configuration else None
    adapted_file = adapted.name
    if protocol is not None:
        if protocol.instructions != instructions or protocol.parent == prompt:
            raise ValueError("The configuration must match the exact instructions and use a distinct parent protocol.")
        adapted_file = protocols.ARCHIVED_PREFIX + protocol.sha256
    with ExitStack() as artifacts, transaction(db):
        row = db.execute("""SELECT original_sha256, adapted_sha256, adapted_file FROM jev_prompts
                            WHERE dataset_id = ? AND prompt_id = ?""", (dataset_id, prompt)).fetchone()
        if row is not None:
            if tuple(row)[:2] != (original_hash, adapted_hash):
                raise ValueError(f"Prompt {prompt!r} is already registered with different text.")
            if (protocol is not None or row["adapted_file"].startswith(protocols.ARCHIVED_PREFIX)) and (
                    row["adapted_file"] != adapted_file):
                raise ValueError(f"Prompt {prompt!r} is already registered with a different configuration.")
        if protocol is not None:
            if protocol.parent is not None:
                read_prompt(db, dataset_id, protocol.parent)
            path = protocols.archive_path(db, protocol.sha256)
            if path.exists():
                if protocols.read(path) != protocol:
                    raise ValueError("The archived protocol file differs from the configuration being registered.")
            else:
                if row is not None:
                    raise ValueError("The registered protocol archive is missing.")
                payload = (json.dumps(asdict(protocol), indent=2) + "\n").encode("utf-8")
                artifacts.enter_context(new_artifacts({path: payload}))
        if row is None:
            db.execute("""INSERT INTO jev_prompts
                (dataset_id, prompt_id, original_file, original_text, original_sha256,
                 adapted_file, instructions, adapted_sha256) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (dataset_id, prompt, original.name, original_text, original_hash,
                 adapted_file, instructions, adapted_hash))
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
