"""Versioned, exclusion-only routing over exact native Choice scores."""

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

from . import evaluation, screening
from .operating_points import OperatingPoint

POLICY_ID = "choice_exclusion_score_v1"
PROBABILITY = "exclusion_probability"
CONFIDENCE = "derived_confidence"
TOP_TWO = "top_two_margin"
FORMULAS = {
    2: {PROBABILITY: "p_E", CONFIDENCE: "2*p_E - 1"},
    4: {
        PROBABILITY: "p_E",
        CONFIDENCE: "(p_E - 1/4) / (3/4)",
        "inclusion_exclusion_margin": "p_E - p_I",
        TOP_TWO: "p_E - max(p_I, p_MI, p_ME)",
        "directional_margin": "(p_E + p_ME) - (p_I + p_MI)",
        "non_exclusion_margin": "p_E - (p_I + p_MI)",
    },
}


def distinct_scores(options: int) -> tuple[str, ...]:
    return tuple(name for name in FORMULAS[options] if name != CONFIDENCE)


def confidence_equivalent(exclude: Fraction, options: int) -> Fraction:
    """Transform p_E and its inclusive cutoffs on the definite EXCLUDE stratum."""
    if options not in FORMULAS:
        raise ValueError("Exclusion scores require binary or four-way Choice.")
    return (options * exclude - 1) / (options - 1)


@dataclass(frozen=True)
class Evidence:
    article_id: str
    reference: str | None
    status: str
    decision: str | None = None
    reason: str | None = None
    probabilities: tuple[Fraction, ...] = ()

    def score(self, name: str) -> Fraction | None:
        if self.decision != screening.EXCLUDE:
            return None
        options = len(self.probabilities)
        if name not in FORMULAS[options]:
            raise ValueError(f"Unsupported score {name!r} for {options}-way Choice.")
        include, exclude, *uncertain = self.probabilities
        if name == PROBABILITY:
            return exclude
        if name == CONFIDENCE:
            return confidence_equivalent(exclude, options)
        maybe_include, maybe_exclude = uncertain
        if name == "inclusion_exclusion_margin":
            return exclude - include
        if name == TOP_TWO:
            return exclude - max(include, maybe_include, maybe_exclude)
        if name == "directional_margin":
            return exclude + maybe_exclude - include - maybe_include
        return exclude - include - maybe_include


def from_prediction(row: Mapping, options: int) -> Evidence:
    """Use the established zero-cutoff decision and validate the native evidence."""
    labels = screening.choice_criteria(options)
    article_id = row["article_id"]
    if not isinstance(article_id, str) or not article_id.strip():
        raise ValueError("Exclusion policy evidence must have an article identifier.")
    reference = row.get("reference_decision")
    if reference not in (screening.INCLUDE, screening.EXCLUDE):
        reference = None
    status = row.get("execution_status")
    if status != "ok":
        state = {None: "missing", "missing": "missing", "pending": "pending", "running": "pending",
                 "error": "failed", "failed": "failed"}.get(status, "invalid")
        return Evidence(article_id, reference, state)
    try:
        probabilities = screening.choice_probabilities({
            key: evaluation.probability(row.get(f"probability_{key.lower()}"), key)
            for key in labels
        }, options)
        choice = row.get("native_choice")
        confidence = row.get("native_confidence")
        if confidence is not None:
            evaluation.probability(confidence, "native_confidence")
        if options == 2:
            if choice is not None:
                screening.selected_choice(choice, probabilities)
            decision = evaluation.decide(probabilities[screening.INCLUDE], evaluation.DEFAULT_CONFIDENCE_THRESHOLD)
        else:
            decision, _ = evaluation.decide_categorical(choice, probabilities, evaluation.DEFAULT_CONFIDENCE_THRESHOLD)
    except ValueError as exc:
        return Evidence(article_id, reference, "invalid", reason=str(exc))
    return Evidence(article_id, reference, "valid", decision.screening_decision, decision.abstention_reason,
                    tuple(Fraction(probabilities[label]) for label in labels))


@dataclass(frozen=True)
class Routed:
    article: Evidence
    score: Fraction | None
    route: str
    decision: str | None
    reason: str | None


def route(article: Evidence, score: Fraction | None, threshold: Fraction | None) -> Routed:
    if article.status != "valid":
        return Routed(article, None, "human_screening", None, article.status)
    if article.decision == screening.INCLUDE:
        return Routed(article, None, "human_validation", screening.INCLUDE, None)
    if article.decision == evaluation.UK:
        return Routed(article, None, "human_screening", evaluation.UK, article.reason)
    if score is None:
        raise ValueError("A definite EXCLUDE must have an exclusion score.")
    if threshold is None or score < threshold:
        return Routed(article, score, "human_screening", evaluation.UK,
                      "no_prefiltering" if threshold is None else "exclusion_score_below_threshold")
    return Routed(article, score, "automatic_exclusion", screening.EXCLUDE, None)


