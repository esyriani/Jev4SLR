"""Tables and exact matching for the offline consensus benchmark."""

from collections import defaultdict
from dataclasses import fields
from fractions import Fraction
from itertools import product
from math import prod
from statistics import mean, median, quantiles

from jev_screening import evaluation
from jev_screening.consensus import frontier


CONFIGS = ("GPT-COT", "GPT-SELECTION", "GPT-Consensus", "Jev-Binary", "Jev-FourWay", "Jev-Consensus")
ANALYTICAL = ("GPT-Independence", "Jev-Independence")
COUNT_FIELDS = tuple(evaluation.Confusion().counts())
METRIC_FIELDS = tuple(evaluation.metrics(evaluation.Confusion()))
MATRIX_FIELDS = tuple(f.name for f in fields(evaluation.Confusion))


def matrix_values(matrix):
    return matrix.counts() | evaluation.metrics(matrix)


def exact_counts(matrix):
    return {f"{field}_exact": str(value) for field, value in matrix.counts().items()}


def bounds(records):
    """Keep only values common to every scenario, alongside feasible ranges."""
    low, high, defined = {}, {}, defaultdict(int)
    count = 0
    for record in records:
        count += 1
        for key, value in record.items():
            defined[key] += value is not None
            if value is not None:
                low[key] = min(low.get(key, value), value)
                high[key] = max(high.get(key, value), value)
    return {name: output for key, count_defined in defined.items() for name, output in (
        (key, low.get(key) if count_defined == count and low[key] == high[key] else None),
        (f"{key}_min", low.get(key)), (f"{key}_max", high.get(key)), (f"{key}_defined_cases", count_defined),
    )}


def matrix_key(matrix):
    return tuple(getattr(matrix, field) for field in MATRIX_FIELDS)


def pooled_values(groups, *, max_combinations=500_000):
    """Enumerate achievable pooled matrices, capping secondary combinatorial studies explicitly."""
    groups = [tuple(dict.fromkeys(map(matrix_key, group))) for group in groups]
    combinations = prod(map(len, groups))
    combined = {(0,) * len(MATRIX_FIELDS)}
    for group in sorted(groups, key=len):
        if len(combined) * len(group) > max_combinations:
            return combinations, None
        combined = {tuple(a + b for a, b in zip(first, second)) for first, second in product(combined, group)}
    return len(combined), bounds(matrix_values(evaluation.Confusion(*counts)) for counts in combined)


def review_statistics(review_bounds, metric):
    low = [review.get(f"{metric}_min") for review in review_bounds]
    high = [review.get(f"{metric}_max") for review in review_bounds]
    full = sum(review.get(f"{metric}_defined_cases") == review["scenarios"] for review in review_bounds)
    any_defined = sum(value is not None for value in low)
    stats = {"reviews_with_all_cases_defined": full, "reviews_with_any_case_defined": any_defined}
    if any_defined != len(review_bounds):
        return stats
    q1_low, _, q3_low = quantiles(low, n=4, method="inclusive") if len(low) > 1 else low * 3
    q1_high, _, q3_high = quantiles(high, n=4, method="inclusive") if len(high) > 1 else high * 3
    for label, a, b in (("macro_mean", mean(low), mean(high)), ("median", median(low), median(high)),
                        ("Q1", q1_low, q1_high), ("Q3", q3_low, q3_high),
                        ("IQR", max(0, q3_low - q1_high), q3_high - q1_low)):
        stats.update({label: a if a == b and full == len(low) else None,
                      f"{label}_min": a, f"{label}_max": b})
    return stats


def aggregates(review_results):
    main, summaries = [], []
    for population, datasets in (("all_reviews", tuple(review_results)),
                                 ("without_TRUSTSE", tuple(d for d in review_results if d != "TRUSTSE"))):
        if not datasets:
            continue
        for config in (*CONFIGS, *ANALYTICAL):
            groups = [review_results[d][config] for d in datasets]
            context = {"population": population, "configuration": config, "reviews": len(datasets),
                       "basis": "analytical_independence" if config in ANALYTICAL else "observed"}
            cases, pooled = pooled_values(groups)
            main.append(context | {"pooled_matrices": cases, "sensitivity_status": "complete" if pooled is not None
                                   else "case_limit_exceeded"} | (pooled or {}))
            by_review = [bounds(matrix_values(m) for m in group) | {"scenarios": len(group)} for group in groups]
            for metric in (*COUNT_FIELDS, *METRIC_FIELDS):
                summaries.append(context | {"metric": metric} | review_statistics(by_review, metric) |
                                 {f"micro{suffix}": (pooled or {}).get(f"{metric}{suffix}")
                                  for suffix in ("", "_min", "_max", "_defined_cases")})
    return main, summaries


