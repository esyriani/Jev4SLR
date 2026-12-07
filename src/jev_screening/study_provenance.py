"""Canonical study manifests and exact inference request verification."""

import hashlib
import json
import sqlite3


def json_bytes(data) -> bytes:
    return (json.dumps(data, indent=2, default=str) + "\n").encode("utf-8")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def inference_signature(request: bytes) -> str:
    body = json.loads(request)
    if set(body) != {"model", "state", "questions", "provider"} or set(body["state"]) != {"title", "abstract"}:
        raise ValueError("An inference request has unexpected fields.")
    state = body.pop("state")
    if not all(isinstance(value, str) and value.strip() for value in state.values()):
        raise ValueError("An inference request lacks a title or abstract.")
    return digest(json.dumps(body, separators=(",", ":")).encode("ascii"))


def verify_request(request: bytes, reference: sqlite3.Row, expected_signature: str) -> None:
    state = json.loads(request)["state"]
    if (state != {"title": reference["Title"], "abstract": reference["Abstract"]}
            or inference_signature(request) != expected_signature):
        raise ValueError(f"Unfrozen inference payload for {reference['article_id']!r}.")
