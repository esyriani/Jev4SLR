"""Evaluate the completed cross-SLR benchmarks offline."""

import argparse
import json
from collections import Counter, defaultdict
from dataclasses import fields
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from statistics import mean, median, quantiles

from jev_screening import evaluation, evaluation_reports, exclusion_policy, experiment_db as store, screening
from jev_screening.execution_log import log_path
from jev_screening.operating_points import nondominated
from jev_screening.schemas import response_metadata
from jev_screening.screening_analysis import ranking_metrics
from jev_screening.storage import csv_bytes, new_artifacts
from jev_screening.study_provenance import digest, json_bytes
from scripts import compare_trustse as trustse, cross_slr_benchmark as benchmark
from scripts.audit_trustse_alignment import historical_confusion_matrices
from scripts.prepare_cross_slr import aggregate_baselines, read_rows
from scripts.trustse_comparative_reports import at_exclusion_target, at_fn_budget, dominates, summarize_execution

COHORTS = {"TRUSTSE": (530, 109, 421), "BEHAVE": (584, 144, 440)}
TRANSFER_COHORTS = {"ESM_2": (114, 61, 53), "TESTNN": (175, 85, 90), "DTCPS": (401, 134, 267)}
METRICS = tuple(evaluation.metrics(evaluation.Confusion())) + ("execution_coverage",)
COUNT_FIELDS = ("N", "N_classified", "N_positive", "N_negative", "TP", "TN", "FP", "FN", "UK", "UK_POS", "UK_NEG")
UNKNOWN_GOLD = {"N_positive", "N_negative", "UK_POS", "UK_NEG",
                "prefiltering_loss", "retention_recall", "negative_exclusion_rate"}
CONFIGURATIONS = ("Jev-Binary", "Jev-FourWay", "COT", "SELECTION")
PREDICTION_FIELDS = tuple(field.name for field in fields(screening.Prediction) if field.name != "decision")


def _native(row, config, expected):
    raw = json.loads(row["response_json"], parse_float=Decimal)
    metadata = response_metadata(raw)
    native = screening.normalize(raw["answers"], primitive=config.primitive,
                                 threshold=config.threshold, choice_options=config.choice_options)
    fields_to_check = {**{key: getattr(native, key) for key in PREDICTION_FIELDS},
                       "predicted_decision": native.decision,
                       **{key: metadata.get(key) for key in ("model_returned", "response_id", "provider",
                                                              "input_tokens", "output_tokens", "cost_usd")}}
    for key, value in fields_to_check.items():
        actual = Decimal(row[key]) if isinstance(value, Decimal) and row[key] is not None else row[key]
        if actual != value:
            raise ValueError(f"{config.name} accepted response differs from the stored {key}.")
    if metadata.get("model_returned") != expected or metadata.get("provider") != "TypeSafe":
        raise ValueError(f"{config.name} returned an unexpected model or provider.")
    return metadata["response_id"]


def _verify_events(events, plan, accepted, concurrency):
    starts, ends, dispatched, completed = set(), set(), {}, {}
    for event in events:
        if (event["backend"], event["configured_concurrency"], event["experiment_input_sha256"]) != (
                "openrouter", concurrency, plan["experiment_input_sha256"]):
            raise ValueError("Execution telemetry differs from the frozen plan.")
        session = event["session_id"]
        kind = event["event"]
        if kind == "session_started" and session not in starts:
            starts.add(session)
        elif kind == "session_finished" and session in starts and session not in ends:
            ends.add(session)
        elif kind in ("attempt_dispatched", "attempt_completed") and session in starts - ends:
            key = (event["article_id"], event["attempt"])
            target = dispatched if kind == "attempt_dispatched" else completed
            if key in target or event["request_sha256"] != plan["request_sha256"].get(key[0]):
                raise ValueError("Duplicate or inconsistent attempt in execution telemetry.")
            target[key] = event
        else:
            raise ValueError("Unexpected event or session order in execution telemetry.")
    if not starts or starts != ends or set(completed) - dispatched.keys():
        raise ValueError("Execution telemetry has missing session or attempt evidence.")
    for row in accepted.values():
        key = (row["article_id"], row["attempt"])
        event = completed.get(key)
        if (not event or event["session_id"] != dispatched[key]["session_id"]
                or any(event.get(field) != row[field] for field in ("status", "http_status", "model_returned",
                                                                  "response_id", "provider", "input_tokens", "output_tokens"))
                or (Decimal(event["cost_usd"]) if event.get("cost_usd") is not None else None)
                != (Decimal(row["cost_usd"]) if row["cost_usd"] is not None else None)
                or event["http_latency_ms"] != row["latency_ms"]):
            raise ValueError("Accepted prediction differs from the completed-attempt telemetry.")


