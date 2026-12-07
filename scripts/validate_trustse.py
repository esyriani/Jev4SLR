"""Freeze, dry-run, and report TRUSTSE Increment 5C without sending API requests."""

import argparse
import hashlib
import json
import sqlite3
from dataclasses import asdict, replace
from decimal import Decimal
from pathlib import Path

from jev_screening import evaluation_reports as reports, experiment_db as store, experiments, screening
from jev_screening.datasets import REFERENCES_COLUMNS, load_protocol
from jev_screening.research import REFERENCE_LABELS
from jev_screening.storage import csv_bytes, new_artifacts

D1 = "trustse-screening-30-seed42"
D2 = "trustse-screening-30-seed43"
PARENTS = ("E02", "E04", "E03-MAYBE", "E05")
DESCRIPTIVE = ("0.0", "0.2", "0.4", "0.6", "0.8", "0.9")
GRID = tuple(f"{i // 100}.{i % 100:02}" for i in range(101))
CONFIGURATION = "configuration-manifest.json"
OPERATING_POINTS = "operating-points-manifest.json"
SUPPORTED_EVALUATION_VERSIONS = {"4", reports.EVALUATION_VERSION}
AUDIT = Path("docs/trustse-provenance-audit.md")


def choose_d1_cutoff(summaries):
    """Choose minimum workload, then the lowest cutoff, among zero-FN D1 reports."""
    feasible = [row for row in summaries if row["FN"] == 0 and row["retention_recall"] == 1]
    return min(feasible, key=lambda row: (row["workload"], row["confidence_threshold"]), default=None)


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


def frozen_threshold(points: dict, parent: str) -> Decimal | None:
    """Return only the prespecified D1 value, including a feasible zero."""
    value = points[parent]["selected_threshold"]
    return Decimal(value) if value is not None else None


def freeze(database: Path, output: Path) -> None:
    configurations, selection = {}, {}
    audit = AUDIT.read_text(encoding="utf-8")
    with store.open_database(database, writable=False) as db:
        db.execute("BEGIN")
        sample = store.sample_record(db, D1)
        articles = store.sample_references(db, D1, include_text=True)
        if len(articles) != 30 or store.sample_composition(db, D1) != {"INCLUDE": 15, "EXCLUDE": 15}:
            raise ValueError("D1 must contain 15 articles per reference class.")
        for name in PARENTS:
            config = experiments.load_config(db, name)
            if config.sample != D1 or config.backend != "openrouter" or config.primitive != "choice":
                raise ValueError(f"{name} is not the expected OpenRouter Choice D1 experiment.")
            prompt = store.read_prompt(db, sample["dataset_id"], config.prompt)
            _, fingerprint = load_protocol(database.parent / prompt["adapted_file"])
            if fingerprint != prompt["adapted_sha256"]:
                raise ValueError(f"Saved protocol file for {name} differs from the registered prompt.")
            history = reports.evaluate(db, name, include_requests=True)
            reports._require_complete([history])
            builds = {row["model_returned"] for row in history.articles}
            if len(builds) != 1 or None in builds:
                raise ValueError(f"{name} does not have a verified common returned build.")
            requests = history.evidence.requests
            signatures = {inference_signature(request) for request in requests.values()}
            if len(signatures) != 1:
                raise ValueError(f"{name} has multiple inference configurations.")
            signature, = signatures
            for article in articles:
                verify_request(requests[article["article_id"]], article, signature)
                if json.loads(requests[article["article_id"]])["questions"]["screening"]["instructions"] != prompt["instructions"]:
                    raise ValueError(f"{name} request instructions do not match its registered prompt.")
            outcomes = json.loads(next(iter(requests.values())))["questions"]["screening"]["criteria"]
            if outcomes != screening.choice_criteria(config.choice_options):
                raise ValueError(f"{name} native Choice criteria differ from the runner's definitions.")
            prior = {field: history.summary[field] for field in
                     ("prompt_sha256", "experiment_input_sha256", "predictions_sha256", "references_sha256")}
            configurations[name] = {
                "parent_experiment": name, "validation_experiment": name + "-D2",
                "parent_config": dict(asdict(config), threshold=str(config.threshold)), "protocol_file": prompt["adapted_file"],
                "inference_configuration_sha256": signature, "expected_returned_build": next(iter(builds)),
                "native_choice_criteria": outcomes, **prior,
            }
            best = choose_d1_cutoff(reports.evaluate(db, name, Decimal(tau)).summary for tau in GRID)
            selection[name] = {
                "parent_experiment": name, "D1_predictions_sha256": prior["predictions_sha256"],
                "D1_references_sha256": prior["references_sha256"],
                "selected_threshold": str(best["confidence_threshold"]) if best else None,
                "D1_confusion_counts": {field: best[field] for field in reports.CONFUSION_FIELDS} if best else None,
                "D1_retention_recall": best["retention_recall"] if best else None,
                "D1_workload": best["workload"] if best else None,
            }
    manifest = {"development_sample": D1, "validation_sample": D2, "frozen_utc": store.utc_now(),
                "configurations": configurations}
    points = {"development_sample": D1, "candidate_grid": GRID, "descriptive_thresholds": DESCRIPTIVE,
              "feasibility": "FN = 0 and retention_recall = 1", "objective": "minimum workload",
              "tie_break": "smallest threshold", "evaluation_version": reports.EVALUATION_VERSION,
              "frozen_utc": store.utc_now(), "operating_points": selection}
    with new_artifacts({output / CONFIGURATION: json_bytes(manifest), output / OPERATING_POINTS: json_bytes(points),
                        output / "dataset-provenance-audit.md": (audit + "\n## Increment 5C gate\n\n"
                        "The audit established no additional fundamental incompatibility. The validation uses the stored "
                        "reference labels. Interpretation as title-and-abstract performance remains conditional on their provenance.\n")
                        .replace("](../", "](../../../").encode("utf-8")}, directory=output):
        pass
    for name, point in selection.items():
        print(f"{name}  cutoff {point['selected_threshold']}  D1 workload {point['D1_workload']}")


