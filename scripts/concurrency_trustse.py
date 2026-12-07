"""Freeze, execute, and evaluate TRUSTSE concurrency blocks."""

import argparse
import json
import random
import sqlite3
from collections import Counter
from dataclasses import replace
from pathlib import Path

from jev_screening import evaluation_reports as reports, experiment_db as store, experiments
from jev_screening.execution_log import log_path
from jev_screening.storage import new_artifacts
from scripts.repeat_trustse import EXPECTED_BUILD, PARENTS, read_manifest as read_stability_manifest, verify_group, verify_repetition, verify_requests
from scripts.validate_trustse import D2, DESCRIPTIVE, digest, json_bytes, verify_sample

LEVELS = (1, 2, 4, 8, 16)
BLOCKS = 3
STUDY_BLOCKS = {"7C": BLOCKS, "7D": 2}
SEED = 20261207
MANIFEST = "concurrency-manifest.json"
SESSION_EVIDENCE = "execution-evidence.jsonl"
HISTORICAL_FINGERPRINTS = ("experiment_input_sha256", "predictions_sha256", "references_sha256", "prompt_sha256")


def schedule(seed: int, increment: str = "7C") -> list[dict]:
    rng = random.Random(seed)
    rows = []
    for block in range(1, STUDY_BLOCKS[increment] + 1):
        cells = [(parent, level) for parent in PARENTS for level in LEVELS]
        rng.shuffle(cells)
        for position, (parent, level) in enumerate(cells, 1):
            prefix = parent if increment == "7C" else f"{parent}-{increment}"
            rows.append({"experiment_id": f"{prefix}-C{level:02d}-R{block:02d}", "parent_experiment": parent,
                         "block": block, "block_position": position, "concurrency": level, "repetition": block})
    return rows


def plan(database: Path, output: Path, historical: Path, seed: int, increment: str = "7C") -> None:
    if output.exists():
        raise ValueError(f"Output already exists at {output}.")
    old = read_stability_manifest(historical)
    groups, ordered = {}, schedule(seed, increment)
    with store.open_database(database) as db:
        _, _, sample_csv = verify_sample(db)
        if digest(sample_csv) != old["sample_sha256"]:
            raise ValueError("The 7A sample and current D2 fingerprint differ.")
        for parent, group in old["groups"].items():
            verify_group(db, parent, group)
            evidence = group["historical"]
            if evidence["returned_build"] != EXPECTED_BUILD or evidence["config"]["model"] != "typesafe/jev-1.14":
                raise ValueError(f"{parent} does not use the frozen model and build.")
            historical_runs = {}
            for name in group["repetitions"]:
                report = reports.evaluate(db, name)
                reports._require_complete([report])
                historical_runs[name] = {field: report.summary[field] for field in HISTORICAL_FINGERPRINTS}
            groups[parent] = {"parent": evidence, "frozen_threshold": group["frozen_threshold"], "historical_7a": historical_runs}
        for cell in ordered:
            name, parent = cell["experiment_id"], cell["parent_experiment"]
            if experiments.selected_attempts(db, name):
                raise ValueError(f"{name} already has attempts. Use its existing study manifest.")
            candidate = experiments.prepare(db, replace(experiments.load_config(db, parent), name=name))
            verify_requests(groups[parent]["parent"]["request_sha256"], candidate.requests)
            cell["experiment_input_sha256"] = candidate.fingerprint
            experiments.dry_run(db, candidate, concurrency=cell["concurrency"])
    document = {"increment": increment, "seed": seed, "planned_utc": store.utc_now(), "sample_id": D2,
                "sample_sha256": old["sample_sha256"], "historical_manifest_sha256": digest((historical / "repetition-manifest.json").read_bytes()),
                "expected_returned_build": EXPECTED_BUILD, "confidence_grid": list(DESCRIPTIVE),
                "initial_request_budget": len(ordered) * 30, "runs": ordered, "groups": groups}
    with new_artifacts({output / MANIFEST: json_bytes(document)}, directory=output):
        pass


def read_manifest(output: Path, increment: str = "7C") -> dict:
    document = json.loads((output / MANIFEST).read_bytes())
    if (document["increment"] != increment or document["sample_id"] != D2
            or document["initial_request_budget"] != len(PARENTS) * len(LEVELS) * STUDY_BLOCKS[increment] * 30
            or document["confidence_grid"] != list(DESCRIPTIVE) or document["expected_returned_build"] != EXPECTED_BUILD
            or tuple(document["groups"]) != tuple(PARENTS)
            or [{k: v for k, v in row.items() if k != "experiment_input_sha256"} for row in document["runs"]] != schedule(document["seed"], increment)):
        raise ValueError(f"The {increment} schedule or fixed settings differ from the frozen design.")
    for parent, group in document["groups"].items():
        evidence = group["parent"]
        if (group["frozen_threshold"] != PARENTS[parent] or evidence["config"]["backend"] != "openrouter"
                or evidence["config"]["sample"] != D2 or evidence["returned_build"] != EXPECTED_BUILD):
            raise ValueError(f"Unexpected provenance for {parent}.")
    return document


