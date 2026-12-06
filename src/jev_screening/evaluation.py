"""Pure confidence, classification, and effectiveness calculations."""

import math
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, localcontext

from .schemas import response_probability
from .screening import EXCLUDE, INCLUDE

UK = "UK"
DEFAULT_CONFIDENCE_THRESHOLD = Decimal("0.0")
BINARY_BOUNDARY = Decimal("0.5")
# Rounding p adds at most 2 * 0.005 to the derived margin. Rounding native confidence adds 0.005.
CONFIDENCE_ROUNDING_TOLERANCE = Decimal("0.015")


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
    binary_decision: str
    screening_decision: str


def decide(probability_include: object, confidence_threshold: object) -> Decision:
    """Apply the binary policy to a Noul or binary Choice inclusion probability."""
    p = probability(probability_include, "probability_include")
    threshold = probability(confidence_threshold, "confidence_threshold")
    with localcontext() as context:
        context.prec = max(context.prec, -p.as_tuple().exponent + 2)
        confidence = abs(2 * p - 1)
    binary = INCLUDE if p >= BINARY_BOUNDARY else EXCLUDE
    return Decision(confidence, binary, UK if confidence < threshold else binary)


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

    def counts(self) -> dict[str, int]:
        return {"N": self.evaluated, "N_classified": self.classified, "TP": self.tp, "TN": self.tn,
                "FP": self.fp, "FN": self.fn, "UK": self.uk, "UK_POS": self.uk_pos, "UK_NEG": self.uk_neg}


def _ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def metrics(matrix: Confusion) -> dict[str, float | None]:
    tp, tn, fp, fn = matrix.tp, matrix.tn, matrix.fp, matrix.fn
    actual_positive, actual_negative = tp + fn, tn + fp
    predicted_positive, predicted_negative = tp + fp, tn + fn
    product = actual_positive * actual_negative * predicted_positive * predicted_negative
    recall = _ratio(tp, actual_positive)
    specificity = _ratio(tn, actual_negative)
    return {
        "MCC": (tp * tn - fp * fn) / math.sqrt(product) if product else None,
        "balanced_accuracy": (recall + specificity) / 2 if recall is not None and specificity is not None else None,
        "precision": _ratio(tp, predicted_positive), "recall": recall, "specificity": specificity,
        "NPV": _ratio(tn, predicted_negative), "workload": _ratio(predicted_positive + matrix.uk, matrix.evaluated),
        "abstention_rate": _ratio(matrix.uk, matrix.evaluated), "coverage": _ratio(matrix.classified, matrix.evaluated),
    }
