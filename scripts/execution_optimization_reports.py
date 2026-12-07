"""Compare the offline benchmarks and the two live TRUSTSE concurrency studies."""

import argparse
import csv
import io
import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from statistics import median

from jev_screening.storage import csv_bytes, new_artifacts
from scripts.profile_execution import LEVELS, PHASES, intervals, timing_summary

OFFLINE_KEY = ("shape", "articles", "concurrency", "repetition")
EVIDENCE = ("input_sha256", "inference_sha256", "evaluation_sha256")
QUEUE_PHASES = ("dispatch_wait", "worker_queue", "result_wait", "coordinator_wait", "retry_backoff")
TIMING_FIELDS = ("wall_seconds", "steady_throughput", "throughput", "max_http", "mean_http", "http_steady_mean",
                 "utilization", "steady_utilization", "registration_median_ms", "persistence_median_ms",
                 "post_http_median_ms", "coordinator_wait_median_ms", "http_median_ms")


def read_csv(path):
    with path.open(newline="", encoding="utf-8-sig") as file:
        return list(csv.DictReader(file))


def log_rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def table(rows):
    fields = tuple(dict.fromkeys(key for row in rows for key in row)) or ("experiment_id",)
    return csv_bytes(fields, ([row.get(key) for key in fields] for row in rows))


def index(rows, keys):
    indexed = {tuple(row[key] for key in keys): row for row in rows}
    if len(indexed) != len(rows):
        raise ValueError(f"Duplicate report rows for {keys}.")
    return indexed


def number(row, field):
    value = row.get(field)
    return float(value) if value not in ("", None) else None


def med(rows, field):
    values = [value for row in rows if (value := number(row, field)) is not None]
    return median(values) if values else None


def ratio(a, b):
    return a / b if a is not None and b else None


def offline_comparison(before, after):
    old, new = (index(rows, OFFLINE_KEY) for rows in (before, after))
    if not old or old.keys() != new.keys():
        raise ValueError("The two offline benchmarks must contain the same workload cells and repetitions.")
    if any(old[key][name] != new[key][name] for key in old for name in EVIDENCE):
        raise ValueError("Offline request fingerprints, deterministic predictions, or evaluation results differ.")
    groups = defaultdict(list)
    for key in old:
        groups[key[:3]].append(key)
    cells = []
    for shape, size in sorted({key[:2] for key in groups}):
        controls = groups[shape, size, "1"]
        for level in LEVELS:
            keys = groups[shape, size, str(level)]
            row = {"shape": shape, "articles": int(size), "concurrency": level, "repetitions": len(keys)}
            for label, version in (("baseline", old), ("optimized", new)):
                subset = [version[key] for key in keys]
                row.update({f"{label}_{field}": med(subset, field) for field in TIMING_FIELDS})
                speedup = ratio(med([version[key] for key in controls], "wall_seconds"), med(subset, "wall_seconds"))
                row.update({f"{label}_speedup": speedup, f"{label}_parallel_efficiency": ratio(speedup, level)})
            row["before_after_speedup"] = ratio(row["baseline_wall_seconds"], row["optimized_wall_seconds"])
            cells.append(row)
    return cells


def utc_span(attempt, start, end):
    return (datetime.fromisoformat(attempt[end]) - datetime.fromisoformat(attempt[start])).total_seconds()


def live_timings(folder, version):
    sessions = defaultdict(list)
    for row in log_rows(folder / "execution-evidence.jsonl"):
        sessions[row["session_id"]].append(row)
    observations = []
    for events in sessions.values():
        end = next((row for row in events if row["event"] == "session_finished"), None)
        if end is None:
            continue  # Incomplete sessions remain visible in the live execution summary.
        row = {"version": version, "backend": end["backend"],
               "experiment_id": end["experiment_id"], "session_id": end["session_id"],
               "concurrency": end["configured_concurrency"]}
        if version == "7D":
            row.update(timing_summary(events))
        else:
            attempts = [event for event in events if event["event"] == "attempt_completed" and event["request_started_utc"]]
            if not attempts:
                continue
            origin = min(datetime.fromisoformat(a["request_started_utc"]) for a in attempts)
            spans = [(float((datetime.fromisoformat(a["request_started_utc"]) - origin).total_seconds()),
                      float((datetime.fromisoformat(a["request_completed_utc"]) - origin).total_seconds())) for a in attempts]
            _, utc_peak = intervals(spans, 0, max(b for _, b in spans))
            wall = end["wall_seconds"]
            steady = wall - end["initialization_seconds"] - end["finalization_seconds"]
            mean_http = end["mean_in_flight"]
            row.update(wall_seconds=wall, steady_seconds=steady, max_http=end["actual_maximum_in_flight"],
                       mean_http=mean_http, http_steady_mean=ratio(mean_http * wall, steady) if mean_http is not None else None,
                       throughput=ratio(end["accepted_predictions"], wall),
                       steady_throughput=ratio(end["accepted_predictions"], steady),
                       utilization=ratio(mean_http, row["concurrency"]),
                       http_median_ms=median(a["http_latency_ms"] for a in attempts),
                       post_http_utc_median_ms=median(utc_span(a, "request_completed_utc", "persisted_utc") * 1000 for a in attempts),
                       reconstructed_utc_peak=utc_peak,
                       utc_duration_max_difference_ms=max(abs(utc_span(a, "request_started_utc", "request_completed_utc") * 1000
                                                              - a["http_latency_ms"]) for a in attempts))
            row["steady_utilization"] = ratio(row["http_steady_mean"], row["concurrency"])
        observations.append(row)
    return observations