def verify_study(db, document):
    _, _, sample = verify_sample(db)
    if digest(sample) != document["sample_sha256"]:
        raise ValueError("The D2 sample has changed since the study was planned.")
    for parent, group in document["groups"].items():
        verify_group(db, parent, {"historical": group["parent"], "repetitions": {
            name: frozen["experiment_input_sha256"] for name, frozen in group["historical_7a"].items()}})
        for name, frozen in group["historical_7a"].items():
            summary = reports.evaluate(db, name).summary
            if any(summary[key] != value for key, value in frozen.items()):
                raise ValueError(f"The historical stability evidence has changed for {name}.")
    for row in document["runs"]:
        verify_repetition(db, row["experiment_id"], document["groups"][row["parent_experiment"]]["parent"], row["experiment_input_sha256"])


def execution_evidence(database: Path, output: Path, document: dict, *, frozen: bool = True) -> list[dict]:
    source = output / SESSION_EVIDENCE
    path = source if frozen and source.exists() else log_path(database)
    if not path.exists():
        return []
    names = {row["experiment_id"]: row for row in document["runs"]}
    seen = []
    with path.open(encoding="utf-8") as file:
        for line in file:
            row = json.loads(line)
            if (name := row["experiment_id"]) not in names:
                continue
            design = names[name]
            if (row["configured_concurrency"] != design["concurrency"] or row["backend"] != "openrouter"
                    or row["experiment_input_sha256"] != design["experiment_input_sha256"]
                    or (row.get("actual_maximum_in_flight") or 0) > design["concurrency"]):
                raise ValueError(f"Execution settings or measurements do not match the frozen plan for {name}.")
            seen.append(row)
    starts = list(dict.fromkeys(row["experiment_id"] for row in seen if row["event"] == "session_started"))
    if starts != list(names)[:len(starts)]:
        raise ValueError("Execution order differs from the randomized block schedule.")
    return seen


def run(database: Path, output: Path, increment: str = "7C") -> int:
    document = read_manifest(output, increment)
    # Protect the order across runs as well as the runner's per-database execution lock.
    with experiments.execution_lock(output / "block-schedule"), store.open_database(database) as db:
        verify_study(db, document)
        execution_evidence(database, output, document, frozen=False)
        for row in document["runs"]:
            name, level = row["experiment_id"], row["concurrency"]
            evidence = document["groups"][row["parent_experiment"]]["parent"]
            selected = experiments.selected_attempts(db, name)
            if len(selected) == len(evidence["members"]) and all(a["status"] == "ok" for a in selected.values()):
                continue
            config = experiments.load_config(db, name)
            candidate = experiments.prepare(db, config)
            verify_requests(evidence["request_sha256"], candidate.requests)
            print(f"Block {row['block']} position {row['block_position']} | {name} concurrency {level}", flush=True)
            limited = set()

            def stop_on_persistent_failure(article, attempt, outcome):
                if outcome.exchange.http_status == 429:
                    limited.add(article)
                if len(limited) >= 3 or (outcome.error and outcome.exchange.retryable and attempt >= config.max_attempts):
                    print(f"Persistent provider failures in {name}. Draining dispatched requests and stopping the block.", flush=True)
                    raise KeyboardInterrupt

            code = experiments.execute(db, database, config, concurrency=level, on_attempt=stop_on_persistent_failure)
            verify_repetition(db, name, evidence, row["experiment_input_sha256"])
            selected = experiments.selected_attempts(db, name)
            if code or len(selected) != 30 or any(a["status"] != "ok" for a in selected.values()):
                print(f"{name} is incomplete. Evidence has been retained.", flush=True)
                return code or 1
        execution_evidence(database, output, document, frozen=False)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("plan", "run", "report", "plot"))
    parser.add_argument("--database", type=Path, default=store.DEFAULT_DATABASE)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--historical", type=Path, default=Path("results/evaluation/trustse-cot-openrouter-7a"))
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--increment", choices=STUDY_BLOCKS, default="7C")
    args = parser.parse_args(argv)
    try:
        if args.phase == "plan":
            plan(args.database, args.output, args.historical, args.seed, args.increment)
        elif args.phase == "run":
            return run(args.database, args.output, args.increment)
        elif args.phase == "report":
            from scripts.trustse_concurrency_reports import report
            report(args.database, args.output, args.increment)
        else:
            from scripts.trustse_concurrency_reports import plot
            plot(args.output, args.increment)
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.exit(1, f"Error: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
