"""Offline reports for the frozen TRUSTSE validation experiments."""

import json
from collections import Counter
from decimal import Decimal
from pathlib import Path
from statistics import mean, median

from jev_screening import evaluation as policy, evaluation_reports as reports, experiment_db as store, experiments, screening
from jev_screening.storage import csv_bytes, new_artifacts
from scripts.validate_trustse import DESCRIPTIVE, PARENTS, digest, frozen_threshold, manifests, verify_d1, verify_request, verify_sample

CONTRASTS = (("E02", "E04"), ("E03-MAYBE", "E05"))
DIRECTION_PAIRS = (("E02", "E03-MAYBE"), ("E04", "E05"))
METRICS = (*reports.CONFUSION_FIELDS, *reports.METRIC_FIELDS)
CONTEXT = ("sample", "parent_experiment", "analysis_point", "returned_builds")
TEXT_FIELDS = ("title", "abstract")
STATS = ("count", "mean", "median", "minimum", "maximum")


def ranking_metrics(scored, *, brier: bool = False) -> dict:
    """Pairwise AUROC and noninterpolated AP with tied scores grouped."""
    observations = list(scored)
    positive = [score for score, label in observations if label]
    negative = [score for score, label in observations if not label]
    auc, ap = None, None
    if positive and negative:
        wins = sum(2 * (pos > neg) + (pos == neg) for pos in positive for neg in negative)
        auc = wins / (2 * len(positive) * len(negative))
        groups = Counter(observations)
        seen_positive, seen = 0, 0
        ap = 0.0
        for score in sorted({score for score, _ in groups}, reverse=True):
            added_positive = groups[score, True]
            seen_positive += added_positive
            seen += added_positive + groups[score, False]
            ap += (added_positive / len(positive)) * (seen_positive / seen)
    loss = mean((score - int(label)) ** 2 for score, label in observations) if brier and observations else None
    return {"N_positive": len(positive), "N_negative": len(negative), "AUROC": auc,
            "average_precision": ap, "Brier": loss}


def confusion(rows) -> policy.Confusion:
    counts = Counter(row["confusion_category"] for row in rows)
    uk_pos = sum(row["confusion_category"] == policy.UK and row["reference_decision"] == screening.INCLUDE for row in rows)
    return policy.Confusion(counts["TP"], counts["TN"], counts["FP"], counts["FN"], uk_pos, counts[policy.UK] - uk_pos)


def returned_builds(report: reports.Report) -> set:
    return {row["model_returned"] for row in report.articles if row["evaluation_status"] == "evaluated"}


def compatible_builds(first: reports.Report, second: reports.Report) -> bool:
    left, right = returned_builds(first), returned_builds(second)
    return left == right and len(left) == 1 and bool(next(iter(left)))


def pool_confusion(first: reports.Report, second: reports.Report) -> policy.Confusion:
    fields = ("dataset", "backend", "model", "primitive", "choice_options", "prompt", "prompt_sha256",
              "reference_source", *reports.POLICY_FIELDS)
    if any(first.summary[field] != second.summary[field] for field in fields) or not compatible_builds(first, second):
        raise ValueError("The pooled reports have incompatible configurations, evaluation policies, or returned builds.")
    rows = first.articles + second.articles
    if (len({row["article_id"] for row in rows}) != len(rows)
            or any(row["evaluation_status"] != "evaluated" for row in rows)):
        raise ValueError("Pooling requires distinct articles and complete evaluations.")
    return confusion(rows)


def distribution(values) -> dict:
    data = list(values)
    return dict(zip(STATS, (len(data), mean(data), median(data), min(data), max(data)))) if data else dict.fromkeys(STATS) | {"count": 0}


def _point_thresholds(points: dict, parent: str) -> dict:
    selected = frozen_threshold(points, parent)
    special = {"frozen": selected} if selected is not None else {}
    return {"native": None, **special, **{f"tau-{value}": Decimal(value) for value in DESCRIPTIVE}}


