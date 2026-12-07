"""Plan, run, or analyze the five identical TRUSTSE repetitions of each D2 parent."""

import argparse
import json
import sqlite3
from dataclasses import asdict, replace
from decimal import Decimal
from pathlib import Path
from time import perf_counter

from jev_screening import evaluation_reports as reports, experiment_db as store, experiments, screening
from jev_screening.storage import new_artifacts
from scripts.validate_trustse import D2, DESCRIPTIVE, digest, frozen_threshold, json_bytes, manifests, verify_sample

PARENTS = {"E02-D2": "0.81", "E03-MAYBE-D2": "0.65"}
EXPECTED_BUILD = "typesafe/jev-1.14-20261014"
REPETITIONS = 5
MANIFEST = "repetition-manifest.json"
EVENTS = "execution.jsonl"


def names(parent: str) -> list[str]:
    return [f"{parent}-R{i:02d}" for i in range(1, REPETITIONS + 1)]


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


def freeze_parent(db, parent: str) -> dict:
    result = reports.evaluate(db, parent, include_text=True, include_requests=True)
    reports._require_complete([result])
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


def prepare_repetitions(db, parent: str, evidence: dict) -> dict[str, str]:
    config = experiments.load_config(db, parent)
    hashes = evidence["request_sha256"]
    verify_requests(hashes, experiments.prepare(db, config).requests)
    repetitions = {}
    for name in names(parent):
        candidate = experiments.prepare(db, replace(config, name=name))
        verify_requests(hashes, candidate.requests)
        selected = experiments.selected_attempts(db, name)
        if selected.keys() - hashes.keys() or any(digest(row["request_json"]) != hashes[key] for key, row in selected.items()):
            raise ValueError(f"{name} contains an attempt outside its identical-request plan.")
        experiments.dry_run(db, candidate)
        repetitions[name] = candidate.fingerprint
    return repetitions


def plan(database: Path, output: Path, validation: Path) -> None:
    if output.exists():
        raise ValueError(f"Output already exists at {output}.")
    configs, points, hashes = manifests(validation)
    preflight_bytes = (validation / "preflight.json").read_bytes()
    preflight = json.loads(preflight_bytes)
    if hashes != preflight["manifests_sha256"]:
        raise ValueError("The Increment 5C manifests differ from their preflight evidence.")
    with store.open_database(database) as db:
        metadata, _, sample_csv = verify_sample(db)
        sample_sha = digest(sample_csv)
        if sample_sha != preflight["sample_sha256"] or sample_csv != (validation / "sample-D2.csv").read_bytes():
            raise ValueError("The saved D2 sample differs from the verified validation artifact.")
        groups = {}
        for parent, cutoff in PARENTS.items():
            base = parent.removesuffix("-D2")
            source = preflight["plans"][parent]
            evidence = freeze_parent(db, parent)
            config = evidence["config"]
            if (frozen_threshold(points, base) != Decimal(cutoff)
                    or config["model"] != "typesafe/jev-1.14" or config["backend"] != "openrouter"
                    or config["sample"] != D2 or evidence["returned_build"] != EXPECTED_BUILD
                    or evidence["prompt_sha256"] != configs[base]["prompt_sha256"]
                    or evidence["experiment_input_sha256"] != source["experiment_input_sha256"]
                    or evidence["request_sha256"] != source["request_sha256"]
                    or evidence["references_sha256"] != preflight["reference_sha256"]):
                raise ValueError(f"{parent} differs from the frozen Increment 5C evidence.")
            groups[parent] = {"historical": evidence, "frozen_threshold": cutoff,
                              "repetitions": prepare_repetitions(db, parent, evidence)}
    document = {"increment": "7A", "planned_utc": store.utc_now(), "sample_id": D2, "sample_sha256": sample_sha,
                "sample_seed": metadata["seed"], "source_manifest_sha256": hashes | {"preflight.json": digest(preflight_bytes)},
                "descriptive_thresholds": DESCRIPTIVE, "repetitions_per_parent": REPETITIONS, "groups": groups}
    with new_artifacts({output / MANIFEST: json_bytes(document)}, directory=output):
        pass


