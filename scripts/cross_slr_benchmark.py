"""Validate, monitor, and run frozen cross-SLR benchmark plans."""

import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

from jev_screening import experiment_db as store, experiments, reference_snapshots as refs
from jev_screening.execution_log import log_path
from jev_screening.storage import csv_bytes, new_artifacts
from jev_screening.study_provenance import digest
from scripts import compare_trustse as trustse

ROOT = trustse.RESULTS / "10-cross-slr"
MANIFEST = trustse.MANIFEST
DATABASE = trustse.DATABASE


def load_plan(path):
    manifest = json.loads((path / MANIFEST).read_bytes())
    if manifest["study"] == "9":
        manifest, policies = trustse.load_plan(path)
        return {**manifest, "dataset": "TRUSTSE", "blockers": []}, policies
    frozen, policies = trustse.frozen_policy(path / trustse.FROZEN)
    if (manifest["study"] != "10" or manifest["concurrency"] != trustse.CONCURRENCY
            or manifest["policy_sha256"] != frozen["policy_sha256"]
            or manifest["plans"].keys() != policies.keys()
            or refs.fingerprint({key: value for key, value in manifest.items() if key != "plan_sha256"})
            != manifest["plan_sha256"]):
        raise ValueError(f"Benchmark manifest validation failed for {path}.")
    for name, sha in manifest["immutable_files"].items():
        if digest((path / name).read_bytes()) != sha:
            raise ValueError(f"Benchmark artifact has changed: {path / name}")
    return manifest, policies


def validate(db, manifest, policies, path):
    snapshot = refs.load(path / "reference-snapshot.json")
    ids = [ref.article.article_id for ref in snapshot.references]
    saved = store.sample_snapshot(store.sample_record(db, manifest["sample_id"]))
    if (saved is None or snapshot.sha256 != manifest["reference_snapshot_sha256"] or snapshot.sha256 != saved.sha256
            or refs.fingerprint(ids) != manifest["membership_sha256"]
            or refs.dataset_fingerprint(snapshot.dataset_id, refs.dataset_articles(db, snapshot.dataset_id),
                                        snapshot.rules) != manifest["dataset_sha256"]):
        raise ValueError(f"{manifest['dataset']} reference or cohort fingerprint verification failed.")
    validated = {}
    for name, plan in manifest["plans"].items():
        policy = policies[name]
        config = experiments.load_config(db, plan["experiment_id"])
        prepared = experiments.prepare(db, config, register=False)
        if ((config.dataset, config.sample, config.backend, config.model, config.primitive, config.choice_options)
            != (manifest["dataset"], manifest["sample_id"], "openrouter", policy["model"],
                policy["primitive"], policy["choice_options"])
                or list(prepared.requests) != ids
                or prepared.fingerprint != plan["experiment_input_sha256"]
                or {key: digest(body) for key, body in prepared.requests.items()} != plan["request_sha256"]):
            raise ValueError(f"{config.name} frozen request fingerprint verification failed.")
        instructions = store.read_prompt(db, snapshot.dataset_id, config.prompt)["instructions"]
        for ref in snapshot.references:
            article = ref.article
            trustse.verify_request(prepared.requests[article.article_id], policy, article, instructions)
        validated[name] = prepared
    return validated