def load_results(path, dataset, response_ids, cohort):
    manifest, policies = benchmark.load_plan(path)
    if manifest["dataset"] != dataset or manifest["blockers"]:
        raise ValueError(f"{dataset} has no released benchmark plan.")
    database = path / benchmark.DATABASE
    log = log_path(database)
    event_groups = defaultdict(list)
    for line in log.read_text(encoding="utf-8").splitlines():
        event = json.loads(line)
        event_groups[event["experiment_id"]].append(event)
    results, evidence_manifest = {}, {}
    with store.open_database(database, writable=False) as db:
        db.execute("BEGIN")
        if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError(f"SQLite integrity check failed for {dataset}.")
        prepared = benchmark.validate(db, manifest, policies, path)
        if event_groups.keys() != {plan.config.name for plan in prepared.values()}:
            raise ValueError(f"{dataset} execution log does not match the planned experiments.")
        for key, prep in prepared.items():
            config = prep.config
            policy = policies[key]
            saved = manifest["plans"][key]
            events = event_groups[config.name]
            execution, _, accepted = summarize_execution(key, saved, db, events)
            if accepted.keys() != prep.requests.keys() or any(row["status"] != "ok" for row in accepted.values()):
                raise ValueError(f"{config.name} has incomplete accepted evidence.")
            _verify_events(events, saved, accepted, manifest["concurrency"])
            for row in accepted.values():
                identifier = _native(row, config, policy["returned_build"])
                if identifier in response_ids:
                    raise ValueError("A live response ID is shared between accepted benchmark records.")
                response_ids.add(identifier)
            base = evaluation_reports.evaluate(db, config.name, evaluation.DEFAULT_CONFIDENCE_THRESHOLD,
                                               reference_mode="reproduce")
            articles = [exclusion_policy.from_prediction(row, config.choice_options) for row in base.articles]
            if ((len(articles), base.summary["N_positive"], base.summary["N_negative"]) != cohort
                    or any(item.status != "valid" or item.decision != row["screening_decision"]
                           for item, row in zip(articles, base.articles))):
                raise ValueError(f"{config.name} has incomplete or inconsistent evaluation evidence.")
            results[key] = (policy, articles, base.articles, execution)
            evidence_manifest[key] = {field: base.summary[field] for field in ("prompt_sha256", "protocol_sha256",
                             "experiment_input_sha256", "predictions_sha256", "reference_snapshot_sha256")}
    return results, {"plan_sha256": manifest["plan_sha256"], "policy_sha256": manifest["policy_sha256"],
                     "execution_log_sha256": digest(log.read_bytes()), "experiments": evidence_manifest}


