"""Ordered native outcomes stored with an optional registered protocol."""

import json
import re
import sqlite3
from dataclasses import asdict, dataclass
from pathlib import Path

from . import exclusion_formulation, screening
from .reference_snapshots import fingerprint

ARCHIVED_PREFIX = "protocol:"


@dataclass(frozen=True)
class OutcomeDefinition:
    identifier: str
    description: str


@dataclass(frozen=True)
class Protocol:
    version: int
    instructions: str
    primitive: str
    outcomes: tuple[OutcomeDefinition, ...]
    parent: str | None = None

    @property
    def criteria(self) -> dict[str, str]:
        return {item.identifier: item.description for item in self.outcomes}

    @property
    def sha256(self) -> str:
        return fingerprint(asdict(self))

    def validate(self, primitive: str, options: int) -> None:
        if self.primitive != primitive:
            raise ValueError("The request primitive must match the registered protocol.")
        expected = screening.NOUL_CRITERIA if primitive == "noul" else screening.choice_criteria(options)
        labels = [item.identifier for item in self.outcomes]
        if len(labels) != len(expected) or set(labels) != set(expected):
            raise ValueError("Protocol outcomes must contain each supported native identifier exactly once.")


def read(path: Path) -> Protocol:
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict) or type(value.get("version")) is not int or value["version"] != 1:
        raise ValueError("Unsupported screening protocol configuration version.")
    try:
        outcomes = tuple(OutcomeDefinition(**outcome) for outcome in value.pop("outcomes"))
        protocol = Protocol(**value, outcomes=outcomes)
        if (protocol.primitive not in screening.PRIMITIVES or not protocol.instructions.strip()
                or any(not isinstance(item.identifier, str) or not item.description.strip() for item in outcomes)
                or (protocol.parent is not None and not protocol.parent.strip())):
            raise ValueError("Protocol instructions, native descriptions and parent identifiers must contain text.")
        protocol.validate(protocol.primitive, len(protocol.outcomes))
    except (AttributeError, KeyError, TypeError) as exc:
        raise ValueError("Invalid screening protocol configuration.") from exc
    return protocol


def archive_path(db: sqlite3.Connection, digest: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError("Invalid registered protocol fingerprint.")
    path = Path(next(row[2] for row in db.execute("PRAGMA database_list") if row[1] == "main"))
    return path.with_name(path.name + ".jev-protocols") / f"{digest}.json"


def for_request(db: sqlite3.Connection, row: sqlite3.Row, primitive: str, options: int) -> Protocol:
    if row["adapted_file"].startswith(ARCHIVED_PREFIX):
        digest = row["adapted_file"].removeprefix(ARCHIVED_PREFIX)
        protocol = read(archive_path(db, digest))
        if protocol.sha256 != digest or protocol.instructions != row["instructions"]:
            raise ValueError("The archived protocol configuration differs from the registered fingerprint.")
        protocol.validate(primitive, options)
        return protocol
    prompt = row["prompt_id"]
    criteria = exclusion_formulation.native_criteria(prompt, primitive, options)
    if criteria is None:
        criteria = screening.NOUL_CRITERIA if primitive == "noul" else screening.choice_criteria(options)
    return Protocol(1, row["instructions"], primitive, tuple(OutcomeDefinition(*item) for item in criteria.items()),
                    exclusion_formulation.PARENT_PROMPTS.get(prompt))
