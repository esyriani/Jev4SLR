import json
from decimal import Decimal

import httpx
import pytest

from jev_screening import client

REQUEST = b'{"model":"typesafe/jev-1.14","state":"article","questions":{}}'


def submit():
    return client.submit(REQUEST, model=client.DEFAULT_MODEL, timeout=12.5,
                         api_key=client.read_api_key())


@pytest.mark.parametrize("answer", [
    {"type": "noul", "noul": 0.73},
    {"type": "choice", "choice": "EXCLUDE", "probabilities": {"INCLUDE": 0.12, "EXCLUDE": 0.88},
     "confidence": 0.85},
])
def test_submits_authenticated_decisions_request_and_preserves_response(mock_openrouter, api_body, answer):
    raw = (json.dumps(api_body(answer), indent=4) + "\n").encode()
    calls = []

    def handler(request):
        calls.append(request)
        assert request.method == "POST"
        assert str(request.url) == "https://openrouter.ai/api/alpha/decisions"
        assert request.content == REQUEST
        assert request.headers["authorization"] == "Bearer " + client.read_api_key()
        assert request.headers["content-type"] == "application/json"
        assert request.extensions["timeout"]["read"] == 12.5
        return httpx.Response(200, content=raw)

    mock_openrouter(handler)
    exchange = submit()
    assert len(calls) == 1
    assert exchange.error is None
    assert exchange.answers == json.loads(raw, parse_float=Decimal)["answers"]
    assert exchange.response_json == raw
    assert exchange.metadata == {
        "model_returned": "typesafe/jev-1.14-20261014", "provider": "TypeSafe",
        "response_id": "gen-dec-mocked", "input_tokens": 475, "output_tokens": 0,
        "cost_usd": Decimal("0.00001995"),
    }
    assert exchange.http_status == 200
    assert exchange.latency_ms >= 0


def test_missing_credentials_do_not_send_request(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", " \t ")
    exchange = submit()
    assert "OPENROUTER_API_KEY" in exchange.error
    assert exchange.latency_ms is None
    assert exchange.http_status is None
    assert json.loads(exchange.response_json) is None


def test_client_rejects_unversioned_model(mock_openrouter):
    mock_openrouter(lambda request: pytest.fail("Client sent an unversioned model request"))
    exchange = client.submit(REQUEST, model="typesafe/jev-latest", timeout=30,
                             api_key=client.read_api_key())
    assert "versioned Jev model" in exchange.error


@pytest.mark.parametrize("error_type, message", [
    (httpx.ConnectError, "ConnectError"),
    (httpx.ReadTimeout, "timed out"),
    (httpx.ReadError, "ReadError"),
])
def test_network_diagnostics_omit_exception_contents(mock_openrouter, error_type, message):
    def handler(request):
        raise error_type(request.headers["authorization"], request=request)

    mock_openrouter(handler)
    exchange = submit()
    assert message in exchange.error
    assert client.read_api_key() not in exchange.error
    assert exchange.latency_ms >= 0
    assert exchange.answers == {}
    assert json.loads(exchange.response_json) is None


@pytest.mark.parametrize("status", [307, 401, 429, 503])
def test_http_failure_preserves_body_without_following_redirects(mock_openrouter, status):
    requests = []
    raw = b'{"error":{"code":503,"message":"Service unavailable"}}'

    def handler(request):
        requests.append(request)
        return httpx.Response(status, content=raw, headers={"Location": "https://example.test"})

    mock_openrouter(handler)
    exchange = submit()
    assert len(requests) == 1
    assert exchange.error == f"OpenRouter returned HTTP {status}."
    assert exchange.http_status == status
    assert exchange.response_json == raw
    assert exchange.answers == {}


@pytest.mark.parametrize("raw, text", [
    (b'<html>bad gateway</html>', "valid, unambiguous JSON"),
    (b'{"answers":{"screening":{"noul": NaN}}}', "valid, unambiguous JSON"),
    (b'{"answers": {"screening":{"noul":0.2,"noul":0.8}}}', "valid, unambiguous JSON"),
    (b'null', "Response must be a JSON object"),
    (b'{"answers":[]}', "answers must be a JSON object"),
    (b'{}', "answers must be a JSON object"),
    (b'{"error":{"code":500,"message":"Upstream error"},"answers":{}}', "API error"),
    (b'{"answers":{},"model":3}', "model must be a nonempty string"),
    (b'{"answers":{},"id":"\\ud800"}', "id must be valid Unicode text"),
    (b'{"answers":{},"usage":[]}', "usage must be a JSON object"),
    (b'{"answers":{},"usage":{"input_tokens":true}}', "input_tokens must be a nonnegative integer"),
    (b'{"answers":{},"usage":{"output_tokens":-1}}', "output_tokens must be a nonnegative integer"),
    (b'{"answers":{},"usage":{"cost":"0.01"}}', "usage.cost must be a JSON number"),
    (b'{"answers":{},"usage":{"cost":-0.01}}', "usage.cost must be nonnegative"),
])
def test_invalid_response_envelope(mock_openrouter, raw, text):
    mock_openrouter(lambda request: httpx.Response(200, content=raw))
    exchange = submit()
    assert text in exchange.error
    assert exchange.answers == {}
    if "unambiguous" in text:
        assert json.loads(exchange.response_json) == {"http_status": 200, "body_text": raw.decode()}
    else:
        assert exchange.response_json == raw


@pytest.mark.parametrize("returned, valid", [
    ("typesafe/jev-1.14", True),
    ("typesafe/jev-1.14-20261014", True),
    ("typesafe/jev-1.13-20260917", False),
    ("typesafe/jev-1.140", False),
    ("typesafe/jev-latest", False),
    ("openai/gpt-example", False),
])
def test_returned_model_must_match_requested_version(mock_openrouter, api_body, returned, valid):
    body = api_body({"type": "noul", "noul": 0.87})
    body["model"] = returned
    mock_openrouter(lambda request: httpx.Response(200, json=body))
    exchange = submit()
    assert exchange.metadata["model_returned"] == returned
    assert (exchange.error is None) == valid
    assert bool(exchange.answers) == valid
