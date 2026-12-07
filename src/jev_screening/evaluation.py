"""Pure confidence, classification, and effectiveness calculations."""

import math
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction

from .schemas import response_probability
from .screening import EXCLUDE, INCLUDE, MAYBE_EXCLUDE, MAYBE_INCLUDE, choice_probabilities, selected_choice

UK = "UK"
DEFAULT_CONFIDENCE_THRESHOLD = Decimal("0.0")
BINARY_BOUNDARY = Decimal("0.5")
ABSTENTION_REASONS = {
    "NATIVE_MAYBE_INCLUDE": "MI",
    "NATIVE_MAYBE_EXCLUDE": "ME",
    "LOW_CONFIDENCE_INCLUDE": "LOW_CONF_INCLUDE",
    "LOW_CONFIDENCE_EXCLUDE": "LOW_CONF_EXCLUDE",
}


def probability(value: object, field: str) -> Decimal:
    """Validate a probability or threshold, including decimal text read from SQLite."""
    if not isinstance(value, (str, int, float, Decimal)) or isinstance(value, bool):
        raise ValueError(f"{field} must be a probability in [0, 1].")
    try:
        number = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError(f"{field} must be a probability in [0, 1].") from exc
    return response_probability(number, field)


def difference(left: Decimal, right: Decimal) -> Decimal:
    with localcontext() as context:
        context.prec = max(context.prec, -left.as_tuple().exponent + 2, -right.as_tuple().exponent + 2)
        return abs(left - right)


def complement(value: Decimal) -> Decimal:
    return difference(Decimal(1), value)


@dataclass(frozen=True)
class Decision:
    derived_confidence: Decimal
    binary_decision: str | None
    screening_decision: str
    abstention_reason: str | None = None


def decide(probability_include: object, confidence_threshold: object) -> Decision:
    """Apply the binary policy to a Noul or binary Choice inclusion probability."""
    p = probability(probability_include, "probability_include")
    threshold = probability(confidence_threshold, "confidence_threshold")
    with localcontext() as context:
        context.prec = max(context.prec, -p.as_tuple().exponent + 2)
        confidence = abs(2 * p - 1)
    binary = INCLUDE if p >= BINARY_BOUNDARY else EXCLUDE
    if confidence < threshold:
        return Decision(confidence, binary, UK, f"LOW_CONFIDENCE_{binary}")
    return Decision(confidence, binary, binary)


def choice_confidence(probabilities: dict[str, Decimal]) -> Fraction:
    count = len(probabilities)
    return (count * Fraction(max(probabilities.values())) - 1) / (count - 1)


def confidence_tolerance(options: int) -> Fraction:
    # The top probability and reported confidence can each be rounded by up to 0.005.
    return Fraction(1, 200) * (Fraction(options, options - 1) + 1)


def decimal_value(value: Fraction) -> Decimal:
    return Decimal(value.numerator) / Decimal(value.denominator)


def decide_categorical(choice: object, probabilities: dict[str, Decimal], threshold: Decimal | None) -> tuple[Decision, Fraction]:
    if threshold is not None:
        threshold = probability(threshold, "confidence_threshold")
    distribution = choice_probabilities(probabilities, 4)
    native = selected_choice(choice, distribution)
    confidence = choice_confidence(distribution)
    if confidence < 0:
        raise ValueError("Maximum four-way Choice probability must be at least 0.25.")
    margin = decimal_value(confidence)
    if native in (MAYBE_INCLUDE, MAYBE_EXCLUDE):
        return Decision(margin, None, UK, f"NATIVE_{native}"), confidence
    if threshold is not None and confidence < threshold:
        return Decision(margin, None, UK, f"LOW_CONFIDENCE_{native}"), confidence
    return Decision(margin, None, native), confidence


def classify(reference: str, decision: str) -> str:
    if reference not in (INCLUDE, EXCLUDE) or decision not in (INCLUDE, EXCLUDE, UK):
        raise ValueError("Confusion classification requires a valid reference and screening decision.")
    if decision == UK:
        return UK
    return {(INCLUDE, INCLUDE): "TP", (EXCLUDE, EXCLUDE): "TN",
            (EXCLUDE, INCLUDE): "FP", (INCLUDE, EXCLUDE): "FN"}[reference, decision]


@dataclass(frozen=True)
class Confusion:
    tp: int = 0
    tn: int = 0
    fp: int = 0
    fn: int = 0
    uk_pos: int = 0
    uk_neg: int = 0

    @property
    def uk(self) -> int:
        return self.uk_pos + self.uk_neg

    @property
    def classified(self) -> int:
        return self.tp + self.tn + self.fp + self.fn

    @property
    def evaluated(self) -> int:
        return self.classified + self.uk

    @property
    def positives(self) -> int:
        return self.tp + self.fn + self.uk_pos

    @property
    def negatives(self) -> int:
        return self.tn + self.fp + self.uk_neg

    def counts(self) -> dict[str, int]:
        return {"N": self.evaluated, "N_classified": self.classified, "TP": self.tp, "TN": self.tn,
                "FP": self.fp, "FN": self.fn, "UK": self.uk, "UK_POS": self.uk_pos, "UK_NEG": self.uk_neg,
                "N_positive": self.positives, "N_negative": self.negatives}


def _ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def metrics(matrix: Confusion) -> dict[str, float | None]:
    tp, tn, fp, fn = matrix.tp, matrix.tn, matrix.fp, matrix.fn
    actual_positive, actual_negative = tp + fn, tn + fp
    predicted_positive, predicted_negative = tp + fp, tn + fn
    product = actual_positive * actual_negative * predicted_positive * predicted_negative
    recall = _ratio(tp, actual_positive)
    specificity = _ratio(tn, actual_negative)
    workload = _ratio(predicted_positive + matrix.uk, matrix.evaluated)
    work_saved = 1 - workload if workload is not None else None
    abstention_rate = _ratio(matrix.uk, matrix.evaluated)
    return {
        "MCC": (tp * tn - fp * fn) / math.sqrt(product) if product else None,
        "balanced_accuracy": (recall + specificity) / 2 if recall is not None and specificity is not None else None,
        "precision": _ratio(tp, predicted_positive), "recall": recall, "specificity": specificity,
        "NPV": _ratio(tn, predicted_negative), "workload": workload,
        "abstention_rate": abstention_rate, "coverage": _ratio(matrix.classified, matrix.evaluated),
        "retention_recall": _ratio(tp + matrix.uk_pos, matrix.positives),
        "negative_exclusion_rate": _ratio(tn, matrix.negatives),
        "workload_reduction": work_saved, "work_saved": work_saved,
        "prefiltering_loss": _ratio(fn, matrix.positives),
        "classification_loss": _ratio(fn, actual_positive),
        "correctly_excluded_fraction": _ratio(tn, matrix.evaluated),
        "exclusion_error_rate": _ratio(fn, predicted_negative),
        "human_validation_fraction": _ratio(predicted_positive, matrix.evaluated),
        "human_screening_fraction": abstention_rate,
    }