def history(path, dataset, cohort):
    if dataset == "TRUSTSE":
        source = path / "historical-confusion-matrices.csv"
        rows = [{"prompt": prompt, "basis": "historical_archive", **matrix.counts(), **evaluation.metrics(matrix)}
                for prompt, matrix in historical_confusion_matrices(source).items()]
        native = [{**r, "family": "GPT-4-Turbo", "configuration": r["prompt"], "source": "historical_archive",
                   "count": int(r["total"])} for r in read_rows(source) if r["llm_outcome"] != "TOTAL"]
    else:
        source = path / "historical-outcomes-audit.json"
        audit = json.loads(source.read_bytes())
        rows = aggregate_baselines(audit["points"], *cohort[1:])
        native = []
        for row in rows:
            if row["basis"] != "historical_archive":
                continue
            for label, positive, negative, total in (("INCLUDE", row["TP"], row["FP"], row["TP"] + row["FP"]),
                    ("EXCLUDE", row["FN"], row["TN"], row["FN"] + row["TN"]), ("UK", None, None, row["UK"])):
                native.append({"dataset": dataset, "family": "GPT-4-Turbo", "configuration": row["prompt"],
                               "source": row["basis"], "llm_outcome": label, "gold_include": positive,
                               "gold_exclude": negative, "count": total})
    for row in rows:
        positive = row["TP"] + row["FN"]
        loss = row["prefiltering_loss"]
        row.update(dataset=dataset, family="GPT-4-Turbo", configuration=row.pop("prompt"),
                   execution_coverage=None, exclusions=row["TN"] + row["FN"],
                   evidence_loss_min=loss if loss is not None else row["FN"] / (positive + row["UK"]),
                   evidence_loss_max=loss if loss is not None else row["FN"] / positive)
        if row["N"] != cohort[0]:
            raise ValueError(f"{dataset} historical counts differ from the study denominators.")
    native = [{k: row[k] for k in ("dataset", "family", "configuration", "source", "llm_outcome", "count",
                                 "gold_include", "gold_exclude")} for row in native]
    return rows, native, digest(source.read_bytes())


def _point(result):
    return {**result.point.metrics(), "exclusions": len(result.excluded), "execution_coverage": 1.0}


def matched_comparisons(context, points, frozen, historical):
    zero = at_fn_budget(points, 0)
    for gpt in historical:
        target = gpt["exclusions"]
        cap = gpt["FN"]
        best = at_fn_budget(points, cap)
        reached = at_exclusion_target(points, target)
        best_exclusions = len(best.excluded)
        for source, result in (("frozen", frozen), ("retrospective", best)):
            exclusions, fn = len(result.excluded), result.point.matrix.fn
            candidate = (result if exclusions >= target else None) if source == "frozen" else reached
            robust = False
            if candidate is not None:
                # At the minimum historical rate, equality still permits a strict workload gain.
                min_historical = Fraction(cap, gpt["N_positive"] or gpt["TP"] + cap + gpt["UK"])
                rate = Fraction(candidate.point.matrix.fn, candidate.point.matrix.positives)
                robust = rate < min_historical or (rate == min_historical and len(candidate.excluded) > target)
                if source == "retrospective" and not robust:
                    robust = any(len(p.excluded) > target and Fraction(p.point.matrix.fn, p.point.matrix.positives)
                                 == min_historical for p in points)
            yield {"dataset": context["dataset"], "configuration": context["configuration"],
                   "historical_prompt": gpt["configuration"], "policy": source,
                   "historical_FN": cap, "historical_exclusions": target, "historical_work_saved": gpt["work_saved"],
                   "jev_FN": fn, "jev_exclusions": exclusions, "jev_work_saved": _point(result)["work_saved"],
                   "jev_evidence_loss": _point(result)["prefiltering_loss"],
                   "jev_dominates_on_FN_counts": dominates(exclusions, fn, target, cap),
                   "gpt_dominates_this_point_on_FN_counts": dominates(target, cap, exclusions, fn),
                   "exact_FN_and_work_tie": (exclusions, fn) == (target, cap),
                   "jev_rate_dominance_robust_to_historical_UK_split": robust,
                   "zero_FN_exclusions": len(zero.excluded) if source == "retrospective" else None,
                   "zero_FN_work_saved": _point(zero)["work_saved"] if source == "retrospective" else None,
                   "max_exclusions_at_historical_FN": best_exclusions if source == "retrospective" else None,
                   "FN_at_max_exclusions": best.point.matrix.fn if source == "retrospective" else None,
                   "target_feasible": reached is not None if source == "retrospective" else None,
                   "min_FN_at_historical_work_saved": reached.point.matrix.fn if source == "retrospective" and reached else None,
                   "min_evidence_loss_at_historical_work_saved": _point(reached)["prefiltering_loss"]
                   if source == "retrospective" and reached else None,
                   "exclusions_at_min_evidence_loss": len(reached.excluded) if source == "retrospective" and reached else None}


