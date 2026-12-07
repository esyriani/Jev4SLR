"""Enumerate the observable prefiltering outcomes at exact confidence boundaries."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

from jev_screening import evaluation as policy
from .screening_analysis import confusion


@dataclass(frozen=True)
class OperatingPoint:
    threshold: Fraction | None
    matrix: policy.Confusion
    excluded: frozenset[str]
    correct_exclusions: frozenset[str]
    distinct_outcome: bool = True

    def metrics(self) -> dict:
        matrix = self.matrix
        return {"point_kind": "confidence_threshold" if self.threshold is not None else "no_prefiltering",
                "threshold_exact": str(self.threshold) if self.threshold is not None else None,
                "threshold": policy.decimal_value(self.threshold) if self.threshold is not None else None,
                "distinct_outcome": self.distinct_outcome,
                "evidence_loss_exact": str(Fraction(matrix.fn, matrix.positives)) if matrix.positives else None,
                "work_saved_exact": str(Fraction(len(self.excluded), matrix.evaluated)) if matrix.evaluated else None,
                **matrix.counts(), **policy.metrics(matrix)}


def exact_confidence(row: dict) -> Fraction:
    if row["choice_options"] == 4:
        probabilities = {label: Decimal(row[f"probability_{label}"])
                         for label in ("include", "maybe_include", "maybe_exclude", "exclude")}
        return policy.choice_confidence(probabilities)
    return Fraction(row["derived_confidence"])


def observed_points(native: list[dict]) -> list[OperatingPoint]:
    """Use the right endpoints of the constant-decision intervals, plus zero and one."""
    if not native or len({row["article_id"] for row in native}) != len(native):
        raise ValueError("Operating points require a nonempty population of unique articles.")
    if any(row["evaluation_status"] != "evaluated" for row in native):
        raise ValueError("Operating points require complete native evaluations.")
    by_confidence = defaultdict(list)
    counts = Counter()
    excluded, correct = set(), set()
    for row in native:
        value = exact_confidence(row)
        reference = row["reference_decision"]
        category = policy.classify(reference, row["screening_decision"])
        counts[category, reference] += 1
        if category != policy.UK:
            by_confidence[value].append((row["article_id"], category, reference))
        if category in ("TN", "FN"):
            excluded.add(row["article_id"])
        if category == "TN":
            correct.add(row["article_id"])
    endpoints = {Fraction(0), Fraction(1), *by_confidence}
    points = []
    previous = None
    for threshold in sorted(endpoints):
        removed = by_confidence.get(previous, ())
        for key, category, reference in removed:
            counts[category, reference] -= 1
            counts[policy.UK, reference] += 1
            excluded.discard(key)
            correct.discard(key)
        distinct = previous is None or bool(removed)
        previous = threshold
        if not distinct and threshold != 1:
            continue
        matrix = policy.Confusion(counts["TP", "INCLUDE"], counts["TN", "EXCLUDE"], counts["FP", "EXCLUDE"],
                                  counts["FN", "INCLUDE"], counts[policy.UK, "INCLUDE"], counts[policy.UK, "EXCLUDE"])
        points.append(OperatingPoint(threshold, matrix, frozenset(excluded), frozenset(correct), distinct))
    return points


def no_prefiltering(native: list[dict]) -> OperatingPoint:
    matrix = confusion([{**row, "confusion_category": policy.UK} for row in native])
    return OperatingPoint(None, matrix, frozenset(), frozenset())


def nondominated(points: list[OperatingPoint], *, include_no_prefiltering: bool = False) -> list[OperatingPoint]:
    """Find observed points with no weak improvement in both exact objectives."""
    eligible = [point for point in points if (include_no_prefiltering or point.threshold is not None)
                and point.distinct_outcome and point.matrix.positives]
    result = []
    for point in eligible:
        loss = Fraction(point.matrix.fn, point.matrix.positives)
        saved = Fraction(len(point.excluded), point.matrix.evaluated)
        if not any(Fraction(other.matrix.fn, other.matrix.positives) <= loss
                   and Fraction(len(other.excluded), other.matrix.evaluated) >= saved
                   and (Fraction(other.matrix.fn, other.matrix.positives) < loss
                        or Fraction(len(other.excluded), other.matrix.evaluated) > saved) for other in eligible):
            result.append(point)
    return result


def best_observed(points: list[OperatingPoint], permitted_fn: int) -> OperatingPoint | None:
    feasible = [point for point in points if point.threshold is not None and point.matrix.fn <= permitted_fn]
    return min(feasible, key=lambda point: (-len(point.excluded), point.matrix.fn, point.threshold), default=None)