def manifests(output: Path) -> tuple[dict, dict, dict]:
    raw = {file: (output / file).read_bytes() for file in (CONFIGURATION, OPERATING_POINTS)}
    configuration, operating = (json.loads(raw[file]) for file in (CONFIGURATION, OPERATING_POINTS))
    if (configuration["development_sample"] != D1 or configuration["validation_sample"] != D2
            or operating["development_sample"] != D1 or operating["evaluation_version"] not in SUPPORTED_EVALUATION_VERSIONS
            or tuple(operating["candidate_grid"]) != GRID or tuple(operating["descriptive_thresholds"]) != DESCRIPTIVE
            or tuple(configuration["configurations"]) != PARENTS or tuple(operating["operating_points"]) != PARENTS):
        raise ValueError("The frozen validation manifests do not match Increment 5C.")
    hashes = {file: digest(contents) for file, contents in raw.items()}
    return configuration["configurations"], operating["operating_points"], hashes


def verify_d1(report: reports.Report, frozen: dict, point: dict) -> None:
    for field in ("experiment_input_sha256", "predictions_sha256", "references_sha256", "prompt_sha256"):
        if report.summary[field] != frozen[field]:
            raise ValueError(f"D1 {field} has changed for {frozen['parent_experiment']}.")
    for field in ("predictions_sha256", "references_sha256"):
        if report.summary[field] != point[f"D1_{field}"]:
            raise ValueError("The operating point refers to different D1 evidence.")


def verify_sample(db: sqlite3.Connection) -> tuple[dict, dict[str, sqlite3.Row], bytes]:
    original = {row["article_id"] for row in store.sample_references(db, D1)}
    sample = store.sample_record(db, D2)
    records = store.sample_references(db, D2, include_text=True)
    d2 = {row["article_id"]: row for row in records}
    metadata = json.loads(sample["metadata_json"])
    members = [(key, REFERENCE_LABELS[row["ScreenedDecision"]]) for key, row in d2.items()]
    csv = csv_bytes(REFERENCES_COLUMNS, members)
    if (len(original) != 30 or len(d2) != 30 or original & d2.keys()
            or store.sample_composition(db, D2) != {"INCLUDE": 15, "EXCLUDE": 15}
            or metadata["seed"] != 43 or metadata["excluded_sample_id"] != D1
            or metadata["excluded_article_ids"] != sorted(original) or metadata["sample_sha256"] != digest(csv)
            or metadata["decision_column"] != "ScreenedDecision" or not metadata["require_complete_text"]
            or metadata["eligible_counts_before_exclusion"] != {"INCLUDE": 88, "EXCLUDE": 342}
            or metadata["available_counts"] != {"INCLUDE": 73, "EXCLUDE": 327}):
        raise ValueError("D2 does not match the frozen validation sampling requirements.")
    return metadata, d2, csv


def dry_run(database: Path, output: Path) -> None:
    configs, points, hashes = manifests(output)
    if (output / "preflight.json").exists():
        raise ValueError("A frozen D2 preflight already exists in the output directory.")
    with store.open_database(database) as db:
        sample, articles, csv = verify_sample(db)
        plans = {}
        for name, frozen in configs.items():
            verify_d1(reports.evaluate(db, name), frozen, points[name])
            base = experiments.load_config(db, name)
            if dict(asdict(base), threshold=str(base.threshold)) != frozen["parent_config"]:
                raise ValueError(f"The saved configuration changed for {name}.")
            config = replace(base, name=frozen["validation_experiment"], sample=D2)
            plan = experiments.prepare(db, config)
            if experiments.selected_attempts(db, config.name) or list(plan.requests) != list(articles):
                raise ValueError(f"Unexpected evidence or membership for {config.name}.")
            for key, request in plan.requests.items():
                verify_request(request, articles[key], frozen["inference_configuration_sha256"])
            plans[config.name] = {"parent_experiment": name, "experiment_input_sha256": plan.fingerprint,
                                  "request_sha256": {key: digest(value) for key, value in plan.requests.items()}}
            experiments.dry_run(db, plan)
    preflight = {"checked_utc": store.utc_now(), "sample_sha256": sample["sample_sha256"], "manifests_sha256": hashes,
                 "reference_sha256": reports._fingerprint({key: row["ScreenedDecision"] for key, row in articles.items()}),
                 "checked_fields": ["title", "abstract"], "plans": plans}
    with new_artifacts({output / "preflight.json": json_bytes(preflight), output / "sample-D2.csv": csv,
                        output / "sample-D2-manifest.json": json_bytes(sample)}):
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("freeze", "plan", "report"))
    parser.add_argument("--database", type=Path, default=store.DEFAULT_DATABASE)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.phase == "freeze":
            freeze(args.database, args.output)
        elif args.phase == "plan":
            dry_run(args.database, args.output)
        else:
            from scripts.trustse_validation_reports import report_validation
            report_validation(args.database, args.output)
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.exit(1, f"Error: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