def _ranking(rows: list[dict], options: int) -> list[dict]:
    def get(row, field):
        return Decimal(row[f"probability_{field}"])

    scores = {"P(INCLUDE)": lambda row: get(row, "include")}
    if options == 4:
        scores.update({
            "P(INCLUDE)+P(MAYBE_INCLUDE)": lambda row: get(row, "include") + get(row, "maybe_include"),
            "P(INCLUDE)-P(EXCLUDE)": lambda row: get(row, "include") - get(row, "exclude"),
            "1-P(EXCLUDE)": lambda row: 1 - get(row, "exclude"),
        })
    result = [{"score": label, "positive_class": "INCLUDE",
               **ranking_metrics(((score(row), row["reference_decision"] == "INCLUDE") for row in rows),
                                 brier=options == 2)} for label, score in scores.items()]
    exclude = ranking_metrics((get(row, "exclude"), row["reference_decision"] == "EXCLUDE")
                              for row in rows if row["native_choice"] == "EXCLUDE")
    result.append({"score": "P(EXCLUDE) among native EXCLUDE", "positive_class": "TN",
                   **exclude, "average_precision": None})
    return result


def _context(report: reports.Report, sample: str, parent: str, point: str) -> dict:
    return {"sample": sample, "parent_experiment": parent, "analysis_point": point,
            "returned_builds": "|".join(sorted(build or "unreported" for build in returned_builds(report)))}


def _effect(parent, point, left: reports.Report, right: reports.Report) -> dict:
    result = {"parent_experiment": parent, "analysis_point": point,
              "D1_experiment": left.summary["experiment_id"], "D2_experiment": right.summary["experiment_id"],
              "D1_sample_id": left.summary["sample_id"], "D2_sample_id": right.summary["sample_id"],
              "prompt_sha256": right.summary["prompt_sha256"], "backend": right.summary["backend"],
              "D1_references_sha256": left.summary["references_sha256"], "D2_references_sha256": right.summary["references_sha256"],
              "D1_returned_builds": _context(left, "D1", parent, point)["returned_builds"],
              "D2_returned_builds": _context(right, "D2", parent, point)["returned_builds"],
              "common_returned_build": compatible_builds(left, right),
              **{field: right.summary[field] for field in reports.POLICY_FIELDS}}
    for field in METRICS:
        a, b = left.summary[field], right.summary[field]
        result.update({f"D1_{field}": a, f"D2_{field}": b, f"D2_minus_D1_{field}": b - a if None not in (a, b) else None})
    return result


