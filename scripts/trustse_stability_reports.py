"""Offline article-level, repeated-measures, and historical TRUSTSE reports."""

import csv
import io
import json
from collections import Counter, defaultdict
from decimal import Decimal
from itertools import combinations, product
from pathlib import Path

from jev_screening import evaluation as policy, evaluation_reports as reports, experiment_db as store, experiments, screening
from jev_screening.storage import csv_bytes, new_artifacts
from jev_screening.repeated_inference import verify_group
from jev_screening.repetition_reports import (
    complete_rows as _complete_rows,
    returned_build as _build,
    average_field as _average,
    cache_usage as _cache_usage,
    attempt_evidence as _attempt_evidence,
    build_cohorts as _cohorts,
    probability_fields as _measurement_values,
    numeric_value as _number,
    reference_subset as _subset,
    add_operational_diagnostics as _operational,
    prediction_rows as _prediction_rows,
    repeated_article_rows as _repeated_article_rows,
    add_native_diagnostics,
)
from jev_screening.screening_analysis import distribution
from jev_screening.stability import CONFIDENCES, agreement, distribution_stability, numeric_summary
from scripts.repeat_trustse import EVENTS, REPETITIONS, read_manifest
from scripts.validate_trustse import DESCRIPTIVE

METRICS = (*reports.CONFUSION_FIELDS, *reports.METRIC_FIELDS)
REFS = (screening.INCLUDE, screening.EXCLUDE)
UNREPORTED = "unreported"


def _native_and_numeric(tables, context, native, original, names, options, *, policy_screening=False):
    add_native_diagnostics(tables, context, native, original, names, options, policy_screening=policy_screening,
                           repeat_columns=REPETITIONS)


def _events(output):
    attempts, executions = {}, defaultdict(list)
    path = output / EVENTS
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            name = row["experiment_id"]
            if row["event"] == "attempt":
                attempts[name, row["article_id"], row["attempt"]] = row
            elif row["event"] == "execution":
                executions[name].append(row)
    return attempts, executions


def _execution(db, result, role, context, events):
    name = result.summary["experiment_id"]
    attempts = db.execute("SELECT * FROM jev_attempts WHERE experiment_id=? ORDER BY timestamp_utc", (name,)).fetchall()
    accepted = [row for row in attempts if row["status"] == "ok"]
    event_map, log = events
    seen = [event_map.get((name, row["article_id"], row["attempt"]), {}) for row in accepted]
    ids = Counter(row["response_id"] for row in accepted if row["response_id"])
    runs = log[name]
    details = {**context, "experiment_id": name, "role": role, "experiment_input_sha256": result.summary["experiment_input_sha256"],
               "returned_builds": "|".join(sorted({_build(row) for row in accepted})),
               "providers": "|".join(sorted({row["provider"] or UNREPORTED for row in accepted})),
               "expected_articles": result.summary["N_expected"], "accepted": len(accepted), "attempts": len(attempts),
               "failed_attempts": sum(row["status"] == "error" for row in attempts), "retries": sum(row["attempt"] > 1 for row in attempts),
               "pending_articles": result.summary["N_pending"], "invalid_accepted": result.summary["N_invalid"],
               "first_attempt_started_utc": attempts[0]["timestamp_utc"] if attempts else None,
               "last_attempt_started_utc": attempts[-1]["timestamp_utc"] if attempts else None,
               "last_run_ended_utc": runs[-1]["ended_utc"] if runs else None,
               "wall_seconds": sum(row["wall_seconds"] for row in runs) if runs else None,
               "response_ids_reported": sum(ids.values()), "distinct_response_ids": len(ids),
               "headers_observed_attempts": sum(bool(event) for event in seen),
               "response_cache_status_reported": sum("x-openrouter-cache-status" in event.get("cache_headers", {}) for event in seen),
               "response_cache_hits": sum(event.get("cache_headers", {}).get("x-openrouter-cache-status", "").upper() == "HIT" for event in seen),
               "cache_usage_reported": sum(bool(_cache_usage(row)) for row in accepted)}
    details.update({f"http_latency_ms_{stat}": value for stat, value in distribution(
        row["latency_ms"] for row in accepted if row["latency_ms"] is not None).items()})
    for key in ("input_tokens", "output_tokens", "cost_usd"):
        values = [Decimal(row[key]) for row in attempts if row[key] is not None]
        details.update({key: sum(values) if values else None, f"{key}_reported_attempts": len(values)})
    return details


