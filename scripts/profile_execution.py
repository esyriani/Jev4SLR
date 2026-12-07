"""Benchmark the experiment runner offline with a reproducible MockJev workload."""

import argparse
import csv
import hashlib
import json
import os
import platform
import random
import sqlite3
from collections import defaultdict
from contextlib import closing, redirect_stdout
from itertools import product
from pathlib import Path
from shutil import copyfile
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter, sleep

import httpx

from jev_screening import evaluation_reports as reports, execution, experiment_db as store, experiments
from jev_screening.execution_log import log_path
from jev_screening.mock_jev import MockJev

SEED = 20261207
LEVELS = (1, 2, 4, 8, 16)
SHAPES = ("uniform", "heterogeneous")


def fixture(path, count):
    instructions = path.with_suffix(".txt")
    instructions.write_text("Assess whether this is a primary study of software reuse.", encoding="utf-8")
    population = [(f"S{i:04d}", "Included" if i % 2 else "Excluded") for i in range(count)]
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""CREATE TABLE Dataset (DatasetID TEXT PRIMARY KEY, Name TEXT);
            CREATE TABLE Articles (Key TEXT PRIMARY KEY, DatasetID TEXT, Title TEXT, Abstract TEXT,
                                   ScreenedDecision TEXT, FinalDecision TEXT);
            INSERT INTO Dataset VALUES ('synthetic', 'MOCK');""")
        db.executemany("INSERT INTO Articles VALUES (?, 'synthetic', ?, ?, ?, ?)",
                       [(key, key, f"Example research article {key}. " * 20, label, label) for key, label in population])
    with store.open_database(path) as db:
        with store.transaction(db):
            store.register_sample(db, "benchmark", [(key, store.REFERENCE_LABELS[label]) for key, label in population],
                                  {"dataset": "MOCK", "stratify_by": "screening", "actual_size": count})
        store.register_prompt(db, "MOCK", "COT", instructions, instructions)


class LatencyMock(MockJev):
    def __init__(self, delays):
        self.delays = delays
        super().__init__()

    def _respond(self, request):
        sleep(self.delays[int(json.loads(request.content)["state"]["title"][1:])])
        return super()._respond(request)


def intervals(spans, left, right):
    """Mean and peak occupancy on a half-open interval, with ends ordered first."""
    clipped = [(max(start, left), min(end, right)) for start, end in spans if start is not None and end is not None]
    clipped = [(start, end) for start, end in clipped if start < end]
    active = peak = 0
    for _, change in sorted((point, change) for start, end in clipped for point, change in ((start, 1), (end, -1))):
        active += change
        peak = max(peak, active)
    return sum(end - start for start, end in clipped) / (right - left), peak


PHASES = {
    "dispatch_wait": ("eligible", "registration_start"),
    "registration": ("registration_start", "registration_commit"),
    "worker_queue": ("submission", "worker_start"),
    "worker_pre_http": ("worker_start", "http_start"),
    "before_http_headers": ("http_start", "http_send_headers"),
    "wire_http": ("http_send_headers", "http_end"),
    "http": ("http_start", "http_end"),
    "processing": ("http_end", "worker_finish"),
    "result_wait": ("worker_finish", "retrieval"),
    "coordinator_wait": ("worker_finish", "persistence_start"),
    "persistence": ("persistence_start", "persistence_commit"),
    "post_http": ("http_end", "persistence_commit"),
}


def timing_summary(events):
    end = next(row for row in events if row["event"] == "session_finished")
    attempts = [row for row in events if row["event"] == "attempt_completed"]
    offsets = [row["offsets_seconds"] for row in attempts]
    wall = end["wall_seconds"]
    first, last = end["initialization_seconds"], wall - end["finalization_seconds"]
    level = end["configured_concurrency"]
    result = {
        "wall_seconds": wall, "steady_seconds": last - first,
        "throughput": end["accepted_predictions"] / wall,
        "steady_throughput": end["accepted_predictions"] / (last - first) if last > first else None,
        "accepted": end["accepted_predictions"], "max_http": end["actual_maximum_in_flight"],
        "mean_http": end["mean_in_flight"],
        "utilization": end["mean_in_flight"] / level if end["mean_in_flight"] is not None else None,
        **{f"{key}_seconds": end[key + "_seconds"] for key in ("initialization", "finalization")},
    }
    for key, (start, stop) in PHASES.items():
        spans = [(row[start], row[stop]) for row in offsets if row[start] is not None and row[stop] is not None]
        if spans:
            result[f"{key}_median_ms"] = median((b - a) * 1000 for a, b in spans)
            result[f"{key}_total_seconds"] = sum(b - a for a, b in spans)
        average, peak = intervals(spans, first, last) if last > first else (None, None)
        result[f"{key}_steady_mean"] = average
        result[f"{key}_steady_peak"] = peak
    if result["max_http"] is not None and last > first:
        result["steady_utilization"] = result["http_steady_mean"] / level
    retry_spans = [(row["offsets_seconds"]["persistence_commit"], row["offsets_seconds"]["persistence_commit"] + wait)
                   for row in attempts if (wait := row.get("scheduled_retry_delay_seconds")) is not None]
    if last > first:
        result["retry_backoff_steady_mean"], result["retry_backoff_steady_peak"] = intervals(retry_spans, first, last)
    result.update({f"operation_{key}_seconds": val for key, val in end["operation_seconds"].items()})
    result.update({f"operation_{key}_transactions": val for key, val in end.get("transaction_counts", {}).items()})
    result.update({f"init_{key}_seconds": val for key, val in end["initialization_breakdown_seconds"].items()})
    return result


def write_csv(path, rows):
    fields = list(dict.fromkeys(key for row in rows for key in row))
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def benchmark(output, version, shape, articles, level, repeat, template, database):
    name = f"{shape}-{articles}-c{level:02d}-r{repeat}"
    location = output / name
    location.mkdir()
    copyfile(template, database)
    delays = [0.15] * articles
    if shape == "heterogeneous":
        delays = [0.05 + (i % 5) * 0.05 for i in range(articles)]
        random.Random(SEED).shuffle(delays)
    config = experiments.Config("benchmark", "MOCK", "benchmark", "COT", primitive="choice", backend="mock")
    old = execution.MockJev
    execution.MockJev = lambda: LatencyMock(delays)
    try:
        with (location / "console.txt").open("w", encoding="utf-8") as console, redirect_stdout(console):
            opening = perf_counter()
            with store.open_database(database) as db:
                connection_open = perf_counter() - opening
                journal, = db.execute("PRAGMA journal_mode").fetchone()
                synchronous, = db.execute("PRAGMA synchronous").fetchone()
                if experiments.execute(db, database, config, concurrency=level):
                    raise ValueError(f"Incomplete offline run {name}.")
                selected = experiments.selected_attempts(db, config.name)
                inference = hashlib.sha256()
                for key in sorted(selected):
                    attempt = selected[key]
                    if attempt["status"] != "ok" or attempt["attempt_count"] != 1:
                        raise ValueError(f"Unexpected attempt state in {name}.")
                    for data in (key.encode(), attempt["request_json"], attempt["response_json"]):
                        inference.update(hashlib.sha256(data).digest())
                summary = reports.evaluate(db, config.name).summary
    finally:
        execution.MockJev = old
    evidence_path = location / "execution.jsonl"
    log_path(database).replace(evidence_path)
    events = [json.loads(line) for line in evidence_path.read_text(encoding="utf-8").splitlines()]
    return {"version": version, "shape": shape, "articles": articles, "concurrency": level, "repetition": repeat,
            "database_open_seconds": connection_open, "journal_mode": journal, "synchronous": synchronous,
            **timing_summary(events),
            "input_sha256": summary["experiment_input_sha256"], "inference_sha256": inference.hexdigest(),
            "evaluation_sha256": hashlib.sha256(json.dumps(
                {key: summary[key] for key in (*reports.CONFUSION_FIELDS, *reports.METRIC_FIELDS)},
                sort_keys=True).encode()).hexdigest()}


def run(output, version, short_repeats, sustained_repeats, sizes, levels, shapes):
    # Always build MockJev in this process, and keep real credentials out of its environment.
    os.environ.pop("OPENROUTER_API_KEY", None)
    output.mkdir(exist_ok=False, parents=True)
    (output / "design.json").write_text(json.dumps(
        {"version": version, "seed": SEED, "sizes": sizes, "levels": levels, "shapes": shapes,
         "short_repetitions": short_repeats, "sustained_repetitions": sustained_repeats,
         "python": platform.python_version(), "sqlite": sqlite3.sqlite_version, "httpx": httpx.__version__,
         "host_platform": platform.platform()}, indent=2) + "\n", encoding="utf-8")
    rows = []
    with TemporaryDirectory(prefix="synthetic-", dir=output) as workspace:
        root = Path(workspace)
        for size in sizes:
            template = root / f"template-{size}.sqlite"
            fixture(template, size)
            repeats = short_repeats if size == 30 else sustained_repeats
            for repeat, level, shape in product(range(1, repeats + 1), levels, shapes):
                row = benchmark(output, version, shape, size, level, repeat, template, root / "run.sqlite")
                rows.append(row)
                write_csv(output / "runs.csv", rows)
                print(f"{version} | {shape} {size} C{level} R{repeat}: {row['throughput']:.2f}/s, "
                      f"steady utilization {row['steady_utilization']:.1%}", flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--sizes", type=int, nargs="+", default=(30, 1000))
    parser.add_argument("--levels", type=int, nargs="+", choices=LEVELS, default=LEVELS)
    parser.add_argument("--shapes", nargs="+", choices=SHAPES, default=SHAPES)
    parser.add_argument("--short-repeats", type=int, default=3)
    parser.add_argument("--sustained-repeats", type=int, default=1)
    args = parser.parse_args(argv)
    if min(*args.sizes, args.short_repeats, args.sustained_repeats) < 1:
        parser.error("Sizes and repetition counts must be positive.")
    run(args.output, args.version, args.short_repeats, args.sustained_repeats, args.sizes, args.levels, args.shapes)


if __name__ == "__main__":
    main()