def status(db, config, saved, expected_build):
    attempts = db.execute(
        """SELECT article_id, attempt, status, retryable, request_json, model_returned, input_tokens, output_tokens, cost_usd
        FROM jev_attempts WHERE experiment_id = ?""",
        (config.name,),
    ).fetchall()
    if any(digest(row["request_json"]) != saved.get(row["article_id"]) for row in attempts):
        raise ValueError(f"{config.name} contains attempts outside the frozen requests.")
    selected = experiments.selected_attempts(db, config.name)
    counts = Counter(row["status"] for row in selected.values())
    drift = any(row["model_returned"] not in (None, expected_build) for row in attempts) or any(
                row["status"] == "ok" and (row["model_returned"] != expected_build
                or bool((row["response_id"] or "").startswith("mock-")) != (config.backend == "mock"))
                for row in selected.values())
    fixed_failures = sum(row["status"] == "error" and
                         (not row["retryable"] or row["attempt"] >= config.max_attempts)
                         for row in selected.values())
    remaining = len(saved) - counts["ok"]
    state = ("model_or_backend_mismatch" if drift else "complete" if remaining == 0 else
             "failed" if fixed_failures == remaining else "incomplete")
    usage = {}
    for field in ("input_tokens", "output_tokens", "cost_usd"):
        recorded = [Decimal(row[field]) for row in attempts if row[field] is not None]
        usage[field] = sum(recorded) if recorded else None
    return dict(dataset=config.dataset, experiment_id=config.name, backend=config.backend, state=state,
                articles=len(saved), accepted=counts["ok"], remaining=remaining, failed_articles=counts["error"],
                terminal_failures=fixed_failures, attempts=len(attempts),
                failed_attempts=sum(row["status"] == "error" for row in attempts),
                retries=sum(row["attempt"] > 1 for row in attempts), **usage)


def run_one(db, database, config, saved, policy, concurrency):
    expected = config.model if config.backend == "mock" else policy["returned_build"]
    before = status(db, config, saved, expected)
    if before["state"] in {"complete", "failed"}:
        return 0, before
    if before["state"] == "model_or_backend_mismatch":
        raise ValueError(f"{config.name} contains evidence from an unexpected build or backend.")
    unexpected = set()

    def check_build(_key, _attempt, outcome):
        build = outcome.exchange.metadata.get("model_returned")
        if build != expected and (build is not None or outcome.error is None):
            unexpected.add(str(build))
            raise KeyboardInterrupt

    exit_code = experiments.execute(db, database, config, concurrency=concurrency, on_attempt=check_build)
    after = status(db, config, saved, expected)
    if unexpected or after["state"] == "model_or_backend_mismatch":
        print(f"{config.name} returned {', '.join(sorted(unexpected)) or 'an unexpected build'}. Dispatch stopped.")
        return 3, after
    return exit_code, after


def select(root, trustse_path, dataset):
    paths = {"TRUSTSE": trustse_path}
    if root.is_dir():
        for path in sorted(root.iterdir()):
            if (path / MANIFEST).is_file():
                name = path.name.upper()
                if name in paths:
                    raise ValueError(f"Multiple benchmark plans for {name}.")
                paths[name] = path
    if dataset:
        if dataset not in paths:
            raise ValueError(f"No prepared benchmark for {dataset}.")
        return {dataset: paths[dataset]}
    return paths


def _print(row, blockers=()):
    print(f"{row['dataset']} / {row['experiment_id']} [{row['backend']}] {row['state']} | "
          f"accepted {row['accepted']}/{row['articles']} | remaining {row['remaining']} | "
          f"failed articles {row['failed_articles']} | attempts {row['attempts']} | retries {row['retries']}", flush=True)
    if blockers:
        print("  " + " ".join(blockers), flush=True)