def dataset_tables(dataset, results, archived, tables):
    for key, (policy, articles, rows, execution) in results.items():
        score = policy["score"]
        context = {"dataset": dataset, "family": "Jev", "configuration": key, "score": score,
                   "score_formula": policy["formula"]}
        frozen = exclusion_policy.evaluate(articles, score, policy["threshold_exact"])
        points = exclusion_policy.observed_points(articles, score)
        front = {p.threshold for p in nondominated([p.point for p in points], include_no_prefiltering=True)}
        for result in points:
            tables["retrospective-operating-points"].append({**context, **_point(result),
                                                   "pareto": result.point.threshold in front})
        loss = _point(frozen)["prefiltering_loss"]
        tables["frozen-policy-effectiveness"].append({**context, "basis": "frozen_before_benchmark",
                                        **_point(frozen), "evidence_loss_min": loss, "evidence_loss_max": loss})
        tables["execution-summary"].append({"dataset": dataset, "family": "Jev", **execution})
        tables["matched-comparisons"].extend(matched_comparisons(context, points, frozen, archived))
        counts = Counter((row["native_choice"], row["reference_decision"]) for row in rows)
        for label in screening.choice_criteria(policy["choice_options"]):
            pos, neg = counts[label, screening.INCLUDE], counts[label, screening.EXCLUDE]
            tables["native-outcomes"].append({**context, "source": "native_response", "llm_outcome": label,
                                             "count": pos + neg, "share": (pos + neg) / len(rows),
                                             "gold_include": pos, "gold_exclude": neg})
        rank = ranking_metrics((value, item.reference == screening.EXCLUDE) for item in articles
                               if (value := item.score(score)) is not None)
        tables["exclusion-ranking"].append({**context, **rank})


def aggregate(rows, label):
    gold_known = all(row["UK_POS"] is not None for row in rows)
    unknown = UNKNOWN_GOLD if not gold_known else set()
    if not gold_known:
        # Work Saved and classification metrics depend on total UK only. Discard any split-dependent outputs.
        uk_pos, uk_neg = sum(row["UK"] for row in rows), 0
    else:
        uk_pos, uk_neg = (sum(row[field] for row in rows) for field in ("UK_POS", "UK_NEG"))
    pooled = evaluation.Confusion(*(sum(row[field] for row in rows) for field in ("TP", "TN", "FP", "FN")), uk_pos, uk_neg)
    size = pooled.evaluated
    execution = (sum(row["N"] * row["execution_coverage"] for row in rows) / size
                 if all(row["execution_coverage"] is not None for row in rows) else None)
    totals = {**pooled.counts(), **evaluation.metrics(pooled), "execution_coverage": execution}
    context = {"population": label, "family": rows[0]["family"],
               "configuration": rows[0]["configuration"], "datasets": len(rows)}
    pooled_row = {**context, **{key: None if key in unknown else value for key, value in totals.items()}}
    stats = []
    for metric in METRICS:
        observed = [row[metric] for row in rows if row[metric] is not None]
        complete = len(observed) == len(rows)
        q1, _, q3 = (quantiles(observed, n=4, method="inclusive") if len(observed) > 1 else
                     observed * 3 if observed else (None,) * 3)
        stats.append({**context, "metric": metric, "datasets_defined": len(observed),
                      "macro_mean": mean(observed) if complete else None, "median": median(observed) if complete else None,
                      "Q1": q1 if complete else None, "Q3": q3 if complete else None,
                      "IQR": q3 - q1 if complete else None, "micro": pooled_row[metric]})
    return pooled_row, stats