def live_effectiveness(historic, live):
    keys = ("parent_experiment", "concurrency", "sample_sha256", "references_sha256", "prompt_sha256",
            "backend", "returned_build", "confidence_threshold", "evaluation_policy", "metric")
    old, new = (index(read_csv(folder / "effectiveness-by-concurrency.csv"), keys) for folder in (historic, live))
    rows = []
    for key in sorted(old.keys() | new.keys()):
        row = dict(zip(keys, key))
        for label, version in (("7C", old), ("7D", new)):
            saved = version.get(key, {})
            row.update({f"{label}_{name}": saved.get(name) for name in
                        ("mean", "minimum", "maximum", "complete_repetitions", "run_ids")})
        before, after = (number(row, f"{version}_mean") for version in ("7C", "7D"))
        same_known_build = row["returned_build"] not in ("", "unreported") and "|" not in row["returned_build"]
        row["delta_mean"] = after - before if same_known_build and before is not None and after is not None else None
        rows.append(row)
    return rows


def figure_bytes(make_figure):
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    figure = make_figure(plt)
    with io.BytesIO() as buffer:
        figure.savefig(buffer, format="png", dpi=170, facecolor="white", bbox_inches="tight")
        plt.close(figure)
        return buffer.getvalue()


def plot_offline(cells, size):
    def make(plt):
        figure, axes = plt.subplots(2, 3, figsize=(13, 7), layout="constrained")
        definitions = (("steady_throughput", "Steady throughput (articles/s)"), ("parallel_efficiency", "Parallel efficiency"),
                       ("http_steady_mean", "Mean active HTTP"), ("steady_utilization", "Steady utilization"),
                       ("http_median_ms", "Median HTTP latency (ms)"), ("post_http_median_ms", "Median HTTP-to-commit (ms)"))
        for axis, (field, title) in zip(axes.flat, definitions):
            for shape, linestyle in (("uniform", "-"), ("heterogeneous", "--")):
                rows = [row for row in cells if row["articles"] == size and row["shape"] == shape]
                for version, color in (("baseline", "#975139"), ("optimized", "#166779")):
                    axis.plot(LEVELS, [row[f"{version}_{field}"] for row in rows],
                              marker="o", linestyle=linestyle, color=color, label=f"{version} · {shape}")
            if field == "steady_utilization":
                axis.axhline(.8, color="#52565d", linewidth=1, linestyle=":")
            axis.set(title=title, xlabel="Configured concurrency")
            axis.set_xscale("log", base=2)
            axis.set_xticks(LEVELS, LEVELS)
            axis.grid(axis="y", alpha=.2)
        axes[0, 0].legend(frameon=False, fontsize=8)
        figure.suptitle(f"MockJev execution performance · {size:,} synthetic articles")
        return figure
    return figure_bytes(make)


def plot_latency(before, after):
    fields = ("registration", "worker_queue", "http", "processing", "coordinator_wait", "persistence")

    def make(plt):
        selected = sorted({int(row["articles"]) for row in before})
        figure, axes = plt.subplots(1, len(selected), figsize=(13, 4.6), layout="constrained", squeeze=False)
        for ax, articles in zip(axes.flat, selected):
            for step, (version, rows, color) in enumerate((("Baseline", before, "#975139"), ("Optimized", after, "#166779"))):
                group = [row for row in rows if row["articles"] == str(articles) and row["shape"] == "uniform"
                         and row["concurrency"] == "16"]
                ax.bar([i + (step - .5) * .36 for i in range(len(fields))],
                       [med(group, f"{field}_median_ms") for field in fields], width=.36, color=color, label=version)
            ax.set(title=f"{articles:,} articles · uniform · concurrency 16", ylabel="Median stage latency (ms)")
            ax.set_xticks(range(len(fields)), [s.replace("_", " ") for s in fields], rotation=30, ha="right")
            ax.legend(frameon=False)
        return figure
    return figure_bytes(make)