def _historical(tables, context, historical, native, frozen, names):
    fields = (*_measurement_values(context["choice_options"]), *CONFIDENCES)
    rows = []
    for key, old in historical.items():
        peers = _repeated_article_rows(native, names, key, context["returned_build"])
        ranges = {field: numeric_summary(_number(r, field) for r in peers) for field in fields}
        bounds = {}
        for field, stats in ranges.items():
            value = _number(old, field)
            bounds[f"historical_{field}"] = value
            bounds[f"historical_{field}_within_new_range"] = (stats["minimum"] <= value <= stats["maximum"]
                if value is not None and stats["defined"] == len(names) and len(names) >= 2 else None)
        for peer in peers:
            new, historic_exclude = peer["frozen_screening_decision"], old["frozen_screening_decision"] == screening.EXCLUDE
            relation = ("unverified" if context["returned_build"] == UNREPORTED else
                        "same_build" if _build(old) == _build(peer) else "different_build")
            rows.append({**context, "experiment_id": peer["experiment_id"], "repetition": peer["repetition"],
                         "reference_decision": old["reference_decision"], "article_id": key, "ordinal": old["ordinal"],
                         "request_sha256": old["request_sha256"], "frozen_threshold": frozen, "build_relation": relation,
                         "historical_build": _build(old), "historical_provider": old["provider"], "current_provider": peer["provider"],
                         "historical_response_id": old["response_id"], "current_response_id": peer["response_id"],
                         "historical_attempt_timestamp_utc": old["attempt_timestamp_utc"], "current_attempt_timestamp_utc": peer["attempt_timestamp_utc"],
                         "historical_cache_headers": old["cache_headers"], "current_cache_headers": peer["cache_headers"],
                         "historical_cache_usage": old["cache_token_usage"], "current_cache_usage": peer["cache_token_usage"],
                         "historical_native_choice": old["native_choice"], "current_native_choice": peer["native_choice"],
                         "native_agreement": old["native_choice"] == peer["native_choice"],
                         "historical_screening_decision": old["frozen_screening_decision"], "current_screening_decision": new,
                         "operational_agreement": historic_exclude == (new == screening.EXCLUDE), **bounds,
                         **{f"current_{field}": _number(peer, field) for field in fields},
                         **{f"current_minus_historical_{field}": _number(peer, field) - bounds[f"historical_{field}"]
                            if _number(peer, field) is not None and bounds[f"historical_{field}"] is not None else None for field in fields}})
    tables["historical-comparison"].extend(rows)
    for label in ("all", *REFS):
        selected = _subset(rows, label)
        groups = [selected, *[[r for r in selected if r["experiment_id"] == name] for name in names]]
        for name, group in zip(("all", *names), groups):
            key_rows = {r["article_id"]: r for r in group}
            fields_with_ranges = {f"historical_{field}_within_new_range_fraction": _average(key_rows.values(), f"historical_{field}_within_new_range")
                                  for field in fields}
            tables["historical-summary"].append({**context, "experiment_id": name, "frozen_threshold": frozen,
                "reference_decision": label, "build_relation": group[0]["build_relation"] if group else None,
                "articles": len(key_rows), "paired_predictions": len(group), "native_agreement": _average(group, "native_agreement"),
                "operational_agreement": _average(group, "operational_agreement"), **fields_with_ranges,
                **{f"mean_absolute_difference_{field}": numeric_summary(abs(row[f"current_minus_historical_{field}"])
                    for row in group if row[f"current_minus_historical_{field}"] is not None)["mean"] for field in fields}})


def _effectiveness(rows, tables):
    tables["effectiveness-by-repetition"].extend(rows)
    groups = defaultdict(list)
    for row in rows:
        groups[row["parent_experiment"], row["confidence_threshold"], row["returned_builds"]].append(row)
    for (_, point, build), runs in groups.items():
        first = runs[0]
        applicable = [row for row in runs if row["used_in_variability"]]
        summary = {field: first[field] for field in ("parent_experiment", "sample_id", "sample_sha256", "references_sha256",
                   "prompt_sha256", "backend", "model", "choice_options", "evaluation_policy", "historical_build")}
        for metric in METRICS:
            tables["effectiveness-variability"].append({**summary, "confidence_threshold": point, "returned_build": build,
                   "metric": metric, "repetitions_planned": REPETITIONS, "repetitions_in_cohort": len(runs),
                   "complete_repetitions": len(applicable),
                   "repetitions_with_zero_FN": sum(row["FN"] == 0 for row in applicable) if applicable else None,
                   **numeric_summary(row[metric] for row in applicable)})


