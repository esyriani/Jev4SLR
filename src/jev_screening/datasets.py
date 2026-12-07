"""Load article text, local reference decisions, and screening protocols."""

import csv
import hashlib
from difflib import unified_diff
import io
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from .screening import EXCLUDE, INCLUDE

ARTICLES_COLUMNS = ("article_id", "title", "abstract")
REFERENCES_COLUMNS = ("article_id", "reference_decision")


@dataclass(frozen=True)
class Article:
    title: str
    abstract: str


@contextmanager
def read_csv_snapshot(path: Path):
    raw = path.read_bytes()
    with io.StringIO(raw.decode("utf-8-sig"), newline="") as stream:
        yield csv.DictReader(stream, strict=True), hashlib.sha256(raw).hexdigest()


def _load_rows(path: Path, columns: tuple[str, ...]) -> tuple[dict[str, dict[str, str]], str]:
    rows = {}
    with read_csv_snapshot(path) as (reader, digest):
        header = reader.fieldnames or []
        if len(header) != len(columns) or set(header) != set(columns):
            raise ValueError(f"{path}: expected CSV columns {', '.join(columns)}.")
        for row in reader:
            line = f"{path}, line {reader.line_num}"
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"{line}: wrong number of fields.")
            article_id = row["article_id"]
            if not article_id.strip():
                raise ValueError(f"{line}: article_id is required.")
            if article_id in rows:
                raise ValueError(f"{line}: duplicate article_id {article_id!r}.")
            rows[article_id] = row
    if not rows:
        raise ValueError(f"{path}: CSV contains no articles.")
    return rows, digest


def load_articles(path: Path) -> tuple[dict[str, Article], str]:
    rows, fingerprint = _load_rows(path, ARTICLES_COLUMNS)
    articles = {}
    for article_id, row in rows.items():
        if not row["title"].strip():
            raise ValueError(f"{path}: article {article_id!r} is missing a title.")
        articles[article_id] = Article(row["title"], row["abstract"])
    return articles, fingerprint


def load_references(path: Path) -> tuple[dict[str, str], str]:
    rows, fingerprint = _load_rows(path, REFERENCES_COLUMNS)
    decisions = {}
    for article_id, row in rows.items():
        decision = row["reference_decision"]
        if decision not in (INCLUDE, EXCLUDE):
            raise ValueError(f"{path}: reference_decision for {article_id!r} must be INCLUDE or EXCLUDE.")
        decisions[article_id] = decision
    return decisions, fingerprint


def load_protocol(path: Path) -> tuple[str, str]:
    raw = path.read_bytes()
    instructions = raw.decode("utf-8")
    if not instructions.removeprefix("\ufeff").strip():
        raise ValueError("protocol file must contain screening instructions")
    return instructions, hashlib.sha256(raw).hexdigest()


def protocol_diff(before: str, after: str, parent: str, variant: str) -> str:
    lines = unified_diff(before.splitlines(keepends=True), after.splitlines(keepends=True),
                         fromfile=parent, tofile=variant)
    return "".join(line if line.endswith(("\n", "\r")) else line + "\n\\ No newline at end of file\n"
                   for line in lines)
