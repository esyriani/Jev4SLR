"""Analyze execution, stability, and screening outcomes from the TRUSTSE concurrency studies."""

import csv
import io
import json
from collections import Counter, defaultdict
from decimal import Decimal
from itertools import product
from math import floor
from pathlib import Path
from statistics import median

from jev_screening import evaluation_reports as reports, experiment_db as store, experiments, screening
from jev_screening.storage import csv_bytes, new_artifacts
from scripts.concurrency_trustse import BLOCKS, LEVELS, PARENTS, SESSION_EVIDENCE, STUDY_BLOCKS, execution_evidence, read_manifest, verify_study
from jev_screening.stability import CONFIDENCES, direction, distribution_stability, numeric_summary
from jev_screening.repetition_reports import (add_native_diagnostics, add_operational_diagnostics, average_field,
                                             build_cohorts, cache_usage, complete_rows, numeric_value,
                                             prediction_rows, probability_fields, returned_build)
from scripts.repeat_trustse import REPETITIONS
from jev_screening.screening_analysis import ranking_diagnostics

LATENCIES = ("http_latency_ms", "article_processing_seconds", "article_end_to_end_seconds", "queueing_seconds")
MEASUREMENTS = ("actual_maximum_in_flight", "mean_in_flight", "wall_seconds", "initialization_seconds", "finalization_seconds",
                "accepted", "dispatched", "accepted_predictions_per_second", "requests_per_second", "retry_count", "rate_limit_responses",
                "timeout_count", "other_failed_attempts", "failed_attempts", "failure_rate", "retry_rate", "input_tokens", "output_tokens",
                "cost_usd", "cost_per_accepted_prediction", *(f"{field}_{stat}" for field in LATENCIES
                for stat in ("mean", "median", "p90", "p95", "maximum")))
METRICS = (*reports.CONFUSION_FIELDS, *reports.METRIC_FIELDS)


def percentile(values, p):
    ordered = sorted(values)
    if not ordered:
        return None
    rank = (len(ordered) - 1) * p
    lower = floor(rank)
    return ordered[lower] + (rank - lower) * (ordered[min(lower + 1, len(ordered) - 1)] - ordered[lower])


def summarize(values):
    values = [value for value in values if value is not None]
    return {**numeric_summary(values), "median": median(values) if values else None}


def _ratio(numerator, denominator):
    return numerator / denominator if numerator is not None and denominator else None


def _attempt_key(row):
    return row["article_id"], row["attempt"]