@dataclass(frozen=True)
class PolicyResult:
    point: OperatingPoint
    rows: tuple[Routed, ...]

    @property
    def excluded(self) -> frozenset[str]:
        return frozenset(row.article.article_id for row in self.rows if row.route == "automatic_exclusion")

    def metrics(self) -> dict:
        total = len(self.rows)
        statuses = Counter(row.article.status for row in self.rows)
        known_positive = sum(row.article.reference == screening.INCLUDE for row in self.rows)
        automatic = len(self.excluded)
        return {
            "policy": POLICY_ID,
            **self.point.metrics(),
            "N_expected": total,
            "N_unevaluated": total - self.point.matrix.evaluated,
            "N_valid_predictions": statuses["valid"],
            **{f"N_{status}": statuses[status] for status in ("missing", "failed", "invalid", "pending")},
            "N_missing_reference": sum(row.article.reference is None for row in self.rows),
            "N_automatic_exclusions": automatic,
            "N_automatic_exclusions_without_reference": automatic - len(self.point.excluded),
            "N_retained_without_valid_prediction": total - statuses["valid"],
            "execution_coverage": statuses["valid"] / total,
            "corpus_work_saved": automatic / total,
            "corpus_workload": (total - automatic) / total,
            "corpus_prefiltering_loss": self.point.matrix.fn / known_positive if known_positive else None,
            "corpus_retention_recall": 1 - self.point.matrix.fn / known_positive if known_positive else None,
            "excluded_article_ids": "|".join(sorted(self.excluded)),
            "correct_exclusion_ids": "|".join(sorted(self.point.correct_exclusions)),
            "incorrect_exclusion_ids": "|".join(sorted(self.point.excluded - self.point.correct_exclusions)),
        }


def _measure(articles: Sequence[tuple[Evidence, Fraction | None]], threshold: Fraction | None) -> PolicyResult:
    rows = tuple(route(item, value, threshold) for item, value in articles)
    counts = Counter()
    excluded, correct = set(), set()
    for row in rows:
        if row.article.reference is None or row.decision is None:
            continue
        category = evaluation.classify(row.article.reference, row.decision)
        counts[category, row.article.reference] += 1
        if category in ("TN", "FN"):
            excluded.add(row.article.article_id)
        if category == "TN":
            correct.add(row.article.article_id)
    matrix = evaluation.Confusion(counts["TP", screening.INCLUDE], counts["TN", screening.EXCLUDE],
                                  counts["FP", screening.EXCLUDE], counts["FN", screening.INCLUDE],
                                  counts[evaluation.UK, screening.INCLUDE], counts[evaluation.UK, screening.EXCLUDE])
    return PolicyResult(OperatingPoint(threshold, matrix, frozenset(excluded), frozenset(correct)), rows)


def _scores(articles: Sequence[Evidence], score: str) -> list[tuple[Evidence, Fraction | None]]:
    if not articles or len({item.article_id for item in articles}) != len(articles):
        raise ValueError("Operating points require a nonempty population of unique articles.")
    options = {len(item.probabilities) for item in articles if item.status == "valid"}
    if len(options) > 1 or any(score not in FORMULAS.get(count, {}) for count in options or {4}):
        raise ValueError(f"The exclusion score {score!r} is incompatible with the Choice evidence.")
    return [(item, item.score(score)) for item in articles]


def evaluate(articles: Sequence[Evidence], score: str, threshold: Fraction | Decimal | str | None) -> PolicyResult:
    return _measure(_scores(articles, score), Fraction(threshold) if threshold is not None else None)


def observed_points(articles: Sequence[Evidence], score: str) -> list[PolicyResult]:
    """Use distinct observed definite-EXCLUDE scores, including negative boundaries."""
    scored = _scores(articles, score)
    boundaries = sorted({value for _, value in scored if value is not None})
    return [_measure(scored, threshold) for threshold in (*boundaries, None)]


def best_zero_fn(points: Sequence[PolicyResult]) -> PolicyResult:
    if any(result.point.matrix.evaluated != len(result.rows) for result in points):
        raise ValueError("Zero-FN policy selection requires complete predictions and reference labels.")
    feasible = [result for result in points if result.point.correct_exclusions and result.point.matrix.fn == 0]
    if not feasible:
        return next(result for result in points if result.point.threshold is None)
    return min(feasible, key=lambda result: (-len(result.excluded), result.point.threshold))


def transfer(source: Sequence[PolicyResult], target: Sequence[Evidence], score: str) -> tuple[PolicyResult, PolicyResult]:
    selected = best_zero_fn(source)
    return selected, evaluate(target, score, selected.point.threshold)