def report(database: Path, output: Path):
    manifest = read_manifest(output)
    tables = defaultdict(list)
    events = _events(output)
    with store.open_database(database, writable=False) as db:
        db.execute("BEGIN")
        for parent, group in manifest["groups"].items():
            verify_group(db, parent, group)
            evidence = group["historical"]
            repetitions = tuple(group["repetitions"])
            members = {row["article_id"]: row["ordinal"] for row in evidence["members"]}
            frozen = group["frozen_threshold"]
            points = (*DESCRIPTIVE, frozen)
            options = evidence["config"]["choice_options"]
            context = {"parent_experiment": parent, "sample_id": manifest["sample_id"], "sample_sha256": manifest["sample_sha256"],
                       "historical_build": evidence["returned_build"], "prompt_sha256": evidence["prompt_sha256"],
                       "references_sha256": evidence["references_sha256"], "model": evidence["config"]["model"],
                       "backend": evidence["config"]["backend"], "choice_options": options}
            historical = reports.evaluate(db, parent, include_text=True)
            original = _prediction_rows(historical, evidence, members, context, experiments.selected_attempts(db, parent), {}, None)
            for r in reports.evaluate(db, parent, Decimal(frozen)).articles:
                original[r["article_id"]]["frozen_screening_decision"] = r["screening_decision"]
            tables["execution-summary"].append(_execution(db, historical, "historical", context, events))
            evaluations = {point: {} for point in points}
            native, summary_rows = {}, []
            for number, name in enumerate(repetitions, 1):
                result = reports.evaluate(db, name)
                native[name] = _prediction_rows(result, evidence, members, context, experiments.selected_attempts(db, name), events[0], number)
                builds = {_build(r) for r in _complete_rows(result.articles)}
                if builds - {evidence["returned_build"]}:
                    print(f"Warning: {name} returned {', '.join(sorted(builds))}. Historical build is {evidence['returned_build']}.")
                tables["execution-summary"].append(_execution(db, result, "repetition", context, events))
                for point in points:
                    scored = reports.evaluate(db, name, Decimal(point))
                    scored_rows = {r["article_id"]: {**native[name][r["article_id"]], **r} for r in scored.articles}
                    evaluations[point][name] = scored_rows
                    summary_rows.append({**context, **scored.summary, "repetition": number, "confidence_threshold": point,
                                         "is_frozen_threshold": point == frozen, "returned_builds": "|".join(sorted(builds)),
                                         "used_in_variability": scored.summary["evaluation_status"] == "complete"
                                                                 and len(builds) == 1 and UNREPORTED not in builds})
                for key, row in native[name].items():
                    if row["evaluation_status"] == "evaluated":
                        zero = evaluations["0.0"][name][key]
                        if row["screening_decision"] != zero["screening_decision"] or row["abstention_reason"] != zero["abstention_reason"]:
                            raise ValueError(f"Native and threshold-zero screening differ for {name} {key}.")
                    row["frozen_threshold"] = frozen
                    row["frozen_screening_decision"] = evaluations[frozen][name][key].get("screening_decision")
                tables["repeated-predictions"].extend(native[name].values())
            _effectiveness(summary_rows, tables)
            for build, names in _cohorts(native, repetitions):
                cohort = {**context, "returned_build": build, "repetitions_planned": len(repetitions),
                          "repetitions_in_cohort": len(names), "cohort_experiments": "|".join(names)}
                _native_and_numeric(tables, cohort, native, original, names, options)
                _operational(tables, cohort, evaluations, original, names)
                _historical(tables, cohort, original, native, frozen, names)

    files = {}
    for label in ("unstable-articles", "historical-comparison", "historical-summary"):
        tables.setdefault(label, [])
    for name, rows in tables.items():
        columns = tuple(dict.fromkeys(key for row in rows for key in row))
        if not columns:
            columns = ("parent_experiment", "returned_build", "repetition", "ordinal", "request_sha256", *reports.ARTICLE_FIELDS,
                       "title", "abstract") if name == "unstable-articles" else (
                           "parent_experiment", "experiment_id", "returned_build", "article_id", "reference_decision")
        files[output / f"{name}.csv"] = csv_bytes(columns, ((row.get(c) for c in columns) for row in rows))
    with new_artifacts(files):
        pass
    execution = [r for r in tables["execution-summary"] if r["role"] == "repetition"]
    print(f"Exported {len(files)} stability tables. Accepted {sum(r['accepted'] for r in execution)}/300 repetition predictions.")