def _execution(db, design, evidence, events, tables, expected_build):
    name = design["experiment_id"]
    rows = db.execute("SELECT * FROM jev_attempts WHERE experiment_id=? ORDER BY timestamp_utc, article_id, attempt", (name,)).fetchall()
    logged = defaultdict(dict)
    starts, ends = [], []
    for event in events:
        if event["event"] == "session_started":
            starts.append(event)
        elif event["event"] == "session_finished":
            ends.append(event)
        else:
            bucket = logged[event["event"]]
            key = _attempt_key(event)
            if key in bucket:
                raise ValueError(f"Duplicate attempt telemetry in {name} for {key}.")
            bucket[key] = event
    by_key = {_attempt_key(row): row for row in rows}
    completed, dispatched = logged["attempt_completed"], logged["attempt_dispatched"]
    ordinal = {row["article_id"]: row["ordinal"] for row in evidence["members"]}
    if not completed.keys() <= dispatched.keys() <= by_key.keys() or any(
            row["request_sha256"] != evidence["request_sha256"].get(key[0]) or row["sample_ordinal"] != ordinal[key[0]]
            for records in (completed, dispatched) for key, row in records.items()):
        raise ValueError(f"Attempt telemetry or membership differs from SQLite in {name}.")
    for key, row in completed.items():
        persisted = by_key[key]
        if (any(row.get(field) != persisted[field] for field in ("status", "http_status", "response_id"))
                or row["http_latency_ms"] != persisted["latency_ms"]):
            raise ValueError(f"Completed telemetry differs from accepted evidence in {name} at {key}.")
    obs = {key: event for key, event in completed.items()}
    for key, row in by_key.items():
        telemetry = obs.get(key, dispatched.get(key, {}))
        tables["latency-diagnostics"].append({**design, "article_id": key[0], "ordinal": ordinal[key[0]], "attempt": key[1],
             "attempt_status": row["status"], "attempt_timestamp_utc": row["timestamp_utc"], "model_returned": row["model_returned"],
             "provider": row["provider"], "http_status": row["http_status"], "response_id": row["response_id"],
             "request_sha256": evidence["request_sha256"][key[0]], "session_id": telemetry.get("session_id"),
             "cache_headers": json.dumps(telemetry["cache_headers"]) if telemetry.get("cache_headers") else None,
             "cache_token_usage": json.dumps(usage) if (usage := cache_usage(row)) else None,
             "http_latency_ms": row["latency_ms"], **{field: telemetry.get(field) for field in (
                 "dispatch_utc", "request_started_utc", "request_completed_utc", "persisted_utc", "queueing_seconds",
                 "article_processing_seconds", "article_end_to_end_seconds", "timed_out", "retry_after_seconds")}})
    accepted = [row for row in rows if row["status"] == "ok"]
    if len({row["article_id"] for row in accepted}) != len(accepted):
        raise ValueError(f"Duplicate accepted evidence in {name}.")
    builds = {returned_build(row) for row in accepted}
    sessions = len(starts)
    complete = len(accepted) == len(ordinal) and all(row["http_status"] == 200 and row["response_id"] and row["response_json"]
                                                     for row in accepted)
    intact_telemetry = (sessions == len(ends) and bool(ends) and set(completed) == set(dispatched) == set(by_key)
                        and all(end["actual_maximum_in_flight"] is not None for end in ends)
                        and sum(end["accepted_predictions"] for end in ends) == len(accepted))
    allowed = complete and intact_telemetry and sessions == 1 and builds == {expected_build}
    wall = sum(end["wall_seconds"] for end in ends) if ends else None
    attempts = len(dispatched)
    failed = sum(row["status"] == "error" for row in rows)
    timeouts = sum(bool(row["timed_out"]) or row["http_status"] in (408, 504, 524) for row in completed.values())
    limited = sum(row["http_status"] == 429 for row in rows)
    retries = sum(key[1] > 1 for key in dispatched)
    cache_statuses = [row["cache_headers"]["x-openrouter-cache-status"].upper() for row in completed.values()
                      if "x-openrouter-cache-status" in row["cache_headers"]]
    data = {**design, "started_utc": starts[0]["started_utc"] if starts else None, "ended_utc": ends[-1]["ended_utc"] if ends else None,
            "sessions": sessions, "completed_sessions": len(ends), "session_ids": "|".join(x["session_id"] for x in starts),
            "accepted": len(accepted), "expected_articles": len(ordinal), "complete": complete, "intact_telemetry": intact_telemetry,
            "used_in_scalability": allowed, "dispatched": attempts, "completed": len(completed), "failed_attempts": failed,
            "accepted_predictions_per_second": _ratio(len(accepted), wall) if intact_telemetry else None,
            "requests_per_second": _ratio(attempts, wall) if intact_telemetry else None, "wall_seconds": wall,
            "actual_maximum_in_flight": max(row["actual_maximum_in_flight"] for row in ends) if intact_telemetry else None,
            "mean_in_flight": _ratio(sum(row["mean_in_flight"] * row["wall_seconds"] for row in ends), wall) if intact_telemetry else None,
            "rate_limit_responses": limited, "timeout_count": timeouts, "other_failed_attempts": failed - timeouts - limited,
            "retry_count": retries, "failure_rate": _ratio(failed, attempts), "retry_rate": _ratio(retries, attempts),
            "returned_builds": "|".join(sorted(builds)), "providers": "|".join(sorted({row["provider"] or "unreported" for row in accepted})),
            "response_cache_status_reported": len(cache_statuses), "response_cache_hits": cache_statuses.count("HIT"),
            "cache_token_usage_reported": sum(bool(cache_usage(row)) for row in rows)}
    for key in ("initialization_seconds", "finalization_seconds"):
        data[key] = sum(row[key] for row in ends) if ends else None
    for key in ("input_tokens", "output_tokens", "cost_usd"):
        values = [Decimal(row[key]) for row in rows if row[key] is not None]
        data.update({key: sum(values) if values else None, f"{key}_reported_attempts": len(values)})
    data["cost_per_accepted_prediction"] = _ratio(data["cost_usd"], len(accepted))
    for field in LATENCIES:
        samples = [row[field] for row in completed.values() if row[field] is not None]
        summary = summarize(samples)
        data.update({f"{field}_{stat}": value for stat, value in summary.items()})
        data[f"{field}_p90"] = percentile(samples, .90)
        data[f"{field}_p95"] = percentile(samples, .95)
    tables["execution-summary"].append(data)
    return data, {(name, key[0], key[1]): row for key, row in completed.items()}


