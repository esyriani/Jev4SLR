"""Validation for native Decisions API values and metadata."""

from decimal import Decimal


class ResponseError(ValueError):
    """A response cannot be used as screening evidence."""


def response_object(value: object, field: str) -> dict:
    if not isinstance(value, dict):
        raise ResponseError(f"{field} must be a JSON object.")
    return value


def response_number(value: object, field: str) -> Decimal:
    # A JSON boolean is a Python int subclass but is not a JSON number.
    if type(value) not in (int, Decimal):
        raise ResponseError(f"{field} must be a JSON number.")
    number = Decimal(value)
    if not number.is_finite():
        raise ResponseError(f"{field} must be finite.")
    return number


def response_probability(value: object, field: str) -> Decimal:
    number = response_number(value, field)
    if not 0 <= number <= 1:
        raise ResponseError(f"{field} must be between 0 and 1.")
    return number


def response_metadata(body: dict) -> dict:
    metadata = {}
    for source, column in (
        ("model", "model_returned"), ("id", "response_id"), ("provider", "provider"),
    ):
        value = body.get(source)
        if value is not None:
            if not isinstance(value, str) or not value.strip():
                raise ResponseError(f"{source} must be a nonempty string.")
            try:
                value.encode("utf-8")
            except UnicodeEncodeError:
                raise ResponseError(f"{source} must be valid Unicode text.") from None
            metadata[column] = value

    usage = body.get("usage")
    if usage is None:
        return metadata
    usage = response_object(usage, "usage")
    for field in ("input_tokens", "output_tokens"):
        value = usage.get(field)
        if value is not None:
            if type(value) is not int or value < 0:
                raise ResponseError(f"usage.{field} must be a nonnegative integer.")
            metadata[field] = value

    if usage.get("cost") is not None:
        cost = response_number(usage["cost"], "usage.cost")
        if cost < 0:
            raise ResponseError("usage.cost must be nonnegative.")
        metadata["cost_usd"] = cost
    return metadata
