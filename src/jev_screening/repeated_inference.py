"""Verify accepted inference and the provenance of repeated runs."""

import json
import sqlite3
from dataclasses import asdict

from . import evaluation_reports as reports, experiments, screening
from .study_provenance import digest


def verify_requests(expected: dict[str, str], requests: dict[str, bytes]) -> None:
    if list(expected) != list(requests) or any(digest(value) != expected[key] for key, value in requests.items()):
        raise ValueError("The ordered articles or inference payloads do not match the frozen requests.")
    for key, body in requests.items():
        payload = json.loads(body)
        if (set(payload) != {"model", "state", "questions", "provider"}
                or set(payload["state"]) != {"title", "abstract"}
                or list(payload["questions"]) != [screening.QUESTION_ID]
                or set(payload["questions"][screening.QUESTION_ID]) != {"type", "criteria", "instructions"}):
            raise ValueError(f"Unexpected inference fields for article {key!r}.")


def freeze_parent(db: sqlite3.Connection, parent: str) -> dict:
    result = reports.evaluate(db, parent, include_text=True, include_requests=True)
    reports.require_complete([result])
    config = result.evidence.config
    members = db.execute("SELECT ordinal, article_id FROM jev_sample_articles WHERE sample_id=? ORDER BY ordinal",
                         (config.sample,)).fetchall()
    requests = {row["article_id"]: result.evidence.requests[row["article_id"]] for row in members}
    hashes = {key: digest(body) for key, body in requests.items()}
    verify_requests(hashes, requests)
    if any(json.loads(requests[row["article_id"]])["state"] != {"title": row["title"], "abstract": row["abstract"]}
           for row in result.articles):
        raise ValueError(f"Article text differs from the accepted requests for {parent}.")
    builds = {row["model_returned"] for row in result.articles}
    if len(builds) != 1 or None in builds:
        raise ValueError(f"{parent} requires a single identifiable historical build.")
    fields = ("prompt_sha256", "references_sha256", "experiment_input_sha256", "predictions_sha256")
    return {"config": asdict(config) | {"threshold": str(config.threshold)},
            **{key: result.summary[key] for key in fields}, "returned_build": next(iter(builds)),
            "members": [dict(row) for row in members], "request_sha256": hashes}

def verify_repetition(db: sqlite3.Connection, name: str, parent: dict, input_sha256: str) -> None:
    config = experiments.load_config(db, name)
    encoded = asdict(config) | {"name": parent["config"]["name"], "threshold": str(config.threshold)}
    saved = db.execute("SELECT input_sha256 FROM jev_experiments WHERE experiment_id=?", (name,)).fetchone()[0]
    if encoded != parent["config"] or saved != input_sha256:
        raise ValueError(f"{name} differs from the registered repetition plan.")
    hashes = parent["request_sha256"]
    for article_id, request in db.execute("SELECT article_id, request_json FROM jev_attempts WHERE experiment_id=?", (name,)):
        if digest(request) != hashes.get(article_id):
            raise ValueError(f"{name} contains an attempt outside its identical-request plan.")


def verify_group(db: sqlite3.Connection, parent: str, group: dict) -> None:
    if freeze_parent(db, parent) != group["historical"]:
        raise ValueError(f"The historical evidence, sample or reference snapshot changed for {parent}.")
    for name, fingerprint in group["repetitions"].items():
        verify_repetition(db, name, group["historical"], fingerprint)