def _scalability(tables, expected_build, blocks=BLOCKS):
    for parent in PARENTS:
        cells = {}
        for level in LEVELS:
            runs = [r for r in tables["execution-summary"] if r["parent_experiment"] == parent and r["concurrency"] == level]
            primary = [r for r in runs if r["used_in_scalability"]]
            context = {"parent_experiment": parent, "concurrency": level, "returned_build": expected_build,
                       "runs_planned": len(runs), "runs_eligible": len(primary), "run_ids": "|".join(r["experiment_id"] for r in runs)}
            medians = {}
            for metric in MEASUREMENTS:
                stats = summarize(r[metric] for r in primary)
                medians[f"median_{metric}"] = stats["median"]
                tables["execution-variability"].append({**context, "metric": metric, **stats})
            reliable = len(primary) == blocks and all(not (row["rate_limit_responses"] or row["response_cache_hits"]) for row in primary)
            cells[level] = {**context, **medians, "reliable_for_recommendation": reliable}
            totals = {field: sum(row[field] for row in runs) for field in (
                "accepted", "expected_articles", "dispatched", "failed_attempts", "retry_count", "rate_limit_responses", "timeout_count",
                "other_failed_attempts", "response_cache_status_reported", "response_cache_hits", "cache_token_usage_reported")}
            tables["reliability-summary"].append({**context, **totals,
                "runs_complete": sum(row["complete"] for row in runs), "failure_rate": _ratio(totals["failed_attempts"], totals["dispatched"]),
                "retry_rate": _ratio(totals["retry_count"], totals["dispatched"])})
            cost = {field: sum(values) if (values := [row[field] for row in runs if row[field] is not None]) else None
                    for field in ("input_tokens", "output_tokens", "cost_usd")}
            tables["cost-summary"].append({**context, **cost, "accepted": totals["accepted"],
                "cost_per_accepted_prediction": _ratio(cost["cost_usd"], totals["accepted"]),
                **{f"{field}_reported_attempts": sum(r[f"{field}_reported_attempts"] for r in runs)
                   for field in ("input_tokens", "output_tokens", "cost_usd")}})

        baseline = cells[1]
        fastest = max((r["median_accepted_predictions_per_second"] for r in cells.values() if r["reliable_for_recommendation"]), default=None)
        selected = next((r["concurrency"] for r in cells.values() if r["reliable_for_recommendation"]
                         and r["median_accepted_predictions_per_second"] >= .9 * fastest), None)
        for level, row in cells.items():
            speed = _ratio(baseline["median_wall_seconds"], row["median_wall_seconds"])
            throughput = row["median_accepted_predictions_per_second"]
            base_throughput = baseline["median_accepted_predictions_per_second"]
            row.update(speedup=speed, parallel_efficiency=_ratio(speed, level), ideal_speedup=level,
                       throughput_relative_to_1=_ratio(throughput, base_throughput),
                       throughput_relative_to_half_concurrency=_ratio(throughput, cells[level // 2]["median_accepted_predictions_per_second"]) if level > 1 else None,
                       median_http_latency_relative_to_1=_ratio(row["median_http_latency_ms_median"], baseline["median_http_latency_ms_median"]),
                       p95_http_latency_relative_to_1=_ratio(row["median_http_latency_ms_p95"], baseline["median_http_latency_ms_p95"]),
                       recommended=level == selected)
            tables["scalability-summary"].append(row)
            if level == selected:
                cost = next(r for r in tables["cost-summary"] if r["parent_experiment"] == parent and r["concurrency"] == level)
                for volume in (1000, 10000, 30000, 100000):
                    seconds = volume / throughput
                    tables["benchmark-projections"].append({**{key: row[key] for key in ("parent_experiment", "concurrency", "returned_build", "run_ids")},
                             "requests": volume, "observed_median_accepted_per_second": throughput,
                             "observed_cost_per_accepted_prediction": cost["cost_per_accepted_prediction"],
                             "estimated_seconds": seconds, "estimated_hours": seconds / 3600,
                             "estimated_cost_usd": volume * cost["cost_per_accepted_prediction"] if cost["cost_per_accepted_prediction"] is not None else None,
                             "assumption": "unchanged short-batch throughput and cost per accepted prediction"})


def _cross(tables, contexts, cells, execution, blocks):
    for parent, root in contexts.items():
        fields = (*probability_fields(root["choice_options"]), *CONFIDENCES)
        for level in LEVELS[1:]:
            rows = []
            for block in range(1, blocks + 1):
                left, right = (cells[parent, concurrency, block] for concurrency in (1, level))
                for article_id, baseline in left.items():
                    observed = right[article_id]
                    if baseline["evaluation_status"] != "evaluated" or observed["evaluation_status"] != "evaluated":
                        continue
                    comparison = {**root, "concurrency": level, "block": block, "article_id": article_id,
                                  "ordinal": baseline["ordinal"], "reference_decision": baseline["reference_decision"],
                                  "request_sha256": baseline["request_sha256"]}
                    for prefix, row in (("control", baseline), ("concurrent", observed)):
                        comparison.update({f"{prefix}_{field}": row.get(field) for field in (
                            "experiment_id", "experiment_input_sha256", "model_returned", "native_choice", "attempt_timestamp_utc", *fields)})
                    old, new = baseline["native_choice"], observed["native_choice"]
                    comparable = returned_build(baseline) == returned_build(observed) != "unreported"
                    jsd = distribution_stability([tuple(numeric_value(row, field) for field in probability_fields(root["choice_options"]))
                                                 for row in (baseline, observed)])["mean_pairwise_jsd"]
                    rows.append({**comparison, "same_known_build": comparable, "native_agreement": old == new,
                                 "directional_agreement": direction(old) == direction(new),
                                 "screening_agreement": baseline["screening_decision"] == observed["screening_decision"], "jsd_bits": jsd,
                                 **{f"absolute_difference_{field}": abs(numeric_value(observed, field) - numeric_value(baseline, field))
                                    if numeric_value(observed, field) is not None and numeric_value(baseline, field) is not None else None for field in fields}})
            tables["cross-concurrency-comparison"].extend(rows)
            for build in sorted({row["concurrent_model_returned"] for row in rows if row["same_known_build"]}):
                subset = [r for r in rows if r["same_known_build"] and r["concurrent_model_returned"] == build]
                for reference in ("all", screening.INCLUDE, screening.EXCLUDE):
                    grouped = defaultdict(list)
                    for row in subset:
                        if reference in ("all", row["reference_decision"]):
                            grouped[row["article_id"]].append(row)
                    article_pairs = [group for group in grouped.values() if len(group) == blocks]
                    tab = "cross-concurrency-summary"
                    measures = ("native_agreement", "directional_agreement", "screening_agreement", "jsd_bits",
                                *(f"absolute_difference_{field}" for field in fields))
                    tables[tab].append({**root, "concurrency": level, "returned_build": build, "reference_decision": reference,
                                       "articles_with_all_block_pairs": len(article_pairs), "same_build_pairs_observed": sum(map(len, grouped.values())),
                                       **{f"mean_{field}": average_field([{field: average_field(group, field)} for group in article_pairs], field)
                                          for field in measures}})
                labels = tuple(screening.choice_criteria(root["choice_options"]))
                counts = Counter((row["reference_decision"], row["control_native_choice"], row["concurrent_native_choice"]) for row in subset)
                tables["cross-native-transitions"].extend({**root, "concurrency": level, "returned_build": build,
                      "reference_decision": ref, "control_native_choice": before, "concurrent_native_choice": after,
                      "count": counts[ref, before, after]} for ref, before, after in product((screening.INCLUDE, screening.EXCLUDE), labels, labels))

    scored = {(row["parent_experiment"], row["concurrency"], row["block"], row["confidence_threshold"]): row
              for row in tables["effectiveness-by-run"]}
    for key, row in scored.items():
        parent, level, block, cutoff = key
        if level == 1:
            continue
        baseline = scored[parent, 1, block, cutoff]
        if (row["used_in_variability"] and baseline["used_in_variability"] and row["returned_build"] == baseline["returned_build"]):
            tables["block-matched-effectiveness"].append({**contexts[parent], "concurrency": level, "block": block,
                        "confidence_threshold": cutoff, "returned_build": row["returned_build"],
                        "control_experiment_id": baseline["experiment_id"], "concurrent_experiment_id": row["experiment_id"],
                        "control_started_utc": execution[baseline["experiment_id"]]["started_utc"], "concurrent_started_utc": row["started_utc"],
                        **{f"delta_{field}": row[field] - baseline[field] if row[field] is not None and baseline[field] is not None else None
                            for field in METRICS}})


def _aggregate_effectiveness(tables):
    entries = defaultdict(list)
    for row in tables["effectiveness-by-run"]:
        entries[row["parent_experiment"], row["concurrency"], row["confidence_threshold"], row["returned_build"]].append(row)
    operational = {(row["parent_experiment"], row["concurrency"], row["confidence_threshold"], row["returned_build"]): row
                   for row in tables["prefiltering-stability"] if row["level"] == "summary"}
    for key, runs in entries.items():
        first = runs[0]
        context = {field: first[field] for field in ("parent_experiment", "concurrency", "sample_id", "sample_sha256",
                   "references_sha256", "prompt_sha256", "backend", "returned_build", "confidence_threshold", "evaluation_policy")}
        selected = [row for row in runs if row["used_in_variability"]]
        properties = ("screening_agreement", "operational_agreement", "unstable_automatic_exclusions", "relevant_excluded_at_least_once")
        ops = {field: operational.get(key, {}).get(field) for field in properties}
        tables["effectiveness-by-concurrency"].extend({**context, **ops, "metric": metric,
             "repetitions_planned": BLOCKS, "complete_repetitions": len(selected),
             "run_ids": "|".join(row["experiment_id"] for row in runs),
             "repetitions_with_zero_FN": sum(row["FN"] == 0 for row in selected) if selected else None,
             **summarize(row[metric] for row in selected)} for metric in METRICS)
    rank = defaultdict(list)
    for row in tables["ranking-diagnostics"]:
        rank[row["parent_experiment"], row["concurrency"], row["returned_build"], row["score"]].append(row)
    for (parent, level, build, score), rows in rank.items():
        for metric in ("AUROC", "average_precision", "Brier"):
            tables["ranking-variability"].append({"parent_experiment": parent, "concurrency": level, "returned_build": build,
                                                 "score": score, "metric": metric, **summarize(r[metric] for r in rows)})


def report(database: Path, output: Path, increment: str = "7C"):
    manifest = read_manifest(output, increment)
    blocks = STUDY_BLOCKS[increment]
    event_list = execution_evidence(database, output, manifest)
    events = defaultdict(list)
    for row in event_list:
        events[row["experiment_id"]].append(row)
    tables = defaultdict(list)
    originals, contexts, native, cells, execution = {}, {}, {}, {}, {}
    evaluations = defaultdict(lambda: defaultdict(dict))
    levels = defaultdict(list)
    with store.open_database(database, writable=False) as db:
        db.execute("BEGIN")
        verify_study(db, manifest)
        for parent, group in manifest["groups"].items():
            evidence = group["parent"]
            members = {row["article_id"]: row["ordinal"] for row in evidence["members"]}
            context = {"parent_experiment": parent, "sample_id": manifest["sample_id"], "sample_sha256": manifest["sample_sha256"],
                       "references_sha256": evidence["references_sha256"], "prompt_sha256": evidence["prompt_sha256"],
                       "model": evidence["config"]["model"], "backend": evidence["config"]["backend"],
                       "choice_options": evidence["config"]["choice_options"]}
            originals[parent] = prediction_rows(reports.evaluate(db, parent, include_text=True), evidence, members, context,
                                                 experiments.selected_attempts(db, parent), {}, None)
            contexts[parent] = context
            historical = {}
            for index, name in enumerate(group["historical_7a"], 1):
                historical[name] = prediction_rows(reports.evaluate(db, name), evidence, members, context,
                                                    experiments.selected_attempts(db, name), {}, index)
            for build, cohort in build_cohorts(historical, tuple(historical)):
                add_native_diagnostics(tables, {**context, "period": "7A", "concurrency": 1, "returned_build": build,
                                    "repetitions_planned": len(historical), "repetitions_in_cohort": len(cohort),
                                    "cohort_experiments": "|".join(cohort)}, historical, originals[parent], cohort,
                                    context["choice_options"], policy_screening=True, repeat_columns=REPETITIONS)

        for plan in manifest["runs"]:
            name, parent, level = (plan[field] for field in ("experiment_id", "parent_experiment", "concurrency"))
            group = manifest["groups"][parent]
            evidence = group["parent"]
            context = contexts[parent]
            members = {key: row["ordinal"] for key, row in originals[parent].items()}
            measured, attempt_events = _execution(db, context | plan, evidence, events[name], tables, manifest["expected_returned_build"])
            execution[name] = measured
            result = reports.evaluate(db, name)
            telemetry = {key: {**row, "observed_utc": row.get("request_completed_utc")} for key, row in attempt_events.items()}
            attempts = experiments.selected_attempts(db, name)
            predictions = prediction_rows(result, evidence, members, context | plan | {"started_utc": measured["started_utc"]},
                                           attempts, telemetry, plan["repetition"])
            for key, row in predictions.items():
                event = telemetry.get((name, key, row["selected_attempt"]), {})
                row.update(session_id=event.get("session_id"), http_latency_ms=event.get("http_latency_ms"),
                           dispatch_utc=event.get("dispatch_utc"), persisted_utc=event.get("persisted_utc"))
            tables[f"predictions-{increment.lower()}"].extend(predictions.values())
            native[name] = cells[parent, level, plan["block"]] = predictions
            levels[parent, level].append(name)
            builds = {returned_build(row) for row in complete_rows(predictions.values())}
            build = "|".join(sorted(builds))
            if builds - {manifest["expected_returned_build"]}:
                print(f"Warning: {name} returned {build}; expected {manifest['expected_returned_build']}.")
            comparable = result.summary["evaluation_status"] == "complete" and len(builds) == 1 and "unreported" not in builds
            fixed = group["frozen_threshold"]
            for cutoff in (*manifest["confidence_grid"], fixed):
                evaluated = reports.evaluate(db, name, Decimal(cutoff))
                evaluations[parent, level][cutoff][name] = {r["article_id"]: {**predictions[r["article_id"]], **r} for r in evaluated.articles}
                tables["effectiveness-by-run"].append({**context, **plan, **evaluated.summary, "confidence_threshold": cutoff,
                        "returned_build": build, "is_frozen_threshold": cutoff == fixed,
                        "used_in_variability": comparable, "started_utc": measured["started_utc"]})
            for key, row in predictions.items():
                if row["evaluation_status"] == "evaluated" and row["screening_decision"] != evaluations[parent, level]["0.0"][name][key]["screening_decision"]:
                    raise ValueError(f"Native evaluation differs at threshold zero for {name} {key}.")
            if comparable:
                tables["ranking-diagnostics"].extend({**context, **plan, "returned_build": build, "started_utc": measured["started_utc"], **r}
                    for r in ranking_diagnostics(result.articles, context["choice_options"]))

    for (parent, level), names in levels.items():
        relevant = {name: native[name] for name in names}
        for build, cohort in build_cohorts(relevant, tuple(names)):
            keys = {**contexts[parent], "period": increment, "concurrency": level, "returned_build": build,
                    "repetitions_planned": blocks, "repetitions_in_cohort": len(cohort), "cohort_experiments": "|".join(cohort)}
            add_native_diagnostics(tables, keys, relevant, originals[parent], cohort, keys["choice_options"], policy_screening=True, repeat_columns=REPETITIONS)
            add_operational_diagnostics(tables, keys, evaluations[parent, level], originals[parent], cohort)

    _aggregate_effectiveness(tables)
    _cross(tables, contexts, cells, execution, blocks)
    _scalability(tables, manifest["expected_returned_build"], blocks)
    for table in ("latency-diagnostics", "cross-concurrency-comparison", "cross-concurrency-summary", "ranking-diagnostics", "benchmark-projections"):
        tables.setdefault(table, [])
    files = {}
    for name, rows in tables.items():
        columns = tuple(dict.fromkeys(key for row in rows for key in row)) or ("parent_experiment", "concurrency", "experiment_id")
        files[output / f"{name}.csv"] = csv_bytes(columns, ((row.get(c) for c in columns) for row in rows))
    frozen_log = output / SESSION_EVIDENCE
    if not frozen_log.exists():
        files[frozen_log] = "".join(json.dumps(event) + "\n" for event in event_list).encode("utf-8")
    with new_artifacts(files):
        pass
    print(f"Exported {len(tables)} tables. Verified {sum(row['accepted'] for row in execution.values())}/"
          f"{manifest['initial_request_budget']} accepted predictions.")


def plot(output: Path, increment: str = "7C"):
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    from matplotlib.lines import Line2D
    from matplotlib.ticker import FuncFormatter, PercentFormatter

    def read(name):
        with (output / f"{name}.csv").open(newline="", encoding="utf-8") as source:
            return list(csv.DictReader(source))

    rows, runs = read("scalability-summary"), read("execution-summary")
    figure, grid = plt.subplots(2, 4, figsize=(16, 8.4))
    axes = list(grid.flat)
    specs = (
        ("Successful throughput", "Accepted articles per second", "median_accepted_predictions_per_second", "accepted_predictions_per_second"),
        ("Run duration", "Wall-clock seconds", "median_wall_seconds", "wall_seconds"),
        ("Observed and ideal speedup", "Speedup vs. concurrency 1", "speedup", None),
        ("Parallel efficiency", "Observed speedup ÷ limit", "parallel_efficiency", None),
        ("HTTP latency", "Milliseconds", "median_http_latency_ms_median", "http_latency_ms_median"),
        ("Failures and retries", "Fraction of dispatched requests", "median_failure_rate", "failure_rate"),
        ("Cost per accepted article", "USD per article", "median_cost_per_accepted_prediction", "cost_per_accepted_prediction"),
        ("Peak in-flight requests", "Simultaneous HTTP requests", "median_actual_maximum_in_flight", "actual_maximum_in_flight"),
    )
    colors, markers = ("#17667b", "#a6492b"), ("o", "s")
    labels = ("Jev-Binary-D2 · binary Choice", "E03-MAYBE-D2 · four-way Choice")
    alternate = {4: "median_http_latency_ms_p95", 5: "median_retry_rate"}

    def value(row, field):
        return float(row[field]) if row[field] else float("nan")

    for i, (axis, (title, ylabel, field, run_field)) in enumerate(zip(axes, specs)):
        for j, (parent, color, marker) in enumerate(zip(PARENTS, colors, markers)):
            sample = [row for row in rows if row["parent_experiment"] == parent]
            x = [int(row["concurrency"]) for row in sample]
            axis.plot(x, [value(row, field) for row in sample], color=color, marker=marker, markersize=4.8,
                      linewidth=1.75, zorder=3 + j)
            if i in alternate:
                axis.plot(x, [value(row, alternate[i]) for row in sample], color=color, marker=marker,
                          markerfacecolor="white", markersize=4, linewidth=1.35, linestyle="--", zorder=2 + j)
            if run_field:
                observations = [row for row in runs if row["parent_experiment"] == parent and row["used_in_scalability"] == "True"]
                axis.scatter([int(row["concurrency"]) * (0.94 + .12 * j) for row in observations],
                             [value(row, run_field) for row in observations], color=color, alpha=.28, s=17, zorder=2)
        if i == 2:
            axis.plot(LEVELS, LEVELS, color="#62707e", linestyle=":", linewidth=1.5)
        if i in (3, 5):
            axis.yaxis.set_major_formatter(PercentFormatter(1, decimals=0))
        if i == 5 and all(not float(row["failure_rate"]) and not float(row["retry_rate"])
                          for row in runs if row["failure_rate"] and row["retry_rate"]):
            axis.set_ylim(-.002, .022)
            axis.set_yticks([0, .01, .02])
        if i == 6:
            axis.yaxis.set_major_formatter(FuncFormatter(lambda number, _: f"${number:.6f}"))
        axis.set(title=title, ylabel=ylabel, xlabel="Configured concurrency")
        axis.set_xscale("log", base=2)
        axis.set_xticks(LEVELS, [str(level) for level in LEVELS])
        axis.spines[["top", "right"]].set_visible(False)
        axis.grid(axis="y", color="#dce3eb", linewidth=.65)
        axis.set_axisbelow(True)
    handles = [Line2D([], [], marker=marker, color=color, label=label) for marker, color, label in zip(markers, colors, labels)]
    handles.extend((Line2D([], [], color="#62707e", linestyle=":", label="Ideal speedup"),
                    Line2D([], [], color="#62707e", linestyle="--", label="p95 latency or retry rate")))
    figure.suptitle("TRUSTSE short-batch concurrency study", x=.063, ha="left", fontsize=19, fontweight="bold")
    figure.legend(handles=handles, loc="upper center", bbox_to_anchor=(.5, .942), frameon=False, ncol=4)
    figure.text(.063, .028, f"Each point summarizes {STUDY_BLOCKS[increment]} runs of the same 30 articles. "
                "Faint markers show individual run values where plotted.")
    figure.subplots_adjust(left=.07, bottom=.105, right=.985, top=.849, wspace=.52, hspace=.44)
    with io.BytesIO() as buffer:
        figure.savefig(buffer, format="png", dpi=180, facecolor="white")
        plt.close(figure)
        with new_artifacts({output / "scalability-plots.png": buffer.getvalue()}):
            pass
