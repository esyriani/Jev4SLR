"""Report Increment 9 aggregate comparisons from persisted prediction evidence."""

import csv
import json
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

from jev_screening import evaluation, evaluation_reports, exclusion_policy, experiment_db as store, experiments
from jev_screening import reference_snapshots as refs
from jev_screening.execution_log import log_path
from jev_screening.screening_analysis import distribution, ranking_metrics
from jev_screening.storage import csv_bytes, new_artifacts
from jev_screening.study_provenance import digest, json_bytes
from scripts.audit_trustse_alignment import historical_confusion_matrices
from scripts.compare_trustse import DATABASE, load_plan

CAPS = (0, 5, 33)


def _threshold_key(result):
    threshold = result.point.threshold
    return (threshold is None, threshold)


def at_fn_budget(points, budget):
    """Maximize automatic exclusions, then prefer fewer FN and the lowest observed gate."""
    eligible = (result for result in points if result.point.matrix.fn <= budget)
    return min(eligible, key=lambda result: (-len(result.excluded), result.point.matrix.fn, _threshold_key(result)))


def at_exclusion_target(points, target):
    eligible = (result for result in points if len(result.excluded) >= target)
    return min(eligible, key=lambda result: (result.point.matrix.fn, -len(result.excluded), _threshold_key(result)), default=None)


def dominates(left_excluded, left_fn, right_excluded, right_fn):
    return (left_excluded >= right_excluded and left_fn <= right_fn
            and (left_excluded > right_excluded or left_fn < right_fn))


def _frontier(points):
    """Find the frontier under common corpus denominators, including retained failures."""
    return [left for left in points if not any(
        dominates(len(right.excluded), right.point.matrix.fn, len(left.excluded), left.point.matrix.fn) for right in points)]


def _read_csv(path):
    with path.open(newline="", encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream))


def _summarize_execution(name, saved, db, events):
    experiment = saved["experiment_id"]
    attempts = db.execute("SELECT * FROM jev_attempts WHERE experiment_id=?", (experiment,)).fetchall()
    accepted = experiments.selected_attempts(db, experiment)
    admitted = {row["article_id"] for row in attempts}
    if admitted - saved["request_sha256"].keys() or any(digest(row["request_json"]) != saved["request_sha256"][row["article_id"]]
                                                       for row in attempts):
        raise ValueError(f"{experiment} includes attempts outside the frozen benchmark requests.")
    successes = [row for row in accepted.values() if row["status"] == "ok"]
    if any(row["http_status"] != 200 or not row["response_json"] or not row["response_id"]
           or row["response_id"].startswith("mock-") for row in successes):
        raise ValueError(f"{experiment} has accepted records without valid live response evidence.")
    starts = [row["started_utc"] for row in events if row["event"] == "session_started"]
    ends = [row for row in events if row["event"] == "session_finished"]
    if not ends:
        raise ValueError(f"No completed execution-session telemetry exists for {experiment}.")
    wall = sum(row["wall_seconds"] for row in ends)
    counts = Counter(row["status"] for row in attempts)
    status = {"configuration": name, "experiment_id": experiment, "accepted": len(successes),
              "articles_attempted": len(admitted), "initial_attempts": sum(r["attempt"] == 1 for r in attempts),
              "failed_articles": sum(r["status"] == "error" for r in accepted.values()),
              "articles_pending_or_missing": len(saved["request_sha256"]) - len(accepted) + sum(
                  row["status"] == "running" for row in accepted.values()),
              "attempts": len(attempts), "failed_attempts": counts["error"], "retries": sum(r["attempt"] > 1 for r in attempts),
              "started_utc": min(starts), "ended_utc": max(row["ended_utc"] for row in ends), "sessions": len(ends),
              "session_wall_seconds": wall, "accepted_articles_per_second": len(successes) / wall,
              "dispatched_requests_per_second": sum(r["dispatched_attempts"] for r in ends) / wall,
              "peak_active_http": max((row["actual_maximum_in_flight"] for row in ends
                                       if row["actual_maximum_in_flight"] is not None), default=None),
              "provider": "|".join(sorted({r["provider"] or "unreported" for r in successes})),
              "returned_model": "|".join(sorted({r["model_returned"] or "unreported" for r in successes}))}
    for field in ("rate_limit_responses", "transport_timeouts", "http_timeout_responses"):
        status[field] = sum(row[field] for row in ends)
    for field in ("input_tokens", "output_tokens", "cost_usd"):
        values = [Decimal(row[field]) for row in attempts if row[field] is not None]
        status[field] = sum(values) if values else None
        status[f"{field}_reported_attempts"] = len(values)
    status.update({f"http_latency_ms_{field}": value for field, value in
                   distribution(row["latency_ms"] for row in successes if row["latency_ms"] is not None).items()})
    failures = [{"configuration": name, "experiment_id": experiment, "article_id": row["article_id"],
                 "attempt": row["attempt"], "status": row["status"], "http_status": row["http_status"],
                 "retryable": row["retryable"], "error_message": row["error_message"],
                 "eventually_accepted": accepted[row["article_id"]]["status"] == "ok"}
                for row in attempts if row["status"] != "ok"]
    return status, failures, accepted