def live_scalability(historic, live, observations):
    by_experiment = defaultdict(list)
    for row in observations:
        by_experiment[row["experiment_id"]].append(row)
    results = []
    columns = ("utilization", "steady_utilization", "steady_throughput", "http_steady_mean",
               "post_http_median_ms", "post_http_utc_median_ms",
               "registration_median_ms", "persistence_median_ms", "before_http_headers_median_ms")
    for folder, version in ((historic, "7C"), (live, "7D")):
        eligible = {row["experiment_id"] for row in read_csv(folder / "execution-summary.csv")
                    if row["used_in_scalability"] == "True"}
        for row in read_csv(folder / "scalability-summary.csv"):
            measured = [session for name in row["run_ids"].split("|") if name in eligible for session in by_experiment[name]]
            results.append({**row, "increment": version, **{f"median_{key}": med(measured, key) for key in columns}})
    return results


def plot_live(rows):
    def make(plt):
        figure, axes = plt.subplots(2, 2, figsize=(11, 7), layout="constrained")
        specs = (("median_accepted_predictions_per_second", "Throughput (accepted/s)"),
                 ("median_actual_maximum_in_flight", "Peak active HTTP"),
                 ("median_steady_utilization", "Steady-state utilization"),
                 ("median_http_latency_ms_median", "Median HTTP latency (ms)"))
        for axis, (field, title) in zip(axes.flat, specs):
            for increment, linestyle in (("7C", "--"), ("7D", "-")):
                for parent, color in (("E02-D2", "#17667b"), ("E03-MAYBE-D2", "#a6492b")):
                    cells = [row for row in rows if row["increment"] == increment and row["parent_experiment"] == parent]
                    axis.plot([int(row["concurrency"]) for row in cells], [number(row, field) for row in cells],
                              color=color, linestyle=linestyle, marker="o",
                              label=f"{parent} · {increment}")
            axis.set(title=title, xlabel="Configured concurrency")
            axis.set_xscale("log", base=2)
            axis.set_xticks(LEVELS, LEVELS)
            axis.grid(axis="y", alpha=.2)
        axes[0, 0].legend(frameon=False, fontsize=8)
        figure.suptitle("TRUSTSE live concurrency · historical and optimized runners")
        return figure
    return figure_bytes(make)


def report(root, historic, live):
    before, after = (read_csv(root / f"offline-{version}" / "runs.csv") for version in ("baseline", "optimized"))
    offline = offline_comparison(before, after)
    offline_timings = [row | {"backend": "mock"} for rows in (before, after) for row in rows]
    live_observations = live_timings(historic, "7C") + (live_timings(live, "7D") if live else [])
    timings = offline_timings + live_observations
    identity = ("version", "backend", "shape", "articles", "concurrency", "repetition", "experiment_id", "session_id")
    tables = {
        "offline-baseline": before, "offline-optimized": after, "offline-performance-comparison": offline,
        "concurrency-utilization": [{k: row.get(k) for k in (*identity, "wall_seconds", "steady_seconds", "max_http",
                                     "mean_http", "http_steady_mean", "utilization", "steady_utilization", "reconstructed_utc_peak")}
                                    for row in timings],
        "latency-breakdown": [{k: value for k, value in row.items() if k in identity or k.startswith(("operation_", "init_"))
                               or k in ("database_open_seconds", "initialization_seconds", "finalization_seconds")
                               or k.endswith(("median_ms", "difference_ms"))} for row in timings],
        "queue-diagnostics": [{k: value for k, value in row.items() if k in identity
                               or any(k.startswith(phase + "_steady_") for phase in QUEUE_PHASES)}
                              for row in timings if "worker_queue_steady_peak" in row],
    }
    if live:
        tables["live-execution-summary"] = read_csv(live / "execution-summary.csv")
        tables["live-scalability-summary"] = live_scalability(historic, live, live_observations)
        tables["effectiveness-comparison"] = live_effectiveness(historic, live)
        tables["benchmark-projections"] = [
            row | {"increment": version} for folder, version in ((historic, "7C"), (live, "7D"))
            for row in read_csv(folder / "benchmark-projections.csv")]
    files = {root / f"{name}.csv": table(rows) for name, rows in tables.items()}
    for size in sorted({row["articles"] for row in offline}):
        files[root / f"offline-performance-{size}.png"] = plot_offline(offline, size)
    files[root / "offline-latency-breakdown.png"] = plot_latency(before, after)
    if live:
        files[root / "live-before-after.png"] = plot_live(tables["live-scalability-summary"])
    with new_artifacts(files):
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--historic", type=Path, default=Path("results/evaluation/trustse-cot-openrouter-7c"))
    parser.add_argument("--live", type=Path)
    args = parser.parse_args()
    report(args.root, args.historic, args.live)


if __name__ == "__main__":
    main()