def populations(cohorts):
    transfer = tuple(dataset for dataset in cohorts if dataset in TRANSFER_COHORTS)
    full = "all_reviews" if transfer else "both_reviews"
    groups = {full: tuple(cohorts), "without_TRUSTSE": tuple(dataset for dataset in cohorts if dataset != "TRUSTSE")}
    if transfer:
        groups["new_reviews"] = transfer
    return groups


def cross_dataset_tables(main, matches, tables, cohorts, groups):
    cases = {dataset: {row["configuration"]: row for row in main if row["dataset"] == dataset} for dataset in cohorts}
    for population, datasets in groups.items():
        for config in CONFIGURATIONS:
            pooled, stats = aggregate([cases[d][config] for d in datasets], population)
            tables["micro-aggregate"].append(pooled)
            tables["macro-median-iqr"].extend(stats)
        for left, right in (("Jev-Binary", "Jev-FourWay"), *((j, h) for j in ("Jev-Binary", "Jev-FourWay") for h in ("COT", "SELECTION"))):
            for metric in ("MCC", "balanced_accuracy", "work_saved", "prefiltering_loss", "FN"):
                outcomes = Counter()
                for dataset in datasets:
                    a, b = (cases[dataset][name][metric] for name in (left, right))
                    if a is None or b is None:
                        outcome = "unavailable"
                    elif a == b:
                        outcome = "tie"
                    else:
                        outcome = "win" if (a < b if metric in ("prefiltering_loss", "FN") else a > b) else "loss"
                    outcomes[outcome] += 1
                    if len(datasets) == len(cohorts):
                        tables["dataset-wins-ties-losses"].append({"dataset": dataset, "left": left, "right": right,
                                                                   "metric": metric, "left_value": a, "right_value": b,
                                                                   "outcome_for_left": outcome})
                tables["cross-dataset-wins-ties-losses"].append({"population": population, "left": left, "right": right,
                    "metric": metric, **{state: outcomes[state] for state in ("win", "tie", "loss", "unavailable")}})
        for configuration in ("Jev-Binary", "Jev-FourWay"):
            for historical in ("COT", "SELECTION"):
                for policy in ("frozen", "retrospective"):
                    rows = [row for row in matches if row["dataset"] in datasets and
                            (row["configuration"], row["historical_prompt"], row["policy"]) ==
                            (configuration, historical, policy)]
                    wins = sum(row["jev_dominates_on_FN_counts"] for row in rows)
                    robust = sum(row["jev_rate_dominance_robust_to_historical_UK_split"] for row in rows)
                    tables["dominance-summary"].append({"population": population, "configuration": configuration,
                        "historical_prompt": historical, "policy": policy, "datasets": len(rows),
                        "dominates_on_FN_counts": wins, "dominance_proportion": wins / len(rows),
                        "robust_rate_dominance": robust, "robust_rate_dominance_proportion": robust / len(rows)})
    for row in main:
        total, positive, _ = cohorts[row["dataset"]]
        tables["prevalence-and-effectiveness"].append({key: row[key] for key in ("dataset", "family", "configuration",
                                                            "FN", "work_saved", "prefiltering_loss", "coverage")}
                                                     | {"curation_prevalence": positive / total})


def execution_totals(execution, cohorts, groups):
    live = [row for row in execution if row["family"] == "Jev"]
    totals = []
    selected = {dataset: (dataset,) for dataset in cohorts} | {
        key: values for key, values in groups.items() if key != "without_TRUSTSE"}
    for population, datasets in selected.items():
        rows = [row for row in live if row["dataset"] in datasets]
        wall = sum(row["session_wall_seconds"] for row in rows)
        totals.append({"population": population, "session_wall_seconds": wall,
                       "accepted_articles_per_second": sum(row["accepted"] for row in rows) / wall,
                       **{field: sum(row[field] for row in rows) if all(row[field] is not None for row in rows) else None
                          for field in ("accepted", "attempts", "failed_attempts", "retries", "input_tokens",
                                        "output_tokens", "cost_usd")}})
    return totals