def _load(output, manifest, choices):
    path = output / DATABASE
    snapshot = refs.load(output / "reference-snapshot.json")
    if snapshot.sha256 != manifest["reference_snapshot_sha256"] or snapshot.dataset_sha256 != manifest["dataset_sha256"]:
        raise ValueError("The benchmark reference snapshot differs from the approved evidence.")
    ids = [ref.article.article_id for ref in snapshot.references]
    overlap = {row["article_id"]: row["development_overlap"] == "True" for row in _read_csv(output / "development-overlap.csv")}
    if len(ids) != len(overlap) or set(ids) != overlap.keys() or refs.fingerprint(ids) != manifest["membership_sha256"]:
        raise ValueError("The overlap or snapshot membership differs from the frozen benchmark cohort.")
    events = defaultdict(list)
    for line in log_path(path).read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        events[row["experiment_id"]].append(row)
    data = {}
    with store.open_database(path, writable=False) as db:
        db.execute("BEGIN")
        if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("The benchmark database failed its SQLite integrity check.")
        if refs.dataset_fingerprint(snapshot.dataset_id, refs.dataset_articles(db, snapshot.dataset_id), snapshot.rules) != snapshot.dataset_sha256:
            raise ValueError("The benchmark research records have changed since preflight.")
        for config, frozen in choices.items():
            plan = manifest["plans"][config]
            name = plan["experiment_id"]
            if any(r["backend"] != "openrouter" or r["configured_concurrency"] != manifest["concurrency"]
                   or r["experiment_input_sha256"] != plan["experiment_input_sha256"] for r in events[name]):
                raise ValueError(f"{name} execution sessions differ from the approved controls.")
            execution, failures, accepted = _summarize_execution(config, plan, db, events[name])
            if any(row["model_returned"] != frozen["returned_build"] for row in accepted.values() if row["status"] == "ok"):
                raise ValueError(f"{name} contains a different model build and cannot enter the frozen comparison.")
            result = evaluation_reports.evaluate(db, name, evaluation.DEFAULT_CONFIDENCE_THRESHOLD,
                                                 reference_mode="reproduce", include_text=True)
            summary = result.summary
            expected = {"experiment_input_sha256": plan["experiment_input_sha256"], "reference_snapshot_sha256": snapshot.sha256,
                        **{field: frozen[field] for field in ("model", "backend", "prompt_sha256", "protocol_sha256", "choice_options")}}
            if any(summary[field] != value for field, value in expected.items()) or [r["article_id"] for r in result.articles] != ids:
                raise ValueError(f"{name} evaluation evidence differs from the frozen benchmark plan.")
            evidence = [exclusion_policy.from_prediction(row, frozen["choice_options"]) for row in result.articles]
            if any(item.status == "valid" and item.decision != base["screening_decision"]
                   for item, base in zip(evidence, result.articles)):
                raise ValueError(f"{name} exclusion policy changed a zero-cutoff decision.")
            data[config] = (evidence, result, execution, failures, accepted)
    return data, overlap


def _historical(path):
    return {name: {"configuration": name, "family": "GPT-4-Turbo", "policy_source": "historical_operating_point",
                   "N_expected": counts.evaluated, **counts.counts(), **evaluation.metrics(counts),
                   "N_automatic_exclusions": counts.tn + counts.fn,
                   "corpus_work_saved": (counts.tn + counts.fn) / counts.evaluated,
                   "corpus_prefiltering_loss": counts.fn / counts.positives,
                   "corpus_retention_recall": 1 - counts.fn / counts.positives}
            for name, counts in historical_confusion_matrices(path).items()}


def _exclusion_auc(articles, score):
    return ranking_metrics((value, article.reference == "EXCLUDE") for article in articles
                           if (value := article.score(score)) is not None)


