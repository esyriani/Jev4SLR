"""Reporting procedures shared by repeated inference and concurrency studies."""

import json
from collections import Counter, defaultdict
from collections.abc import Iterable
from decimal import Decimal
from itertools import combinations, product

from . import evaluation as policy, screening
from .stability import (CONFIDENCES, decision_stability, distribution_stability, numeric_summary,
                        numeric_variation, operational_stability, policy_agreement)

REFS = (screening.INCLUDE, screening.EXCLUDE)
UNREPORTED = "unreported"


def complete_rows(rows: Iterable[dict]) -> list[dict]:
    return [row for row in rows if row["evaluation_status"] == "evaluated"]


def returned_build(row) -> str:
    return row["model_returned"] or UNREPORTED


def average_field(rows, field):
    values = (row.get(field) for row in rows)
    return numeric_summary(int(value) if isinstance(value, bool) else value for value in values)["mean"]


def cache_usage(attempt):
    if not attempt or not attempt["response_json"]:
        return {}
    body = json.loads(attempt["response_json"])
    if not isinstance(body, dict) or not isinstance(usage := body.get("usage"), dict):
        return {}
    details = {"usage": usage, "usage.input_tokens_details": usage.get("input_tokens_details"),
               "usage.prompt_tokens_details": usage.get("prompt_tokens_details")}
    keys = ("cached_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "cache_write_tokens", "cache_discount")
    return {f"{location}.{key}": item[key] for location, item in details.items() if isinstance(item, dict)
            for key in keys if type(item.get(key)) in (int, float)}


def attempt_evidence(attempt, event):
    headers = event.get("cache_headers", {})
    usage = cache_usage(attempt)
    return {"attempt_timestamp_utc": attempt["timestamp_utc"] if attempt else None,
            "response_observed_utc": event.get("observed_utc"),
            "provider": attempt["provider"] if attempt else None,
            "cache_headers": json.dumps(headers, sort_keys=True) if headers else None,
            "cache_token_usage": json.dumps(usage, sort_keys=True) if usage else None,
            "response_cache_status": headers.get("x-openrouter-cache-status")}

def build_cohorts(native: dict, repetitions: tuple[str, ...]) -> list[tuple[str, tuple[str, ...]]]:
    by_build = defaultdict(set)
    for name, rows in native.items():
        for row in complete_rows(rows.values()):
            by_build[returned_build(row)].add(name)
    if not by_build:
        return [(UNREPORTED, repetitions)]
    if len(by_build) == 1:
        return [(next(iter(by_build)), repetitions)]
    return [(build, tuple(name for name in repetitions if name in members)) for build, members in sorted(by_build.items())]


def repeated_article_rows(data: dict, names: Iterable[str], key: str, build: str) -> list[dict]:
    return [data[name][key] for name in names if data[name][key]["evaluation_status"] == "evaluated"
            and returned_build(data[name][key]) == build]


def probability_fields(options: int) -> tuple[str, ...]:
    return tuple(f"probability_{value.lower()}" for value in screening.choice_criteria(options))


def numeric_value(row: dict, field: str) -> Decimal | None:
    return Decimal(row[field]) if row.get(field) is not None else None


def reference_subset(rows, label):
    return rows if label == "all" else [row for row in rows if row["reference_decision"] == label]


def add_native_diagnostics(tables, context, native, original, names, options, *, policy_screening=False, repeat_columns: int | None = None):
    fields = probability_fields(options)
    decisions, divergences, numeric, association = [], [], [], []
    for key, history in original.items():
        rows = repeated_article_rows(native, names, key, context["returned_build"])
        choices = [row["native_choice"] for row in rows]
        complete = context["returned_build"] != UNREPORTED and len(rows) == len(names) and len(names) >= 2
        details = {**context, "level": "article", "article_id": key, "ordinal": history["ordinal"], "complete": complete,
                   "request_sha256": history["request_sha256"], "reference_decision": history["reference_decision"],
                   "observed": len(rows)}
        decision = decision_stability(choices, options)
        if policy_screening:
            decision.update(policy_agreement(rows))
        choices_by_repeat = {row["repetition"]: row["native_choice"] for row in rows}
        per_repeat = {f"native_{i:02}": choices_by_repeat.get(i) for i in range(1, (repeat_columns or len(names)) + 1)}
        decisions.append({**details, **decision, **per_repeat})
        js = distribution_stability([tuple(numeric_value(row, field) for field in fields) for row in rows])
        divergences.append({**details, **js})
        for field in (*fields, *CONFIDENCES):
            numeric.append({**details, "value": field, **numeric_variation(numeric_value(row, field) for row in rows)})
        if complete:
            association.append({**details, "native_changed": not decision["unanimous"],
                                "any_native_maybe": any(value.startswith("MAYBE_") for value in choices),
                                "any_definite_reference_disagreement": any(value in REFS and value != history["reference_decision"] for value in choices),
                                "mean_derived_confidence": average_field(rows, "derived_confidence"),
                                "derived_confidence_range": numeric[-1]["range"], **js})

    tables["decision-stability"].extend(decisions)
    tables["distribution-stability"].extend(divergences)
    for row in numeric:
        tables["confidence-stability" if row["value"] in CONFIDENCES else "probability-stability"].append(row)
    for label in ("all", *REFS):
        for table, rows, metrics in (("decision-stability", decisions, ("unanimous", "pairwise_agreement", "modal_frequency",
                                                                      "normalized_entropy", "directional_agreement", "screening_agreement")),
                                     ("distribution-stability", divergences, ("identical_distribution", "mean_pairwise_jsd",
                                                                              "argmax_set_changed", "argmax_tied"))):
            expected = reference_subset(rows, label)
            complete = [row for row in expected if row["complete"]]
            if table == "decision-stability" and policy_screening:
                metrics += ("native_agreement", "operational_agreement")
            stats = {field: average_field(complete, field) for field in metrics}
            if table == "decision-stability":
                histogram = Counter(row["distinct_categories"] for row in complete)
                stats.update({f"articles_with_{n}_categories": histogram[n] for n in range(1, options + 1)})
            else:
                stats["max_pairwise_jsd"] = max((row["max_pairwise_jsd"] for row in complete), default=None)
            tables[table].append({**context, "level": "summary", "reference_decision": label,
                                  "articles_expected": len(expected), "articles_complete": len(complete), **stats})
        for field in (*fields, *CONFIDENCES):
            rows = [row for row in reference_subset(numeric, label) if row["value"] == field and row["complete"]]
            tables["confidence-stability" if field in CONFIDENCES else "probability-stability"].append(
                {**context, "level": "summary", "reference_decision": label, "value": field, "articles_complete": len(rows),
                 **{f"mean_article_{stat}": average_field(rows, stat) for stat in ("mean", "sample_stddev", "range", "max_pairwise_absolute_difference")},
                 "articles_with_all_measurements": sum(row["defined"] == len(names) for row in rows),
                 "minimum": min((row["minimum"] for row in rows if row["minimum"] is not None), default=None),
                 "maximum": max((row["maximum"] for row in rows if row["maximum"] is not None), default=None)})
        for feature in ("native_changed", "any_native_maybe", "any_definite_reference_disagreement"):
            for value in (False, True):
                selection = [row for row in reference_subset(association, label) if row[feature] == value]
                tables["variability-associations"].append({**context, "reference_decision": label, "feature": feature,
                                                           "feature_value": value, "articles": len(selection),
                                                           **{field: average_field(selection, field) for field in ("mean_derived_confidence",
                                                                 "derived_confidence_range", "mean_pairwise_jsd")}})

    labels = tuple(screening.choice_criteria(options))
    for first, second in combinations(names, 2):
        pairs = [(left["reference_decision"], left["native_choice"], right["native_choice"])
                 for left, right in zip(native[first].values(), native[second].values())
                 if left["evaluation_status"] == right["evaluation_status"] == "evaluated"
                 and returned_build(left) == returned_build(right) == context["returned_build"]]
        counts = Counter(pairs)
        tables["native-transitions"].extend({**context, "first_experiment": first, "second_experiment": second,
                                            "reference_decision": ref, "first_choice": old, "second_choice": new,
                                            "count": counts[ref, old, new]} for ref, old, new in product(REFS, labels, labels))


def add_operational_diagnostics(tables, context, evaluations, original, names):
    for point, data in evaluations.items():
        entries = []
        policy_context = {**context, "confidence_threshold": point,
                          "evaluation_policy": "binary" if context["choice_options"] == 2 else "confidence_categorical"}
        for key, historical in original.items():
            rows = repeated_article_rows(data, names, key, context["returned_build"])
            stats = operational_stability(rows, len(names))
            if context["returned_build"] == UNREPORTED:
                stats.update(complete=False, always_retained=None, always_excluded=None)
            entries.append({**policy_context, "level": "article", "article_id": key, "ordinal": historical["ordinal"],
                            "reference_decision": historical["reference_decision"], "request_sha256": historical["request_sha256"], **stats})
            screening_change = len({r["screening_decision"] for r in rows}) > 1
            if stats["native_category_changes"] or screening_change:
                tables["unstable-articles"].extend({**entries[-1], **r, "title": historical["title"], "abstract": historical["abstract"]}
                                                   for r in rows)
        tables["prefiltering-stability"].extend(entries)
        complete = [r for r in entries if r["complete"]]
        total = len(complete)
        any_excluded = lambda label: sum(row["EXCLUDE"] > 0 for row in reference_subset(complete, label))
        every_excluded = lambda label: sum(row["always_excluded"] for row in reference_subset(complete, label))
        changed = sum(row["automatic_exclusion_changes"] for row in complete)
        tables["prefiltering-stability"].append({**policy_context, "level": "summary", "articles_expected": len(entries),
                "articles_complete": total, "screening_agreement": average_field(complete, "screening_agreement"),
                "operational_agreement": average_field(complete, "operational_agreement"),
                "unstable_automatic_exclusions": changed if total else None,
                "unstable_automatic_exclusions_proportion": changed / total if total else None,
                "confidence_only_crossings": sum(row["confidence_only_crossing"] for row in complete) if total else None,
                "changes_with_native_variation": sum(row["changes_with_native_variation"] for row in complete) if total else None,
                "relevant_excluded_at_least_once": any_excluded(screening.INCLUDE) if total else None,
                "relevant_excluded_every_time": every_excluded(screening.INCLUDE) if total else None,
                "irrelevant_excluded_at_least_once": any_excluded(screening.EXCLUDE) if total else None,
                "irrelevant_excluded_every_time": every_excluded(screening.EXCLUDE) if total else None})

def prediction_rows(evaluation, evidence, members, context, attempts, events, repetition):
    return {r["article_id"]: {**context, **r, "repetition": repetition, "ordinal": members[r["article_id"]],
            "experiment_input_sha256": evaluation.summary["experiment_input_sha256"],
            "predictions_sha256": evaluation.summary["predictions_sha256"],
            "request_sha256": evidence["request_sha256"][r["article_id"]],
            **attempt_evidence(attempts.get(r["article_id"]), events.get((r["experiment_id"], r["article_id"], r["selected_attempt"]), {}))}
            for r in evaluation.articles}