def _paired(tables: dict, d2: dict) -> None:
    paired, matrices, transitions, disagreements, probability_differences, changes = [], [], [], [], [], []
    delta_fields = tuple(f"delta_{field}" for field in reports.PROBABILITY_FIELDS)
    for parent, variant in CONTRASTS:
        for point in ("native", *[f"tau-{value}" for value in DESCRIPTIVE]):
            before, after = (d2[name, point] for name in (parent, variant))
            if not compatible_builds(before, after):
                print(f"{parent}/{variant} {point} omitted due to incompatible D2 builds.")
                continue
            result = reports.compare(before, after, prompt_comparison=True)
            context = {"analysis_point": point, "sample_id": after.summary["sample_id"]}
            titles = {row["article_id"]: {field: row[field] for field in TEXT_FIELDS} for row in after.articles}
            counts = Counter()
            for row in result.articles:
                deltas = {}
                for field in reports.PROBABILITY_FIELDS:
                    left, right = row.get("first_" + field), row.get("second_" + field)
                    if left is not None and right is not None:
                        deltas[f"delta_{field}"] = Decimal(right) - Decimal(left)
                pair = {**context, **row, **deltas}
                paired.append(pair)
                if row["screening_agreement"] is False:
                    disagreements.append({**pair, **titles[row["article_id"]]})
                counts[row["reference_decision"], row["first_confusion_category"], row["second_confusion_category"]] += 1
            key = {"first_experiment_id": before.summary["experiment_id"], "second_experiment_id": after.summary["experiment_id"],
                   **context, "references_sha256": after.summary["references_sha256"],
                   "first_prompt_sha256": before.summary["prompt_sha256"], "second_prompt_sha256": after.summary["prompt_sha256"],
                   "backend": after.summary["backend"], "returned_build": next(iter(returned_builds(after))),
                   **{field: after.summary[field] for field in reports.POLICY_FIELDS}}
            transitions.extend({**key, "reference_decision": ref, "first_confusion_category": a,
                                "second_confusion_category": b, "count": n} for (ref, a, b), n in sorted(counts.items()))
            matrices.extend({**context, **row} for row in result.transitions)
            if point == "native":
                native_pairs = paired[-len(result.articles):]
                for ref in ("INCLUDE", "EXCLUDE"):
                    for field in delta_fields:
                        values = [row[field] for row in native_pairs if row["reference_decision"] == ref and field in row]
                        if values:
                            probability_differences.append({**key, "reference_decision": ref, "field": field,
                                                            **distribution(values)})
    for parent in PARENTS:
        frozen = d2.get((parent, "frozen"))
        if frozen:
            original = {row["article_id"]: row for row in d2[parent, "native"].articles}
            changes.extend({**row, "native_screening_decision": original[row["article_id"]]["screening_decision"],
                            "native_confusion_category": original[row["article_id"]]["confusion_category"]}
                           for row in frozen.articles
                           if row["screening_decision"] != original[row["article_id"]]["screening_decision"])
    pair_columns = ("analysis_point", "sample_id", *reports.PAIRED_FIELDS, *delta_fields)
    tables.update({
        "paired-D2.csv": (pair_columns, paired),
        "screening-transitions-D2.csv": (("analysis_point", "sample_id", *reports.TRANSITION_FIELDS), matrices),
        "confusion-transitions-D2.csv": (("first_experiment_id", "second_experiment_id", "analysis_point", "sample_id",
            "references_sha256", "first_prompt_sha256", "second_prompt_sha256", "backend", "returned_build",
            *reports.POLICY_FIELDS, "reference_decision", "first_confusion_category", "second_confusion_category", "count"), transitions),
        "disagreements-D2.csv": ((*pair_columns, *TEXT_FIELDS), disagreements),
        "frozen-decision-changes-D2.csv": ((*reports.ARTICLE_FIELDS, *TEXT_FIELDS,
                                          "native_screening_decision", "native_confusion_category"), changes),
        "paired-probability-diagnostics.csv": (tuple(probability_differences[0]) if probability_differences else
                                                ("first_experiment_id", "second_experiment_id", "reference_decision", "field", *STATS),
                                                probability_differences),
    })


def _directional(d2: dict) -> list[dict]:
    rows = []
    for binary, four_way in DIRECTION_PAIRS:
        left, right = (d2[name, "native"] for name in (binary, four_way))
        lookup = {row["article_id"]: row for row in right.articles}
        for row in left.articles:
            other = lookup[row["article_id"]]
            native = other["native_choice"]
            direction = "INCLUDE" if native in ("INCLUDE", "MAYBE_INCLUDE") else "EXCLUDE"
            rows.append(dict(binary_experiment=row["experiment_id"], four_way_experiment=other["experiment_id"],
                             article_id=row["article_id"], sample_id=row["sample_id"], reference_decision=row["reference_decision"],
                             binary_decision=row["binary_decision"], four_way_native_choice=native,
                             four_way_direction=direction + "_DIRECTION", agrees=row["binary_decision"] == direction,
                             common_returned_build=compatible_builds(left, right), backend=row["backend"],
                             binary_prompt_sha256=left.summary["prompt_sha256"], four_way_prompt_sha256=right.summary["prompt_sha256"],
                             references_sha256=row["references_sha256"]))
    return rows