def operating_rows(dataset, curves):
    rows = []
    for config, points in curves.items():
        efficient = frontier(points)
        for point in points:
            gates = [(str(t) if t is not None else "off") for t in point.thresholds]
            m = point.matrix
            rows.append({"dataset": dataset, "configuration": config, "basis": "retrospective",
                         "left_threshold_exact": gates[0], "right_threshold_exact": gates[1] if len(gates) == 2 else None,
                         "pareto": (point.exclusions, m.fn) in efficient, "exclusions": point.exclusions,
                         "work_saved_exact": str(Fraction(point.exclusions, m.evaluated)),
                         "evidence_loss_exact": str(Fraction(m.fn, m.positives)) if m.positives else None,
                         **matrix_values(m)})
    return rows


def matched_rows(dataset, curves, matrices):
    """Compare Jev frontiers at zero and historical FN budgets and at matched Work Saved."""
    rows = []
    historical = ("GPT-COT", "GPT-SELECTION", "GPT-Consensus", "GPT-Independence")
    for config, points in curves.items():
        efficient = sorted(frontier(points))
        total = points[0].matrix.evaluated
        positive = points[0].matrix.positives
        targets = {name: {(m.fn, m.tn + m.fn, m.positives) for m in matrices[name]} for name in historical}
        targets["zero_FN"] = {(0, 0, positive)}
        other = [item for item in curves if item != config]
        for name in other:
            targets[f"{name}_retrospective"] = {(fn, x, positive) for x, fn in frontier(curves[name])}
            m = matrices[name][0]
            targets[f"{name}_frozen"] = {(m.fn, m.tn + m.fn, positive)}
        for name, cases in targets.items():
            for target_fn, target_x, target_positive in sorted(cases):
                best_x, best_fn = max(((x, fn) for x, fn in efficient if fn <= target_fn),
                                      key=lambda item: (item[0], -item[1]))
                matched = min(((x, fn) for x, fn in efficient if x >= target_x), default=None,
                              key=lambda item: (item[1], -item[0]))
                reached_x, reaching_fn = matched if matched else (None, None)
                reaching_loss = Fraction(reaching_fn, positive) if matched and positive else None
                target_loss = Fraction(target_fn, target_positive) if target_positive else None
                rows.append({
                    "dataset": dataset, "configuration": config, "target": name,
                    "target_FN": target_fn, "target_N_positive": target_positive,
                    "target_exclusions": target_x, "target_work_saved": Fraction(target_x, total),
                    "target_evidence_loss": target_loss,
                    "max_exclusions_at_FN_budget": best_x, "max_work_saved_at_FN_budget": Fraction(best_x, total),
                    "FN_at_max_work_saved": best_fn, "matched_work_saved": Fraction(reached_x, total) if matched else None,
                    "min_FN_at_matched_work_saved": reaching_fn, "min_evidence_loss_at_matched_work_saved": reaching_loss,
                    "dominates_on_counts": bool(matched and reaching_fn <= target_fn and
                                                (reaching_fn < target_fn or reached_x > target_x)),
                    "dominates_on_rates": bool(matched and reaching_loss is not None and target_loss is not None and
                                               reaching_loss <= target_loss and
                                               (reaching_loss < target_loss or reached_x > target_x)),
                })
    return rows


def envelope_comparison(dataset, curves):
    """Compare the paired frontier with the envelope of the two single-arm frontiers."""
    fronts = {name: frontier(points) for name, points in curves.items()}
    paired = fronts["Jev-Consensus"]
    singles = fronts["Jev-Binary"] | fronts["Jev-FourWay"]
    n = curves["Jev-Consensus"][0].matrix.evaluated
    for budget in sorted({fn for _, fn in paired | singles}):
        combined = max(x for x, fn in paired if fn <= budget)
        single = max(x for x, fn in singles if fn <= budget)
        yield {"dataset": dataset, "FN_budget": budget, "consensus_max_exclusions": combined,
               "best_single_max_exclusions": single, "consensus_max_work_saved": Fraction(combined, n),
               "best_single_max_work_saved": Fraction(single, n), "extra_exclusions_with_consensus": combined - single}


def matched_sensitivity(rows):
    """Summarize whether comparisons against historical points survive every label split."""
    groups = defaultdict(list)
    for row in rows:
        if row["target"].startswith("GPT-"):
            groups[row["dataset"], row["configuration"], row["target"]].append(row)
    for (dataset, config, target), group in groups.items():
        yield {"dataset": dataset, "configuration": config, "target": target, "scenarios": len(group),
               "dominance_robust_on_rates": all(row["dominates_on_rates"] for row in group),
               "dominance_possible_on_rates": any(row["dominates_on_rates"] for row in group),
               **bounds({key: row[key] for key in ("target_FN", "target_work_saved", "target_evidence_loss",
                                                  "max_work_saved_at_FN_budget", "min_evidence_loss_at_matched_work_saved",
                                                  "min_FN_at_matched_work_saved")} for row in group)}
