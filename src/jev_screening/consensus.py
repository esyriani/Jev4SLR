"""Evaluate agreement screening and its conditional-independence model offline."""

from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from itertools import product
from math import sqrt

from . import evaluation, exclusion_policy
from .screening import EXCLUDE, INCLUDE

UK = evaluation.UK
LABELS = (INCLUDE, EXCLUDE)


@dataclass(frozen=True)
class Pair:
    article_id: str
    left: str
    right: str
    reference: str | None
    reference_source: str

    @property
    def decision(self):
        return self.left if self.left == self.right else UK


def jev_pairs(references, arms):
    """Pair frozen policy rows over the entire intended cohort, including absent rows."""
    indexed = []
    for arm in arms:
        rows = {row.article.article_id: row for row in arm}
        if len(rows) != len(arm) or rows.keys() - references.keys():
            raise ValueError("Jev routing has a duplicate or unexpected article.")
        if any(row.article.reference != references[key] for key, row in rows.items()):
            raise ValueError("Jev routing and the reference snapshot disagree.")
        indexed.append(rows)
    left, right = indexed

    def decision(row):
        return row.decision if row and row.article.status == "valid" and row.decision in LABELS else UK

    if any(reference not in LABELS for reference in references.values()):
        raise ValueError("Jev consensus requires a complete reference snapshot.")
    return [Pair(key, decision(left.get(key)), decision(right.get(key)), reference, "jev_reference_snapshot")
            for key, reference in sorted(references.items())]


def confusion(counts):
    return evaluation.Confusion(counts[INCLUDE, INCLUDE], counts[EXCLUDE, EXCLUDE],
                                counts[EXCLUDE, INCLUDE], counts[INCLUDE, EXCLUDE],
                                counts[INCLUDE, UK], counts[EXCLUDE, UK])


def independence(left, right):
    """Confusion at expected counts, conditional on each reference class."""
    if (left.positives, left.negatives) != (right.positives, right.negatives):
        raise ValueError("Conditional independence requires common class totals.")
    positives, negatives = left.positives, left.negatives
    tp = Fraction(left.tp * right.tp, positives) if positives else Fraction(0)
    tn = Fraction(left.tn * right.tn, negatives) if negatives else Fraction(0)
    fp = Fraction(left.fp * right.fp, negatives) if negatives else Fraction(0)
    fn = Fraction(left.fn * right.fn, positives) if positives else Fraction(0)
    return evaluation.Confusion(tp, tn, fp, fn, positives - tp - fn, negatives - tn - fp)


def class_split(matrix, positives):
    uk_pos = positives - matrix.tp - matrix.fn
    if not 0 <= uk_pos <= matrix.uk:
        raise ValueError("Reference totals are incompatible with the recorded outcomes.")
    return evaluation.Confusion(matrix.tp, matrix.tn, matrix.fp, matrix.fn, uk_pos, matrix.uk - uk_pos)


def scenarios(pairs, singles, positives=None):
    """Enumerate feasible aggregate reference allocations, preserving the article-level gaps."""
    known = Counter((p.reference, p.left, p.right) for p in pairs if p.reference is not None)
    unknown = Counter((p.left, p.right) for p in pairs if p.reference is None)
    fixed = sum(n for (g, _, _), n in known.items() if g == INCLUDE)
    if any(matrix.evaluated != len(pairs) for matrix in singles):
        raise ValueError("The single-arm counts and paired population differ.")
    largest_definite_positive = max(matrix.tp + matrix.fn for matrix in singles)
    largest_definite_negative = max(matrix.tn + matrix.fp for matrix in singles)
    minimum = max(fixed, largest_definite_positive)
    maximum = min(fixed + sum(unknown.values()), len(pairs) - largest_definite_negative)
    if positives is not None:
        minimum, maximum = max(minimum, positives), min(maximum, positives)
    for splits in product(*(range(n + 1) for n in unknown.values())):
        total_pos = fixed + sum(splits)
        if minimum <= total_pos <= maximum:
            cells = known.copy()
            for (left, right), n_pos in zip(unknown, splits):
                cells[INCLUDE, left, right] += n_pos
                cells[EXCLUDE, left, right] += unknown[left, right] - n_pos
            result = Counter()
            for (gold, left, right), n in cells.items():
                result[gold, left if left == right else UK] += n
            yield cells, tuple(class_split(matrix, total_pos) for matrix in singles), confusion(result), dict(zip(unknown, splits))