def _execution(db, preflight, configurations, timings, articles) -> list[dict]:
    records = []
    for name, plan in preflight["plans"].items():
        config = configurations[plan["parent_experiment"]]
        attempts = db.execute("SELECT * FROM jev_attempts WHERE experiment_id=?", (name,)).fetchall()
        accepted = experiments.selected_attempts(db, name)
        if (accepted.keys() != plan["request_sha256"].keys()
                or any(row["status"] != "ok" or digest(row["request_json"]) != plan["request_sha256"][key]
                       for key, row in accepted.items())):
            raise ValueError(f"{name} needs 30 accepted predictions matching the frozen requests.")
        if any(not row["response_id"] or row["response_id"].startswith("mock-")
               or row["http_status"] != 200 for row in accepted.values()):
            raise ValueError(f"{name} lacks live successful response evidence.")
        for key, row in accepted.items():
            verify_request(row["request_json"], articles[key], config["inference_configuration_sha256"])
        usage = {"experiment_id": name, "parent_experiment": plan["parent_experiment"], "backend": "openrouter",
                 "requested_model": config["parent_config"]["model"], "prompt_sha256": config["prompt_sha256"],
                 "references_sha256": preflight["reference_sha256"], "sample": "D2",
                 "experiment_input_sha256": plan["experiment_input_sha256"],
                 "attempts": len(attempts), "accepted": len(accepted),
                 "failed_attempts": sum(row["status"] == "error" for row in attempts),
                 "retries": sum(row["attempt"] > 1 for row in attempts),
                 "returned_builds": "|".join(sorted({row["model_returned"] or "unreported" for row in accepted.values()})),
                 "same_build_as_D1": all(row["model_returned"] == config["expected_returned_build"] for row in accepted.values()),
                 "wall_seconds": sum(timings[name]) if timings[name] else None}
        usage.update({f"http_latency_ms_{field}": value for field, value in
                      distribution(row["latency_ms"] for row in accepted.values() if row["latency_ms"] is not None).items()})
        for field in ("input_tokens", "output_tokens", "cost_usd"):
            values = [Decimal(row[field]) for row in attempts if row[field] is not None]
            usage.update({field: sum(values) if values else None, field + "_reported_attempts": len(values)})
        records.append(usage)
    return records


