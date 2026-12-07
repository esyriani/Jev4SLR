"""SLR screening request construction and typed prediction normalization."""

import json
from dataclasses import dataclass
from decimal import Decimal

from .schemas import ResponseError, response_object, response_probability

QUESTION_ID = "screening"
INCLUDE = "INCLUDE"
EXCLUDE = "EXCLUDE"
MAYBE_INCLUDE = "MAYBE_INCLUDE"
MAYBE_EXCLUDE = "MAYBE_EXCLUDE"
PRIMITIVES = ("noul", "choice")
DEFAULT_THRESHOLD = Decimal("0.5")
# The documented Jev examples report probabilities to two decimal places.
# Each rounded value can be off by 0.005, so two values can sum to 0.99 or 1.01.
DISTRIBUTION_TOLERANCE = Decimal("0.01")

INCLUDE_DESCRIPTION = "Retain the article for full-text screening under the protocol."
EXCLUDE_DESCRIPTION = "Exclude the article at title and abstract screening under the protocol."
NOUL_CRITERIA = {"true": INCLUDE_DESCRIPTION, "false": EXCLUDE_DESCRIPTION}
CHOICE_CRITERIA = {INCLUDE: INCLUDE_DESCRIPTION, EXCLUDE: EXCLUDE_DESCRIPTION}
FOUR_CHOICE_CRITERIA = {
    **CHOICE_CRITERIA,
    MAYBE_INCLUDE: "The title and abstract favor retaining the article, with substantial uncertainty.",
    MAYBE_EXCLUDE: "The title and abstract favor excluding the article, with substantial uncertainty.",
}


@dataclass(frozen=True)
class Prediction:
    probability_include: Decimal
    probability_exclude: Decimal
    decision: str
    native_noul: Decimal | None = None
    native_choice: str | None = None
    native_confidence: Decimal | None = None
    probability_maybe_include: Decimal | None = None
    probability_maybe_exclude: Decimal | None = None


def choice_criteria(choice_options: int) -> dict[str, str]:
    if choice_options == 2:
        return CHOICE_CRITERIA
    if choice_options == 4:
        return FOUR_CHOICE_CRITERIA
    raise ValueError("Choice requires two or four screening options.")


def build_request(*, title: str, abstract: str, instructions: str, primitive: str, model: str,
                  choice_options: int = 2) -> dict:
    if primitive not in PRIMITIVES:
        raise ValueError("Expected noul or choice.")
    if primitive == "noul":
        criteria = dict(NOUL_CRITERIA)
    else:
        criteria = dict(choice_criteria(choice_options))

    return {
        "model": model,
        "state": {"title": title, "abstract": abstract},
        "questions": {QUESTION_ID: {
            "type": primitive,
            "instructions": instructions,
            "criteria": criteria,
        }},
        "provider": {"allow_fallbacks": False},
    }


def encode_request(payload: dict) -> bytes:
    return (json.dumps(payload, indent=2) + "\n").encode("ascii")


def choice_probabilities(distribution: object, choice_options: int) -> dict[str, Decimal]:
    criteria = choice_criteria(choice_options)
    distribution = response_object(distribution, "probabilities")
    if distribution.keys() != criteria.keys():
        raise ResponseError("Choice probabilities must have exactly the requested option keys.")
    probabilities = {key: response_probability(value, f"probabilities.{key}") for key, value in distribution.items()}
    tolerance = DISTRIBUTION_TOLERANCE * choice_options / 2
    if abs(sum(probabilities.values()) - 1) > tolerance:
        raise ResponseError(f"Choice probabilities must sum to 1 within rounding tolerance ({tolerance}).")
    return probabilities


def selected_choice(choice: object, probabilities: dict[str, Decimal]) -> str:
    if not isinstance(choice, str) or choice not in probabilities:
        raise ResponseError("Choice answer must select one of the requested options.")
    if probabilities[choice] < max(probabilities.values()):
        raise ResponseError("Native Choice must select an option with the highest probability.")
    return choice


def normalize(answers: dict, *, primitive: str, threshold: Decimal, choice_options: int = 2) -> Prediction:
    if primitive not in PRIMITIVES:
        raise ValueError("Expected noul or choice.")
    if not threshold.is_finite() or not 0 <= threshold <= 1:
        raise ValueError("Threshold must be between 0 and 1.")
    if set(answers) != {QUESTION_ID}:
        raise ResponseError(f"Expected exactly one answer with ID {QUESTION_ID}.")
    answer = response_object(answers[QUESTION_ID], "Screening answer")
    if answer.get("type") != primitive:
        raise ResponseError(f"Expected answer type {primitive}.")

    if primitive == "noul":
        include = response_probability(answer.get("noul"), "noul")
        decision = INCLUDE if include >= threshold else EXCLUDE
        return Prediction(include, 1 - include, decision, native_noul=include)

    probabilities = choice_probabilities(answer.get("probabilities"), choice_options)
    choice = selected_choice(answer.get("choice"), probabilities)
    confidence = response_probability(answer.get("confidence"), "confidence")
    include, exclude = probabilities[INCLUDE], probabilities[EXCLUDE]
    decision = INCLUDE if include >= threshold else EXCLUDE
    return Prediction(include, exclude, decision, native_choice=choice, native_confidence=confidence,
                      probability_maybe_include=probabilities.get(MAYBE_INCLUDE),
                      probability_maybe_exclude=probabilities.get(MAYBE_EXCLUDE))