def summarize(data, choices, overlap, historical):
    tables = defaultdict(list)
    tables["historical-gpt4-metrics"] = list(historical.values())
    frozen_results = []
    for name, frozen in choices.items():
        articles, base, execution, failures, accepted = data[name]
        score, threshold = frozen["score"], frozen["threshold_exact"]
        context = {"configuration": name, "family": "Jev", "score": score, "score_formula": frozen["formula"]}
        frozen_result = exclusion_policy.evaluate(articles, score, threshold)
        auc = _exclusion_auc(articles, score)
        row = {**context, "policy_source": "frozen_before_benchmark", **frozen_result.metrics(),
               "conditional_exclusion_AUROC": auc["AUROC"], "N_definite_EXCLUDE": auc["N_positive"] + auc["N_negative"],
               "benchmark_input_sha256": base.summary["experiment_input_sha256"],
               "predictions_sha256": base.summary["predictions_sha256"], "reference_snapshot_sha256": base.summary["reference_snapshot_sha256"]}
        frozen_results.append(row)
        tables["execution-summary"].append(execution)
        tables["execution-failures"].extend(failures)
        points = exclusion_policy.observed_points(articles, score)
        frontier = {point.point.threshold for point in _frontier(points)}
        for point in points:
            entry = {**context, "policy_source": "retrospective_observed_point", **point.metrics(),
                     "nondominated_within_configuration": point.point.threshold in frontier}
            tables["retrospective-operating-points"].append(entry)
            if entry["nondominated_within_configuration"]:
                tables["pareto-operating-points"].append(entry)
        for cap in CAPS:
            point = at_fn_budget(points, cap)
            tables["matched-fn-budgets"].append({**context, "maximum_FN": cap, "policy_source": "retrospective_observed_point",
                                                **point.metrics()})
        for prompt, prior in historical.items():
            excluded, fn = prior["N_automatic_exclusions"], prior["FN"]
            selected = at_exclusion_target(points, excluded)
            best = at_fn_budget(points, fn)
            tables["matched-work-saved"].append({**context, "gpt4_prompt": prompt, "target_exclusions": excluded,
                                                 "target_work_saved_exact": str(Fraction(excluded, prior["N_expected"])),
                                                 "feasible": selected is not None,
                                                 **(selected.metrics() if selected else {})})
            for source, point in (("frozen_before_benchmark", frozen_result), ("retrospective_best_at_gpt4_FN", best)):
                size, loss = len(point.excluded), point.point.matrix.fn
                tables["dominance-comparisons"].append(
                    {**context, "policy_source": source, "gpt4_prompt": prompt, "gpt4_exclusions": excluded, "gpt4_FN": fn,
                     **point.metrics(), "jev_dominates_gpt4": dominates(size, loss, excluded, fn),
                     "gpt4_dominates_this_jev_point": dominates(excluded, fn, size, loss),
                     "exact_operating_point_tie": size == excluded and loss == fn})
        for label, flag in (("no_identified_development_overlap", False), ("mapped_or_possible_development_overlap", True)):
            subset = [article for article in articles if overlap[article.article_id] == flag]
            result = exclusion_policy.evaluate(subset, score, threshold)
            tables["supplementary-unseen-effectiveness"].append({**context, "population": label, **result.metrics()})
        for base_row, routed in zip(base.articles, frozen_result.rows):
            attempt = accepted.get(routed.article.article_id)
            tables["article-predictions"].append(
                {**context, **base_row, "development_overlap": overlap[routed.article.article_id],
                 "zero_cutoff_screening_decision": base_row["screening_decision"],
                 "frozen_score_exact": str(routed.score) if routed.score is not None else None,
                 "frozen_threshold_exact": threshold, "frozen_route": routed.route,
                 "frozen_screening_decision": routed.decision, "frozen_retention_reason": routed.reason,
                 "policy_prediction_status": routed.article.status,
                 "frozen_confusion_category": evaluation.classify(routed.article.reference, routed.decision)
                 if routed.article.reference and routed.decision else None,
                 "raw_request_sha256": digest(attempt["request_json"]) if attempt else None,
                 "raw_response_sha256": digest(attempt["response_json"]) if attempt and attempt["response_json"] else None})
    tables["frozen-policy-effectiveness"] = frozen_results + list(historical.values())
    return tables


def _csv(rows, fields=()):
    columns = tuple(dict.fromkeys((*fields, *(field for row in rows for field in row))))
    return csv_bytes(columns, ([row.get(field) for field in columns] for row in rows))


def report(output: Path, test_report: Path | None = None):
    manifest, choices = load_plan(output)
    historical = _historical(output / "historical-confusion-matrices.csv")
    if any((row["N_expected"], row["N_positive"], row["N_negative"]) != (530, 109, 421) for row in historical.values()):
        raise ValueError("GPT-4-Turbo aggregates differ from the approved denominators.")
    data, overlap = _load(output, manifest, choices)
    tables = summarize(data, choices, overlap, historical)
    from scripts.trustse_comparative_summary import plot, completion
    files = {name + ".csv": _csv(rows) for name, rows in tables.items() if name != "execution-failures"}
    files["execution-failures.csv"] = _csv(tables["execution-failures"], ("configuration", "experiment_id", "article_id",
                                                                          "attempt", "status", "http_status", "retryable",
                                                                          "error_message", "eventually_accepted"))
    if test_report:
        files["automated-tests.xml"] = test_report.read_bytes()
    files.update(plot(tables))
    files["completion-report.md"] = completion(tables, overlap, test_report).encode("utf-8")
    files["report-sha256.json"] = json_bytes({name: digest(content) for name, content in files.items()})
    with new_artifacts({output / name: content for name, content in files.items()}):
        pass
    duration = max(datetime.fromisoformat(row["ended_utc"]) for row in tables["execution-summary"]) - min(
        datetime.fromisoformat(row["started_utc"]) for row in tables["execution-summary"])
    print(f"Exported {len(files)} benchmark artifacts. First session start to last session end: {duration.total_seconds():.2f}s.")
