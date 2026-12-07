"""Shared transport selection and result handling for screening commands."""

import json
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from decimal import Decimal

import httpx

from . import client, screening
from .mock_jev import MockJev
from .schemas import ResponseError


@dataclass(frozen=True)
class Outcome:
    exchange: client.Exchange
    prediction: screening.Prediction | None
    error: str | None

    def record(self) -> dict:
        return {
            **self.exchange.metadata,
            **(asdict(self.prediction) if self.prediction is not None else {}),
            "status": "error" if self.error else "ok",
            "error_message": self.error,
            "http_status": self.exchange.http_status,
            "latency_ms": self.exchange.latency_ms,
        }


class ScreeningSession:
    def __init__(self, *, mock: bool):
        self.api_key = client.read_api_key()
        self.transport = MockJev() if mock else None

    def connections(self, timeout: float, concurrency: int) -> httpx.Client:
        return client.connection_pool(timeout, self.transport, size=concurrency)

    def require_credentials(self) -> None:
        if self.transport is None and (error := client.credential_error(self.api_key)):
            raise ValueError(error)

    def check_inputs(self, values: Iterable[str | bytes]) -> None:
        if self.api_key:
            encoded_key = json.dumps(self.api_key)[1:-1].encode("ascii")
            if any((encoded_key if isinstance(value, bytes) else self.api_key) in value for value in values):
                raise ValueError("Remove the OpenRouter API key from the screening inputs.")

    def submit(self, request: bytes, *, model: str, primitive: str, threshold: Decimal, timeout: float,
               choice_options: int, connection: httpx.Client | None = None) -> Outcome:
        exchange = client.submit(request, model=model, timeout=timeout, transport=self.transport,
                                 api_key=self.api_key if self.transport is None else "", connection=connection)
        if exchange.error:
            return Outcome(exchange, None, exchange.error)
        try:
            prediction = screening.normalize(exchange.answers, primitive=primitive, threshold=threshold,
                                             choice_options=choice_options)
        except ResponseError as exc:
            return Outcome(exchange, None, str(exc))
        return Outcome(exchange, prediction, None)