def export(root, trustse_path, output, test_results, *, include_transfer=False):
    if output.exists():
        raise FileExistsError(output)
    tables, provenance = defaultdict(list), {}
    identifiers = set()
    cohorts = COHORTS | TRANSFER_COHORTS if include_transfer else COHORTS
    groups = populations(cohorts)
    for dataset, cohort in cohorts.items():
        path = trustse_path if dataset == "TRUSTSE" else root / dataset
        results, evidence = load_results(path, dataset, identifiers, cohort)
        baseline, native, historical_hash = history(path, dataset, cohort)
        provenance[dataset] = {**evidence, "historical_source_sha256": historical_hash}
        archived = [row for row in baseline if row["basis"] == "historical_archive"]
        tables["historical-gpt4-metrics"].extend(baseline)
        tables["native-outcomes"].extend({**row, "share": row["count"] / cohort[0]} for row in native)
        dataset_tables(dataset, results, archived, tables)
        tables["frozen-policy-effectiveness"].extend(archived)
        for row in archived:
            tables["execution-summary"].append({"dataset": dataset, "family": "GPT-4-Turbo",
                                                "configuration": row["configuration"]})
    main = tables["frozen-policy-effectiveness"]
    if len({item["policy_sha256"] for item in provenance.values()}) != 1:
        raise ValueError("The reviewed benchmarks do not share the same frozen policy manifest.")
    cross_dataset_tables(main, tables["matched-comparisons"], tables, cohorts, groups)
    tables["execution-totals"] = execution_totals(tables["execution-summary"], cohorts, groups)
    tables["pareto-operating-points"] = [row for row in tables["retrospective-operating-points"] if row["pareto"]]
    tables["matched-fn-budgets"] = [row for row in tables["matched-comparisons"] if row["policy"] == "retrospective"]
    files = {}
    for key, rows in tables.items():
        columns = tuple(dict.fromkeys(column for row in rows for column in row))
        files[key + ".csv"] = csv_bytes(columns, ([row.get(column) for column in columns] for row in rows))
    for dataset in cohorts:
        rows = [row for row in main if row["dataset"] == dataset]
        columns = ("family", "configuration", "basis", *COUNT_FIELDS, *METRICS, "exclusions",
                   "evidence_loss_min", "evidence_loss_max")
        files[dataset.lower() + "-metrics.csv"] = csv_bytes(columns, ([row.get(key) for key in columns] for row in rows))
    from scripts.cross_slr_figures import figures
    from scripts.cross_slr_report import completion, extension
    files.update(figures(tables, tuple(cohorts)))
    report = extension if include_transfer else completion
    files["completion-report.md"] = report(tables, test_results).encode("utf-8")
    files["analysis-provenance.json"] = json_bytes({"datasets": provenance, "unique_live_responses": len(identifiers)})
    if test_results:
        files["automated-tests.xml"] = test_results.read_bytes()
    files["artifact-sha256.json"] = json_bytes({name: digest(body) for name, body in files.items()})
    with new_artifacts({output / name: body for name, body in files.items()}, directory=output):
        pass
    print(f"Verified {len(identifiers)} live responses. Exported {len(files)} analysis artifacts at {output}.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=benchmark.ROOT)
    parser.add_argument("--trustse", type=Path, default=trustse.OUTPUT)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--include-transfer", action="store_true",
                        help="Include the completed ESM_2, TESTNN, and DTCPS benchmarks.")
    parser.add_argument("--test-results", type=Path)
    args = parser.parse_args(argv)
    output = args.output or args.root / ("analysis-expanded" if args.include_transfer else "analysis")
    export(args.root, args.trustse, output, args.test_results, include_transfer=args.include_transfer)


if __name__ == "__main__":
    main()
