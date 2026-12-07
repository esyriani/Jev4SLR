"""Descriptive stability measures for repeated predictions of the same article."""

from collections import Counter
from collections.abc import Iterable
from decimal import Decimal
from itertools import combinations
from math import comb, log2
from statistics import mean, stdev

from jev_screening import evaluation as policy, screening

CONFIDENCES = ("native_confidence", "derived_confidence")
SUMMARY_STATS = ("defined", "mean", "sample_stddev", "minimum", "maximum")


def numeric_summary(values) -> dict:
    observed = [value for value in values if value is not None]
    return {"defined": len(observed), "mean": mean(observed) if observed else None,
            "sample_stddev": stdev(observed) if len(observed) >= 2 else None,
            "minimum": min(observed, default=None), "maximum": max(observed, default=None)}


def numeric_variation(values) -> dict:
    stats = numeric_summary(values)
    spread = stats["maximum"] - stats["minimum"] if stats["defined"] else None
    return {**stats, "range": spread, "max_pairwise_absolute_difference": spread if stats["defined"] >= 2 else None}


def agreement(values) -> float | None:
    counts = Counter(values)
    total = counts.total()
    return sum(comb(n, 2) for n in counts.values()) / comb(total, 2) if total >= 2 else None


def direction(value: str) -> str:
    return screening.INCLUDE if value in (screening.INCLUDE, screening.MAYBE_INCLUDE) else screening.EXCLUDE


def categorical(value: str) -> str:
    return policy.UK if value in (screening.MAYBE_INCLUDE, screening.MAYBE_EXCLUDE) else value


def policy_agreement(rows: Iterable[dict]) -> dict[str, float | None]:
    """Measure repeated observed native categories and actual evaluator decisions."""
    observed = list(rows)
    categories = [row["native_choice"] for row in observed if row.get("native_choice") in screening.FOUR_CHOICE_CRITERIA]
    decisions = [row["screening_decision"] for row in observed
                 if row.get("screening_decision") in (screening.INCLUDE, screening.EXCLUDE, policy.UK)]
    return {"native_agreement": agreement(categories), "directional_agreement": agreement(map(direction, categories)),
            "screening_agreement": agreement(decisions),
            "operational_agreement": agreement(decision == screening.EXCLUDE for decision in decisions)}


def decision_stability(choices: list[str], options: int) -> dict:
    counts = Counter(choices)
    n = len(choices)
    top = max(counts.values(), default=0)
    return {"observed": n, "distinct_categories": len(counts),
            "modal_categories": "|".join(k for k in screening.choice_criteria(options) if k in counts and counts[k] == top),
            "modal_count": top, "modal_frequency": top / n if n else None,
            "unanimous": len(counts) == 1 if n >= 2 else None, "pairwise_agreement": agreement(choices),
            "normalized_entropy": (-sum((count / n) * log2(count / n) for count in counts.values()) / log2(options)
                                   if n >= 2 else None),
            "directional_agreement": agreement(map(direction, choices)),
            "screening_agreement": agreement(map(categorical, choices))}


def distribution_stability(distributions: list[tuple[Decimal, ...]]) -> dict:
    if len(distributions) < 2:
        return dict.fromkeys(("identical_distribution", "mean_pairwise_jsd", "max_pairwise_jsd", "argmax_set_changed", "argmax_tied"))
    normalized = [tuple(float(value / sum(row)) for value in row) for row in distributions]
    divergences = []
    for left, right in combinations(normalized, 2):
        divergence = sum(0.5 * p * log2(2 * p / (p + q)) for a, b in zip(left, right)
                         for p, q in ((a, b), (b, a)) if p > 0)
        divergences.append(max(0.0, divergence))
    top = [tuple(i for i, p in enumerate(row) if p == max(row)) for row in distributions]
    return {"identical_distribution": len(set(distributions)) == 1, "mean_pairwise_jsd": mean(divergences),
            "max_pairwise_jsd": max(divergences), "argmax_set_changed": len(set(top)) > 1,
            "argmax_tied": any(len(tied) > 1 for tied in top)}


def operational_stability(rows: list[dict], expected: int) -> dict:
    decisions = [row["screening_decision"] for row in rows]
    counts = Counter(decisions)
    excluded = counts[screening.EXCLUDE]
    complete = len(rows) == expected and expected >= 2
    changes = 0 < excluded < len(rows)
    native_changed = len({row["native_choice"] for row in rows}) > 1
    crossing = (changes and not native_changed and all(row["screening_decision"] == screening.EXCLUDE
                or row["abstention_reason"] == "LOW_CONFIDENCE_EXCLUDE" for row in rows))
    return {"observed": len(rows), "complete": complete, **{label: counts[label] for label in (screening.INCLUDE, policy.UK, screening.EXCLUDE)},
            "automatic_exclusion_frequency": excluded / len(rows) if rows else None,
            "always_retained": excluded == 0 if complete else None,
            "always_excluded": excluded == expected if complete else None,
            "automatic_exclusion_changes": changes if len(rows) >= 2 else None,
            "native_category_changes": native_changed if len(rows) >= 2 else None,
            "confidence_only_crossing": crossing if len(rows) >= 2 else None,
            "changes_with_native_variation": changes and native_changed if len(rows) >= 2 else None,
            "screening_agreement": agreement(decisions),
            "operational_agreement": agreement(decision == screening.EXCLUDE for decision in decisions)}
