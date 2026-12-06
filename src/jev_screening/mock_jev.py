"""Deterministic, in-process mock of OpenRouter's Jev Decisions endpoint."""

import hashlib
import json

import httpx

from .client import ENDPOINT, VERSIONED_MODEL


class MockJev(httpx.MockTransport):
    """Serve native Noul and Choice answers over an HTTPX mock transport."""

    def __init__(self) -> None:
        super().__init__(self._respond)

    @staticmethod
    def _answer(question: dict, digest: bytes) -> dict:
        if not isinstance(question, dict) or not isinstance(question.get("instructions"), (str, dict, list)):
            raise ValueError("Each question must have instructions.")
        primitive = question.get("type")
        criteria = question.get("criteria")
        if primitive == "noul":
            if criteria is not None and (not isinstance(criteria, dict) or set(criteria) - {"true", "false"}):
                raise ValueError("Noul criteria must use true and false keys.")
            return {"type": "noul", "noul": (int.from_bytes(digest[:4], "big") % 101) / 100}
        if primitive != "choice":
            raise ValueError("MockJev supports noul and choice questions.")
        if not isinstance(criteria, dict) or not 2 <= len(criteria) <= 255:
            raise ValueError("Choice requires 2 to 255 named criteria.")

        options = sorted(criteria)
        weights = [1 + int.from_bytes(hashlib.sha256(digest + key.encode()).digest()[:4], "big") for key in options]
        total = sum(weights)
        shares = [divmod(weight * 100, total) for weight in weights]
        units = [whole for whole, _ in shares]
        by_remainder = sorted(range(len(options)), key=lambda index: shares[index][1], reverse=True)
        for index in by_remainder[:100 - sum(units)]:
            units[index] += 1
        winner = max(range(len(options)), key=units.__getitem__)
        count = len(options)
        # (p_max - 1/K) / (1 - 1/K), using the same hundredths sent in probabilities.
        confidence = (count * units[winner] - 100) / (100 * (count - 1))
        return {
            "type": "choice",
            "choice": options[winner],
            "probabilities": {key: value / 100 for key, value in zip(options, units)},
            "confidence": confidence,
        }

    def _respond(self, request: httpx.Request) -> httpx.Response:
        if request.url.path != httpx.URL(ENDPOINT).path:
            return httpx.Response(404, json={"error": {"code": 404, "message": "Unknown Decisions endpoint."}})
        if request.method != "POST":
            return httpx.Response(405, json={"error": {"code": 405, "message": "Decisions requires POST."}})
        try:
            body = json.loads(request.content)
            if not isinstance(body, dict):
                raise ValueError("The Decisions request must be an object.")
            model = body.get("model")
            if not isinstance(model, str) or not VERSIONED_MODEL.fullmatch(model):
                raise ValueError("The request must use a versioned Jev model.")
            if not isinstance(body.get("state"), (str, dict, list)):
                raise ValueError("The request must contain a Decisions state.")
            questions = body.get("questions")
            if not isinstance(questions, dict) or not questions:
                raise ValueError("The request must contain named questions.")
            canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")
            digest = hashlib.sha256(canonical).digest()
            answers = {name: self._answer(question, hashlib.sha256(digest + name.encode()).digest())
                       for name, question in questions.items()}
        except (ValueError, RecursionError) as exc:
            return httpx.Response(400, json={"error": {"code": 400, "message": str(exc)}})

        return httpx.Response(200, json={
            "model": model, "answers": answers, "provider": "MockJev",
            "id": "mock-dec-" + digest.hex()[:20],
            "usage": {"input_tokens": 0, "output_tokens": 0, "cost": 0},
        })