def plot(output: Path):
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    from matplotlib.ticker import PercentFormatter

    colors = ("#146a79", "#a94b31")
    figure, axes = plt.subplots(2, 2, figsize=(13, 8.2))

    def read(filename):
        with (output / f"{filename}.csv").open(encoding="utf-8", newline="") as source:
            return list(csv.DictReader(source))

    decisions = [r for r in read("decision-stability") if r["level"] == "summary" and r["reference_decision"] == "all"]
    operational = [r for r in read("prefiltering-stability") if r["level"] == "summary"]
    effectiveness = read("effectiveness-by-repetition")
    measures = [*read("probability-stability"), *read("confidence-stability")]
    keys = list(dict.fromkeys((row["parent_experiment"], row["returned_build"]) for row in decisions))
    for index, (parent, build) in enumerate(keys):
        color, marker = colors[index % len(colors)], ("o", "s", "D", "^")[index % 4]
        label = parent if sum(name == parent for name, _ in keys) == 1 else f"{parent} ({build.rsplit('-', 1)[-1]})"
        matches = lambda row: row["parent_experiment"] == parent and row.get("returned_build", row.get("returned_builds")) == build
        row = next(r for r in decisions if matches(r))
        delta = (index - (len(keys) - 1) / 2) * .28
        labels = ("Unanimous", "Native pairs", "Direction pairs", "Screening pairs")
        for i, field in enumerate(("unanimous", "pairwise_agreement", "directional_agreement", "screening_agreement")):
            if row[field]:
                axes[0, 1].bar(i + delta, float(row[field]), width=.25, color=color, label=label if i == 0 else None)
        axes[0, 1].set_xticks(list(range(len(labels))), labels)
        for i, field in enumerate(("probability_include", "probability_exclude", "probability_maybe_include",
                                   "probability_maybe_exclude", *CONFIDENCES)):
            ranges = [float(r["range"]) for r in measures if r["level"] == "article" and matches(r) and r["value"] == field
                      and r["range"] and r["complete"] == "True"]
            if ranges:
                box = axes[0, 0].boxplot(ranges, positions=[i + delta], widths=.25, patch_artist=True,
                                         medianprops={"color": "white"}, flierprops={"markersize": 2})
                box["boxes"][0].set(facecolor=color, alpha=.85)
                if max(ranges) == 0:
                    axes[0, 0].scatter(i + delta, 0, c=color, marker=marker, s=14, zorder=4)
        axes[0, 0].set_xticks(range(6), ("P(I)", "P(E)", "P(MI)", "P(ME)", "Native\nconfidence", "Derived\nconfidence"))
        points = sorted((float(r["confidence_threshold"]), float(r["unstable_automatic_exclusions_proportion"]))
                        for r in operational if matches(r) and r["unstable_automatic_exclusions_proportion"])
        if points:
            x, y = zip(*points)
            axes[1, 0].plot(x, y, color=color, marker=marker, linewidth=1.75, label=label)
        freq = Counter((float(r["prefiltering_loss"]), float(r["work_saved"]), r["is_frozen_threshold"] == "True")
                       for r in effectiveness if matches(r) and r["used_in_variability"] == "True")
        for (x, y, is_frozen), count in freq.items():
            axes[1, 1].scatter(x, y, s=25 + 9 * count, marker=marker, facecolors="none" if is_frozen else color,
                              edgecolors=color, alpha=.73, linewidth=1.4)

    axes[0, 0].set(title="Probability and confidence ranges", ylabel="Per-article range")
    axes[0, 1].set(title="Native decision agreement", ylabel="Proportion across articles or pairs", ylim=(0, 1.07))
    axes[1, 0].set(title="Automatic exclusion instability", xlabel="Confidence threshold", ylabel="Articles with changing exclusion")
    axes[1, 1].set(title="Prefiltering results across repetitions", xlabel="Evidence loss", ylabel="Work Saved")
    axes[0, 0].set_ylim(bottom=0)
    axes[1, 0].set_ylim(bottom=0)
    for axis in axes.flat:
        axis.spines[["top", "right"]].set_visible(False)
        axis.grid(axis="y", color="#d9e0e8", linewidth=.7)
        axis.set_axisbelow(True)
        axis.yaxis.set_major_formatter(PercentFormatter(1, decimals=0))
    axes[0, 0].yaxis.set_major_formatter(PercentFormatter(1, decimals=1))
    axes[1, 0].yaxis.set_major_formatter(PercentFormatter(1, decimals=1))
    axes[1, 1].xaxis.set_major_formatter(PercentFormatter(1, decimals=0))
    figure.suptitle("TRUSTSE stability across identical requests", fontweight="bold", fontsize=19, x=.075, ha="left")
    handles, labels = axes[1, 0].get_legend_handles_labels()
    if handles:
        figure.legend(handles, labels, loc="upper center", bbox_to_anchor=(.5, .935), ncol=2, frameon=False)
    figure.text(.075, .022, "Each configuration uses the same 30 D2 articles. Open markers in the bottom-right plot denote frozen cutoffs. Larger marks indicate coincident results.")
    figure.subplots_adjust(left=.088, right=.98, top=.855, bottom=.105, wspace=.29, hspace=.37)
    with io.BytesIO() as buffer:
        figure.savefig(buffer, format="png", dpi=180, facecolor="white")
        plt.close(figure)
        with new_artifacts({output / "stability-plots.png": buffer.getvalue()}):
            pass
