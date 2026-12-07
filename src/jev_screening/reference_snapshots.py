"""Versioned research evidence and deterministic dataset identity."""

import csv
import hashlib
import json
import sqlite3
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path

from .research import DECISION_COLUMNS, REFERENCE_LABELS, find_dataset
from .storage import new_artifacts

VERSION = 1
CONTENT_FIELDS = ("title", "abstract", "bibtex")


def fingerprint(value) -> str:
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("ascii")).hexdigest()


@dataclass(frozen=True)
class Article:
    article_id: str
    title: str | None
    abstract: str | None
    bibtex: str | None
    screening: str | None
    final: str | None

    def content_fingerprint(self) -> str:
        return fingerprint({field: getattr(self, field) for field in CONTENT_FIELDS})


@dataclass(frozen=True)
class Reference:
    article: Article
    label: str | None
    content_sha256: str

    def raw(self, basis: str) -> str | None:
        return getattr(self.article, basis)


@dataclass(frozen=True)
class Snapshot:
    version: int
    dataset_id: str
    dataset: str
    dataset_version: str
    dataset_sha256: str
    basis: str
    reference_column: str
    documented_stage: str
    rules: dict
    source: dict
    created_utc: str
    references: tuple[Reference, ...]

    @property
    def sha256(self) -> str:
        return fingerprint(asdict(self))

    def document(self) -> dict:
        return {**asdict(self), "snapshot_sha256": self.sha256}


def dataset_articles(db: sqlite3.Connection, dataset_id: str) -> dict[str, Article]:
    columns = {row[1] for row in db.execute("PRAGMA table_info(Articles)")}
    bibtex = '"Bibtex"' if "Bibtex" in columns else "NULL"
    final = '"FinalDecision"' if "FinalDecision" in columns else "NULL"
    data = {}
    for row in db.execute(f"""SELECT Key, Title, Abstract, {bibtex}, ScreenedDecision, {final}
                              FROM Articles WHERE DatasetID=? ORDER BY Key""", (dataset_id,)):
        article = Article(*row)
        if not isinstance(article.article_id, str) or not article.article_id.strip() or article.article_id in data:
            raise ValueError("Database contains a blank, invalid, or duplicate article ID.")
        data[article.article_id] = article
    return data


def eligibility(basis: str, complete_text: bool) -> dict:
    return {"stratify_by": basis, "require_complete_text": complete_text,
            "supported_labels": sorted(REFERENCE_LABELS)}


def dataset_fingerprint(dataset_id: str, articles: dict[str, Article], rules: dict) -> str:
    digest = hashlib.sha256()
    digest.update((fingerprint({"version": VERSION, "dataset_id": dataset_id, "rules": rules}) + "\n").encode("ascii"))
    for key in sorted(articles):
        digest.update((fingerprint(asdict(articles[key])) + "\n").encode("ascii"))
    return digest.hexdigest()


def capture(dataset: sqlite3.Row | Mapping[str, str], articles: dict[str, Article], rules: dict, *, basis: str = "screening",
            ids: list[str] | None = None, stage: str = "unverified", source: dict | None = None,
            dataset_version: str | None = None) -> Snapshot:
    logical = dataset_fingerprint(dataset["DatasetID"], articles, rules)
    records = (articles[key] for key in (ids if ids is not None else sorted(articles)))
    return Snapshot(VERSION, dataset["DatasetID"], dataset["Name"], dataset_version or logical, logical,
                    basis, DECISION_COLUMNS[basis], stage, rules, source or {}, datetime.now(timezone.utc).isoformat(),
                    tuple(Reference(item, REFERENCE_LABELS.get(getattr(item, basis)), item.content_fingerprint())
                          for item in records))


def from_document(document: dict) -> Snapshot:
    if not isinstance(document, dict) or type(document.get("version")) is not int or document["version"] != VERSION:
        raise ValueError("Unsupported reference snapshot version.")
    try:
        fields = {key: value for key, value in document.items() if key not in ("snapshot_sha256", "references")}
        references = tuple(Reference(Article(**value["article"]), value["label"], value["content_sha256"])
                           for value in document["references"])
        snapshot = Snapshot(**fields, references=references)
        invalid = any(item.content_sha256 != item.article.content_fingerprint()
                      or item.label != REFERENCE_LABELS.get(item.raw(snapshot.basis)) for item in references)
        if (invalid or snapshot.reference_column != DECISION_COLUMNS[snapshot.basis]
                or len({item.article.article_id for item in references}) != len(references)
                or snapshot.sha256 != document["snapshot_sha256"]):
            raise ValueError("Reference snapshot fingerprint or records do not match.")
    except (AttributeError, KeyError, TypeError) as exc:
        raise ValueError("Invalid reference snapshot structure.") from exc
    return snapshot


def load(path: Path) -> Snapshot:
    return from_document(json.loads(path.read_bytes()))


def save(snapshot: Snapshot, output: Path) -> None:
    payload = (json.dumps(snapshot.document(), indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    with new_artifacts({output: payload}):
        pass


def capture_dataset(db: sqlite3.Connection, name: str, basis: str, stage: str,
                    database: Path, dataset_version: str | None) -> Snapshot:
    dataset = find_dataset(db, name)
    return capture(dataset, dataset_articles(db, dataset["DatasetID"]), eligibility(basis, False), basis=basis, stage=stage,
                   source={"database": database.name, "provenance": "research_snapshot"}, dataset_version=dataset_version)


def verify_artifact(path: Path, experiment: str, ids: list[str], fingerprint_value: str, *,
                    plan_sha256: str, predictions_sha256: str, request_hashes: dict[str, str]) -> tuple[dict[str, str], str]:
    data = path.read_bytes()
    with StringIO(data.decode("utf-8-sig"), newline="") as stream:
        rows = [row for row in csv.DictReader(stream) if row.get("experiment_id") == experiment]
    historical = {row.get("article_id"): row.get("reference_decision_raw") for row in rows}
    if (historical.keys() != set(ids) or fingerprint(historical) != fingerprint_value
            or any(row.get("references_sha256") != fingerprint_value or row.get("reference_source") !=
                   "Articles.ScreenedDecision" or row.get("reference_decision_raw") not in REFERENCE_LABELS
                   or row["reference_decision_raw"] != historical[row["article_id"]]
                   or row.get("reference_decision") != REFERENCE_LABELS[row["reference_decision_raw"]] for row in rows)):
        raise ValueError("The archived article IDs, references or fingerprint do not verify the historical sample.")
    for row in rows:
        expected = {"experiment_input_sha256": plan_sha256, "predictions_sha256": predictions_sha256,
                    "request_sha256": request_hashes[row["article_id"]]}
        if any(row.get(key) and row[key] != value for key, value in expected.items()):
            raise ValueError("The archive's inference evidence differs from the stored experiment.")
    return historical, hashlib.sha256(data).hexdigest()