def overlap(cells, gold):
    counts = Counter()
    for (reference, left, right), number in cells.items():
        if reference == gold:
            counts[left == EXCLUDE, right == EXCLUDE] += number
    both, left, right, neither = (counts[key] for key in ((True, True), (True, False), (False, True), (False, False)))
    n = both + left + right + neither
    expected = Fraction((both + left) * (both + right), n) if n else None
    margin_product = (both + left) * (both + right) * (left + neither) * (right + neither)
    return {
        "N": n, "both_exclude": both, "left_only": left, "right_only": right, "neither_exclude": neither,
        "union_exclude": both + left + right, "jaccard": Fraction(both, both + left + right) if both + left + right else None,
        "expected_overlap": expected, "observed_minus_expected": both - expected if expected is not None else None,
        "exclusion_indicator_phi": (both * neither - left * right) / sqrt(margin_product) if margin_product else None,
    }


@dataclass(frozen=True)
class Point:
    thresholds: tuple
    matrix: evaluation.Confusion

    @property
    def exclusions(self):
        return self.matrix.tn + self.matrix.fn


def paired_points(references, arms, score_names):
    """Sweep the Cartesian product of observed definite-EXCLUDE gates with a summed grid."""
    if not references or any(gold not in LABELS for gold in references.values()):
        raise ValueError("Paired operating points require known references.")
    raw = [tuple(exclusion_policy.route(row, row.score(score) if row.status == "valid" else None, None)
                 for row in arm) for arm, score in zip(arms, score_names)]
    pairs = jev_pairs(references, raw)
    if any(row.article.status == "valid" and row.article.decision == EXCLUDE and row.score is None
           for arm in raw for row in arm):
        raise ValueError("Paired operating points require scores for definite exclusions.")
    values = [{row.article.article_id: row.score for row in arm if row.score is not None} for arm in raw]
    axes = [sorted(set(items.values()), reverse=True) for items in values]
    indices = [{key: i for i, key in enumerate(axis, 1)} for axis in axes]
    height, width = (len(axis) + 1 for axis in axes)
    grids = {gold: [[0] * width for _ in range(height)] for gold in LABELS}
    for key in values[0].keys() & values[1].keys():
        i, j = (index[arm[key]] for index, arm in zip(indices, values))
        grids[references[key]][i][j] += 1
    for grid in grids.values():
        for i in range(1, height):
            for j in range(1, width):
                grid[i][j] += grid[i - 1][j] + grid[i][j - 1] - grid[i - 1][j - 1]
    base = confusion(Counter((p.reference, p.decision) for p in pairs))
    for i, first in enumerate([None, *axes[0]]):
        for j, second in enumerate([None, *axes[1]]):
            fn, tn = (grids[gold][i][j] for gold in LABELS)
            matrix = evaluation.Confusion(base.tp, tn, base.fp, fn, base.uk_pos - fn, base.uk_neg - tn)
            yield Point((first, second), matrix)


def frontier(points):
    """Return nondominated (exclusions, FN) outcomes with ties collapsed."""
    outcomes = sorted({(p.exclusions, p.matrix.fn) for p in points}, key=lambda t: (-t[0], t[1]))
    best_fn = float("inf")
    result = set()
    for exclusions, fn in outcomes:
        if fn < best_fn:
            result.add((exclusions, fn))
            best_fn = fn
    return result