def workflow(args):
    rows, exit_code, stopped = [], 0, False
    for name, path in select(args.root, args.trustse, args.dataset).items():
        manifest, policies = load_plan(path)
        if manifest["dataset"] != name:
            raise ValueError(f"{path} has a different dataset identity in its manifest.")
        source = path / DATABASE
        with store.open_database(source, writable=False) as db:
            db.execute("BEGIN")
            prepared = validate(db, manifest, policies, path)
            if args.phase == "validate":
                print(f"{name} verified {sum(len(plan.requests) for plan in prepared.values())} frozen requests "
                      f"and the reference snapshot.", flush=True)
            if args.phase in ("validate", "status"):
                for key, plan in prepared.items():
                    if args.configuration is None or key == args.configuration:
                        row = status(db, plan.config, manifest["plans"][key]["request_sha256"], policies[key]["returned_build"])
                        _print(row, manifest["blockers"])
                        if row["state"] == "model_or_backend_mismatch":
                            exit_code = 3
                continue
            database = source
            if args.phase == "mock":
                database = args.mock_output / name / DATABASE
                if database.resolve() == source.resolve():
                    raise ValueError("MockJev requires a separate evidence database.")
                database.parent.mkdir(parents=True, exist_ok=True)
                if not database.exists():
                    with closing(sqlite3.connect(database)) as sandbox:
                        db.backup(sandbox)
                        with sandbox:
                            sandbox.execute("DELETE FROM jev_attempts")
        if args.phase == "mock":
            # Validate against the source anew on every invocation. Requests are also
            # checked against the mock database before any MockJev attempt is submitted.
            print(f"{name} MockJev evidence at {database}", flush=True)
        with store.open_database(database, writable=False) as db:
            if args.phase == "mock":
                db.execute("BEGIN")
                validate(db, manifest, policies, path)
                db.commit()
                if db.execute("""SELECT 1 FROM jev_attempts a JOIN jev_experiments e
                    ON a.experiment_id = e.experiment_id WHERE e.backend != 'mock' LIMIT 1""").fetchone():
                    raise ValueError("MockJev requires a separate evidence database.")
            for key, plan in prepared.items():
                if args.configuration is not None and key != args.configuration:
                    continue
                config = plan.config
                saved = manifest["plans"][key]["request_sha256"]
                expected = policies[key]["returned_build"]
                if args.phase == "mock":
                    config = replace(config, name=config.name + "-MOCK", backend="mock")
                    expected = config.model
                row = status(db, config, saved, expected)
                if args.phase != "mock" and manifest["blockers"]:
                    row["state"] = "blocked"
                    exit_code = exit_code or 2
                elif row["state"] == "model_or_backend_mismatch":
                    exit_code, stopped = 3, True
                elif not stopped and row["state"] not in {"complete", "failed"}:
                    with store.open_database(database) as writable:
                        if args.phase == "mock":
                            mock = experiments.prepare(writable, config)
                            if mock.requests != plan.requests:
                                raise ValueError(f"{config.name} differs from the frozen benchmark requests.")
                        code, row = run_one(writable, database, config, saved, policies[key], args.concurrency)
                    if args.phase != "mock" and row["state"] != "model_or_backend_mismatch":
                        codes = {r[0] for r in db.execute(
                            "SELECT http_status FROM jev_attempts WHERE experiment_id = ?", (config.name,))}
                        stopped = bool(codes & {401, 402, 403})
                    if code in (3, 130):
                        exit_code, stopped = code, True
                    else:
                        exit_code = exit_code or code
                rows.append({**row, "configuration": key, "database": str(database), "log": str(log_path(database))})
                _print(row, manifest["blockers"] if row["state"] == "blocked" else ())
    if rows:
        if args.summary:
            with new_artifacts({args.summary: csv_bytes(tuple(rows[0]), (row.values() for row in rows))}):
                pass
        print("Execution summary: " + ", ".join(f"{count} {state}"
              for state, count in Counter(row["state"] for row in rows).items()), flush=True)
        if not exit_code:
            exit_code = int(any(row["state"] != "complete" for row in rows))
    return exit_code


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("validate", "status", "run", "resume", "mock"))
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--trustse", type=Path, default=trustse.OUTPUT)
    parser.add_argument("--dataset", type=str.upper)
    parser.add_argument("--configuration", choices=tuple(trustse.EXPECTED))
    parser.add_argument("--concurrency", type=int, default=trustse.CONCURRENCY)
    parser.add_argument("--summary", type=Path, help="Optional new CSV path for the execution summary.")
    parser.add_argument("--mock-output", type=Path, default=trustse.RESULTS / "10-cross-slr-mock")
    args = parser.parse_args(argv)
    try:
        experiments.validate_concurrency(args.concurrency)
        if args.summary and args.summary.exists():
            raise ValueError(f"Choose a new execution summary path. {args.summary} already exists.")
        return workflow(args)
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