def report_validation(database: Path, output: Path) -> None:
    configs, points, hashes = manifests(output)
    preflight = json.loads((output / "preflight.json").read_bytes())
    if hashes != preflight["manifests_sha256"]:
        raise ValueError("Frozen manifests have changed since preflight.")
    timings = {frozen["validation_experiment"]: [] for frozen in configs.values()}
    timing_file = output / "execution.jsonl"
    if timing_file.exists():
        for line in timing_file.read_text(encoding="utf-8").splitlines():
            entry = json.loads(line)
            timings[entry["experiment_id"]].append(entry["wall_seconds"])
    d1, d2, results = {}, {}, []
    with store.open_database(database, writable=False) as db:
        db.execute("BEGIN")
        metadata, articles, _ = verify_sample(db)
        if metadata["sample_sha256"] != preflight["sample_sha256"]:
            raise ValueError("D2 sample changed after preflight.")
        for parent, frozen in configs.items():
            child = frozen["validation_experiment"]
            for point, threshold in _point_thresholds(points, parent).items():
                left = reports.evaluate(db, parent, threshold)
                right = reports.evaluate(db, child, threshold, include_text=True, include_requests=True)
                reports._require_complete([left, right])
                verify_d1(left, frozen, points[parent])
                if (right.summary["prompt_sha256"] != frozen["prompt_sha256"]
                        or right.summary["references_sha256"] != preflight["reference_sha256"]
                        or right.summary["experiment_input_sha256"] != preflight["plans"][child]["experiment_input_sha256"]):
                    raise ValueError(f"Frozen prompt, references, or planned input changed for {child}.")
                if point == "frozen" and ({key: left.summary[key] for key in reports.CONFUSION_FIELDS}
                        != points[parent]["D1_confusion_counts"] or left.summary["workload"] != points[parent]["D1_workload"]):
                    raise ValueError(f"Frozen operating point differs from D1 evidence for {parent}.")
                d1[parent, point], d2[parent, point] = left, right
                results.extend((_context(report, label, parent, point), report)
                               for label, report in (("D1", left), ("D2", right)))
        execution = _execution(db, preflight, configs, timings, articles)
    summary, native, confidence, rankings, probabilities, errors = [], [], [], [], [], []
    diagnostic_fields = (*CONTEXT, "sample_id", "prompt_sha256", *reports.DIAGNOSTIC_CONTEXT)
    for context, report in results:
        summary.append({**context, **report.summary})
        detail_context = {**context, **{field: report.summary[field] for field in ("sample_id", "prompt_sha256", *reports.DIAGNOSTIC_CONTEXT)}}
        categories, groups = reports._diagnostics([report])
        confidence.extend({**detail_context, **row} for row in groups)
        if context["analysis_point"] == "native":
            native.extend({**detail_context, **row} for row in categories)
            rankings.extend({**detail_context, **row} for row in _ranking(report.articles, report.summary["choice_options"]))
            for ref in ("INCLUDE", "EXCLUDE"):
                group = [row for row in report.articles if row["reference_decision"] == ref]
                for field in (*reports.PROBABILITY_FIELDS, "derived_confidence"):
                    values = [Decimal(row[field]) for row in group if row[field] is not None]
                    if values:
                        probabilities.append({**detail_context, "reference_decision": ref, "field": field, **distribution(values)})
        if context["sample"] == "D2":
            errors.extend({**context, "prompt_sha256": report.summary["prompt_sha256"], **row}
                          for row in report.articles if row["confusion_category"] in ("FP", "FN"))
    effects, pooled = [], []
    for (parent, point), left in d1.items():
        right = d2[parent, point]
        effects.append(_effect(parent, point, left, right))
        if compatible_builds(left, right):
            matrix = pool_confusion(left, right)
            pooled.append({"sample": "D1+D2", "evidence": "development plus preliminary validation",
                           "parent_experiment": parent, "analysis_point": point, "prompt_sha256": right.summary["prompt_sha256"],
                           "D1_references_sha256": left.summary["references_sha256"], "D2_references_sha256": right.summary["references_sha256"],
                           "returned_build": next(iter(returned_builds(left))), "backend": right.summary["backend"],
                           **{field: right.summary[field] for field in reports.POLICY_FIELDS}, **matrix.counts(), **policy.metrics(matrix)})
    directional = _directional(d2)
    keep = (*CONTEXT, "sample_id", "experiment_id", "backend", "prompt_sha256", "references_sha256", *reports.POLICY_FIELDS,
            "FN", "retention_recall", "workload", "coverage", "negative_exclusion_rate", "workload_reduction", "is_frozen_cutoff")
    tables = {
        "execution-summary.csv": (tuple(execution[0]), execution),
        "summary-D1-D2.csv": ((*CONTEXT, *reports.SUMMARY_FIELDS), summary),
        "D2-minus-D1.csv": (tuple(effects[0]), effects),
        "frozen-operating-points.csv": (tuple(effects[0]), [row for row in effects if row["analysis_point"] == "frozen"]),
        "retention-workload.csv": (keep, [{**row, "is_frozen_cutoff": row["analysis_point"] == "frozen"} for row in summary]),
        "pooled-D1-D2.csv": (tuple(pooled[0]) if pooled else ("sample", "evidence"), pooled),
        "native-categories-D1-D2.csv": (diagnostic_fields + reports.NATIVE_CATEGORY_FIELDS[len(reports.DIAGNOSTIC_CONTEXT):], native),
        "confidence-diagnostics.csv": (diagnostic_fields + reports.CONFIDENCE_FIELDS[len(reports.DIAGNOSTIC_CONTEXT):], confidence),
        "probability-diagnostics.csv": ((*diagnostic_fields, "reference_decision", "field", *STATS), probabilities),
        "ranking-diagnostics.csv": ((*diagnostic_fields, "score", "positive_class", "N_positive", "N_negative",
                                     "AUROC", "average_precision", "Brier"), rankings),
        "misclassified-D2.csv": ((*CONTEXT, "prompt_sha256", *reports.ARTICLE_FIELDS, *TEXT_FIELDS), errors),
        "predictions-D2.csv": (("prompt_sha256", *reports.ARTICLE_FIELDS),
                               [{"prompt_sha256": configs[parent]["prompt_sha256"], **row}
                                for parent in PARENTS for row in d2[parent, "native"].articles]),
        "directional-agreement-D2.csv": (tuple(directional[0]), directional),
    }
    _paired(tables, d2)
    files = {output / name: b"\xef\xbb\xbf" + csv_bytes(columns, ([row.get(field) for field in columns] for row in rows))
             for name, (columns, rows) in tables.items()}
    with new_artifacts(files):
        pass
    for row in execution:
        print(f"{row['experiment_id']}  {row['accepted']} accepted  common build with D1 {row['same_build_as_D1']}")