def read_manifest(output: Path) -> dict:
    document = json.loads((output / MANIFEST).read_bytes())
    if (document["increment"] != "7A" or document["sample_id"] != D2 or tuple(document["groups"]) != tuple(PARENTS)
            or tuple(document["descriptive_thresholds"]) != DESCRIPTIVE or document["repetitions_per_parent"] != REPETITIONS):
        raise ValueError("The repetition manifest does not match Increment 7A.")
    for parent, group in document["groups"].items():
        if (tuple(group["repetitions"]) != tuple(names(parent)) or group["frozen_threshold"] != PARENTS[parent]
                or group["historical"]["config"]["backend"] != "openrouter"):
            raise ValueError(f"Unexpected repetitions or settings for {parent}.")
    return document


def verify_repetition(db, name: str, parent: dict, input_sha256: str) -> None:
    config = experiments.load_config(db, name)
    encoded = asdict(config) | {"name": parent["config"]["name"], "threshold": str(config.threshold)}
    saved = db.execute("SELECT input_sha256 FROM jev_experiments WHERE experiment_id=?", (name,)).fetchone()[0]
    if encoded != parent["config"] or saved != input_sha256:
        raise ValueError(f"{name} differs from the registered repetition plan.")
    hashes = parent["request_sha256"]
    for article_id, request in db.execute("SELECT article_id, request_json FROM jev_attempts WHERE experiment_id=?", (name,)):
        if digest(request) != hashes.get(article_id):
            raise ValueError(f"{name} contains an attempt outside its identical-request plan.")


def verify_group(db, parent: str, group: dict) -> None:
    if freeze_parent(db, parent) != group["historical"]:
        raise ValueError(f"The historical evidence, sample or reference snapshot changed for {parent}.")
    for name, fingerprint in group["repetitions"].items():
        verify_repetition(db, name, group["historical"], fingerprint)


def run(database: Path, output: Path) -> int:
    document = read_manifest(output)
    with store.open_database(database) as db, (output / EVENTS).open("a", encoding="utf-8") as log:
        def record(fields):
            log.write(json.dumps(fields) + "\n")
            log.flush()

        for parent, group in document["groups"].items():
            verify_group(db, parent, group)
            for name in group["repetitions"]:
                selected = experiments.selected_attempts(db, name)
                if len(selected) == len(group["historical"]["members"]) and all(row["status"] == "ok" for row in selected.values()):
                    continue

                def log_attempt(article_id, attempt, outcome):
                    record({"event": "attempt", "experiment_id": name, "article_id": article_id, "attempt": attempt,
                            "observed_utc": store.utc_now(), "cache_headers": outcome.exchange.cache_headers})

                started_utc, started = store.utc_now(), perf_counter()
                code = experiments.execute(db, database, experiments.load_config(db, name), on_attempt=log_attempt)
                record({"event": "execution", "experiment_id": name, "started_utc": started_utc,
                        "ended_utc": store.utc_now(), "wall_seconds": perf_counter() - started, "exit_code": code})
                if code:
                    return code
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("plan", "run", "report", "plot"))
    parser.add_argument("--database", type=Path, default=store.DEFAULT_DATABASE)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--validation", type=Path, default=Path("results/evaluation/trustse-cot-openrouter-5c"))
    args = parser.parse_args(argv)
    try:
        if args.phase == "plan":
            plan(args.database, args.output, args.validation)
        elif args.phase == "run":
            return run(args.database, args.output)
        elif args.phase == "report":
            from scripts.trustse_stability_reports import report
            report(args.database, args.output)
        else:
            from scripts.trustse_stability_reports import plot
            plot(args.output)
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.exit(1, f"Error: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
