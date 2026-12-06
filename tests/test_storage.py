import csv
import json

import pytest

from jev_screening.storage import RESULT_FIELDS, write_request, write_result


def test_writes_one_utf8_row_and_json_evidence_exclusively(tmp_path):
    output = tmp_path / "results" / "run"
    request = b'{ "state": "example" }\n'
    response = b'{ "answers": {} }'
    write_request(output, request)
    write_result(output, response, {"status": "ok", "article_id": "Étude, 1", "output_tokens": 0})

    assert (output / "request.json").read_bytes() == request
    assert (output / "response.json").read_bytes() == response
    with (output / "result.csv").open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    assert len(rows) == 1
    assert tuple(rows[0]) == RESULT_FIELDS
    assert rows[0]["article_id"] == "Étude, 1"
    assert rows[0]["output_tokens"] == "0"
    assert rows[0]["model_returned"] == ""

    with pytest.raises(FileExistsError):
        write_request(output, b"{}")
    with pytest.raises(FileExistsError):
        write_result(output, b"null", {"status": "error"})
    assert (output / "request.json").read_bytes() == request
    assert json.loads((output / "response.json").read_bytes()) == {"answers": {}}


def test_rejects_even_an_empty_existing_output_directory(tmp_path):
    with pytest.raises(FileExistsError):
        write_request(tmp_path, b"{}")
    assert list(tmp_path.iterdir()) == []


def test_write_result_removes_only_the_new_artifacts_when_a_later_path_exists(tmp_path):
    output = tmp_path / "run"
    write_request(output, b"{}")
    (output / "result.csv").write_bytes(b"existing CSV")

    with pytest.raises(FileExistsError):
        write_result(output, b"null", {"status": "error"})

    assert (output / "request.json").read_bytes() == b"{}"
    assert (output / "result.csv").read_bytes() == b"existing CSV"
    assert not (output / "response.json").exists()
