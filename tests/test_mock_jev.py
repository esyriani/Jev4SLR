import csv
import json
from decimal import Decimal

import httpx
import pytest

from jev_screening import client, screening
from jev_screening.cli import main
from jev_screening.mock_jev import MockJev

OPTIONS = {"INCLUDE", "EXCLUDE", "MAYBE_INCLUDE", "MAYBE_EXCLUDE"}


def payload(primitive, index=0, *, choice_options=4):
    return screening.build_request(title=f"Mock title {index}", abstract="A synthetic abstract.",
                                   instructions="Apply the screening protocol.", primitive=primitive,
                                   model=client.DEFAULT_MODEL, choice_options=choice_options)


def submit(body, transport=None):
    return client.submit(screening.encode_request(body), model=client.DEFAULT_MODEL, timeout=3,
                         transport=transport if transport is not None else MockJev())


def test_mock_transport_uses_the_decisions_envelope_for_multiple_named_questions():
    body = payload("choice")
    body["questions"]["keep"] = {"type": "noul", "instructions": "Should we keep it?"}
    body["questions"]["label"] = {"type": "choice", "instructions": "Pick a category.",
                                  "criteria": {"first": "First category", "second": "Second category"}}
    mock = MockJev()

    def handler(request):
        assert str(request.url) == client.ENDPOINT
        assert "authorization" not in request.headers
        assert request.content == screening.encode_request(body)
        return mock.handle_request(request)

    exchange = client.submit(screening.encode_request(body), model=client.DEFAULT_MODEL, timeout=3,
                             api_key="a-real-key-is-never-forwarded", transport=httpx.MockTransport(handler))
    assert exchange.error is None and exchange.http_status == 200
    assert set(exchange.answers) == {"screening", "keep", "label"}
    assert set(exchange.answers["screening"]["probabilities"]) == OPTIONS
    assert exchange.answers["keep"]["type"] == "noul"
    assert 0 <= exchange.answers["keep"]["noul"] <= 1
    assert set(exchange.answers["label"]["probabilities"]) == {"first", "second"}
    assert exchange.metadata["model_returned"] == client.DEFAULT_MODEL
    assert exchange.metadata["provider"] == "MockJev"
    assert exchange.metadata["response_id"].startswith("mock-dec-")
    assert exchange.metadata["input_tokens"] == exchange.metadata["output_tokens"] == exchange.metadata["cost_usd"] == 0


@pytest.mark.parametrize("primitive,choice_options", [("noul", 2), ("choice", 2), ("choice", 4)])
def test_repeated_requests_use_the_normal_parser_and_return_identical_evidence(primitive, choice_options):
    request = payload(primitive, choice_options=choice_options)
    first, second = submit(request), submit(request)
    assert first.error is None and second.error is None
    assert first.response_json == second.response_json
    result = screening.normalize(first.answers, primitive=primitive, threshold=Decimal("0.5"),
                                 choice_options=choice_options)
    if primitive == "noul":
        assert result.native_noul == result.probability_include
        assert result.native_choice is None
        assert result.probability_exclude + result.probability_include == 1
    else:
        distribution = first.answers["screening"]["probabilities"]
        assert sum(distribution.values()) == 1
        assert distribution[result.native_choice] == max(distribution.values())
        assert result.native_confidence == first.answers["screening"]["confidence"]
        assert result.probability_maybe_include == distribution.get("MAYBE_INCLUDE")
        assert result.probability_maybe_exclude == distribution.get("MAYBE_EXCLUDE")


def test_mock_can_select_every_native_choice_and_preserves_the_two_maybe_probabilities():
    observed = set()
    for index in range(40):
        response = submit(payload("choice", index))
        answer = response.answers["screening"]
        native = screening.normalize(response.answers, primitive="choice", threshold=Decimal("0.5"), choice_options=4)
        observed.add(native.native_choice)
        assert native.probability_include == answer["probabilities"]["INCLUDE"]
        assert native.probability_exclude == answer["probabilities"]["EXCLUDE"]
        assert native.probability_maybe_include == answer["probabilities"]["MAYBE_INCLUDE"]
        assert native.probability_maybe_exclude == answer["probabilities"]["MAYBE_EXCLUDE"]
    assert observed == OPTIONS


@pytest.mark.parametrize("option_count", [2, 3, 4, 7, 255])
def test_choice_confidence_uses_top_probability_and_option_count(option_count):
    body = payload("choice")
    body["questions"]["screening"]["criteria"] = {f"option-{index}": None for index in range(option_count)}
    answer = submit(body).answers["screening"]
    probabilities = sorted(answer["probabilities"].values(), reverse=True)
    uniform = Decimal(1) / option_count
    expected = (probabilities[0] - uniform) / (1 - uniform)
    assert len(probabilities) == option_count and sum(probabilities) == 1
    assert float(answer["confidence"]) == pytest.approx(float(expected), abs=1e-15)
    gap = probabilities[0] - probabilities[1]
    if option_count == 2:
        assert answer["confidence"] == gap
    else:
        assert float(answer["confidence"]) != pytest.approx(float(gap))


def test_mock_rejects_invalid_request_through_the_existing_client():
    body = payload("choice")
    body["questions"]["screening"]["criteria"] = {"only": "One option"}
    result = submit(body)
    assert result.http_status == 400
    assert result.error == "OpenRouter returned HTTP 400."
    assert json.loads(result.response_json)["error"]["message"] == "Choice requires 2 to 255 named criteria."


def test_screen_mock_defaults_to_four_choice_options_and_records_its_backend(tmp_path):
    protocol = tmp_path / "protocol.txt"
    protocol.write_text("Apply the screening protocol.", encoding="utf-8")
    output = tmp_path / "mock-output"
    assert main(["screen", "--article-id", "test", "--title", "Synthetic title", "--abstract", "Synthetic abstract",
                 "--protocol", str(protocol), "--primitive", "choice", "--mock", "--output", str(output)]) == 0
    body = json.loads((output / "request.json").read_text(encoding="utf-8"))
    assert set(body["questions"]["screening"]["criteria"]) == OPTIONS
    answer = json.loads((output / "response.json").read_text(encoding="utf-8"))["answers"]["screening"]
    with (output / "result.csv").open(encoding="utf-8", newline="") as file:
        prediction, = csv.DictReader(file)
    assert prediction["status"] == "ok" and prediction["backend"] == "mock"
    assert prediction["native_choice"] == answer["choice"]
    assert prediction["decision"] == ""
    assert float(prediction["probability_maybe_include"]) == answer["probabilities"]["MAYBE_INCLUDE"]
    assert float(prediction["probability_maybe_exclude"]) == answer["probabilities"]["MAYBE_EXCLUDE"]
