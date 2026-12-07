"""Conservative article correspondence for comparative screening evidence."""

import re
import unicodedata
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from difflib import SequenceMatcher
from urllib.parse import unquote

from .research import REFERENCE_LABELS


def formatting(value: str | None) -> str:
    return " ".join(unicodedata.normalize("NFC", value or "").split())


def title_key(value: str | None) -> str:
    return formatting(value).casefold()


def doi_key(value: str | None) -> str:
    normalized = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", unquote(title_key(value)))
    return normalized if re.fullmatch(r"10\.\d{4,9}/\S+", normalized) else ""


@dataclass(frozen=True)
class Record:
    article_id: str | None
    title: str | None = None
    abstract: str | None = None
    doi: str | None = None
    bibtex: str | None = None
    authors: str | None = None
    year: str | None = None
    venue: str | None = None
    screening: str | None = None
    final: str | None = None

    def label(self, field: str = "screening") -> str | None:
        return REFERENCE_LABELS.get(getattr(self, field))

    @property
    def eligible(self) -> bool:
        return bool(formatting(self.title) and formatting(self.abstract) and self.label())


@dataclass(frozen=True)
class Match:
    source: str
    target: str | None
    status: str
    method: str
    evidence: str | None = None
    score: float | None = None


def bibliographic_key(article: Record) -> str:
    key = re.sub(r"[\W_]+", "", title_key(article.title))
    authors = re.sub(r"[\W_]+", "", title_key(article.authors))
    years = article.year or ""
    if not years:
        year = re.search(r"\byear\s*=\s*[{\"]?(\d{4})", article.bibtex or "", re.IGNORECASE)
        years = year[1] if year else ""
    return f"{key}|{authors}|{years}" if key and authors and re.fullmatch(r"\d{4}", years) else ""


EXACT_KEYS: tuple[tuple[str, Callable[[Record], str]], ...] = (
    ("article_id", lambda row: row.article_id or ""),
    ("normalized_doi", lambda row: doi_key(row.doi)),
    ("normalized_title", lambda row: title_key(row.title)),
    ("title_author_year", bibliographic_key),
)


def index(records: dict[str, Record], key: Callable[[Record], str]) -> dict[str, list[str]]:
    values = defaultdict(list)
    for record_id, record in sorted(records.items()):
        value = key(record)
        if value:
            values[value].append(record_id)
    return values


def align(source: dict[str, Record], target: dict[str, Record], *, approximate: bool = True) -> list[Match]:
    """Accept reciprocal unique exact evidence. Keep conflicts and fuzzy candidates for review."""
    open_source, open_target = set(source), set(target)
    result = []
    collisions = {doi for records in (source, target) for doi, ids in index(records, lambda row: doi_key(row.doi)).items()
                  if len(ids) > 1}

    def doi_title(row):
        doi, title = doi_key(row.doi), title_key(row.title)
        return f"{doi} | {title}" if doi in collisions and title else ""

    def doi_title_bibtex(row):
        identity, bibtex = doi_title(row), formatting(row.bibtex)
        return f"{identity} | {bibtex}" if identity and bibtex else ""

    refinements = (("shared_doi_title_bibtex", doi_title_bibtex), ("shared_doi_title", doi_title))
    for method, key in (*EXACT_KEYS[:1], *refinements, *EXACT_KEYS[1:]):
        left, right = index(source, key), index(target, key)
        reviewed = set()
        for value in sorted(left.keys() & right.keys()):
            for a in left[value]:
                if a not in open_source:
                    continue
                unique = len(left[value]) == len(right[value]) == 1
                if method.startswith("shared_doi_") and not unique:
                    continue
                reviewed.add(a)
                for b in right[value]:
                    doi_a, doi_b = doi_key(source[a].doi), doi_key(target[b].doi)
                    conflict = method in ("normalized_title", "title_author_year") and doi_a and doi_b and doi_a != doi_b
                    if unique and b in open_target and not conflict:
                        result.append(Match(a, b, "matched", method, value))
                        open_target.remove(b)
                    else:
                        reason = "conflicting_doi" if conflict else method
                        result.append(Match(a, b, "ambiguous", reason, value))
        open_source -= reviewed
    for a in sorted(open_source):
        title = title_key(source[a].title)
        proposals = []
        if approximate and len(title) >= 15:
            for b, other in sorted(target.items()):
                candidate = title_key(other.title)
                if not candidate:
                    continue
                similarity = SequenceMatcher(None, title, candidate, autojunk=False)
                if similarity.quick_ratio() >= .88 and (score := similarity.ratio()) >= .88:
                    proposals.append(Match(a, b, "ambiguous", "approximate_title", score=round(score, 6)))
        result.extend(proposals or [Match(a, None, "unmatched", "no_bibliographic_evidence" if not title else "no_match")])
    return sorted(result, key=lambda match: (match.source, match.status, match.target or ""))


def field_difference(left: str | None, right: str | None, *, doi: bool = False) -> str:
    if left == right:
        return "exact"
    if formatting(left) == formatting(right) or (doi and doi_key(left) and doi_key(left) == doi_key(right)):
        return "formatting_only"
    if not formatting(left) or not formatting(right):
        return "presence_changed"
    return "substantive"
