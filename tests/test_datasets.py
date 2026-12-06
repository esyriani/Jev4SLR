import csv
import hashlib
import json

import httpx
import pytest

from jev_screening import datasets
from jev_screening.cli import main


@pytest.fixture
def dataset_files(tmp_path):
    articles = tmp_path / "articles.csv"
    references = tmp_path / "references.csv"
    protocol = tmp_path / "protocol.txt"
    articles.write_bytes(
        'article_id,title,abstract\r\nA002,"Title, two","First line.\r\nSecond line."\r\n'
        'A001,Épreuve,\r\n'.encode("utf-8-sig")
    )
    references.write_bytes(b"article_id,reference_decision\r\nA001,INCLUDE\r\nA002,EXCLUDE\r\n")
    protocol.write_bytes("Use the title and abstract.\r\n Preserve literal text.\r\n".encode("utf-8"))
    return articles, references, protocol


def test_loads_fields_and_fingerprints_without_normalizing_text(dataset_files):
    articles, references, protocol = dataset_files
    article_rows, article_hash = datasets.load_articles(articles)
    human_labels, reference_hash = datasets.load_references(references)
    instructions, protocol_hash = datasets.load_protocol(protocol)
    assert article_rows == {
        "A001": datasets.Article("Épreuve", ""),
        "A002": datasets.Article("Title, two", "First line.\r\nSecond line."),
    }
    assert human_labels == {"A001": "INCLUDE", "A002": "EXCLUDE"}
    assert instructions == protocol.read_bytes().decode("utf-8")
    for path, value in zip(dataset_files, (article_hash, reference_hash, protocol_hash)):
        assert value == hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize("loader, body, error", [
    (datasets.load_articles, "article_id,title\nA,Title\n", "expected CSV columns"),
    (datasets.load_articles, "article_id,title,abstract,reference_decision\nA,T,A,INCLUDE\n",
     "expected CSV columns"),
    (datasets.load_articles, "article_id,title,title\nA,T,A\n", "expected CSV columns"),
    (datasets.load_articles, "article_id,title,abstract\nA,Title\n", "wrong number of fields"),
    (datasets.load_articles, "article_id,title,abstract\nA,Title,Abstract,Extra\n", "wrong number of fields"),
    (datasets.load_articles, "article_id,title,abstract\n", "CSV contains no articles"),
    (datasets.load_articles, "article_id,title,abstract\n ,Title,Abstract\n", "article_id is required"),
    (datasets.load_articles, "article_id,title,abstract\nA, ,Abstract\n", "is missing a title"),
    (datasets.load_articles, "article_id,title,abstract\nA,T,B\nA,T,B\n", "duplicate article_id 'A'"),
    (datasets.load_references, "article_id,reference_decision\nA,UK\n", "must be INCLUDE or EXCLUDE"),
    (datasets.load_references, "article_id,reference_decision\nA,\n", "must be INCLUDE or EXCLUDE"),
    (datasets.load_references, "article_id,reference_decision\nA,INCLUDE\nA,EXCLUDE\n",
     "duplicate article_id 'A'"),
])
def test_rejects_invalid_dataset_rows(tmp_path, loader, body, error):
    path = tmp_path / "invalid.csv"
    path.write_text(body, encoding="utf-8")
    with pytest.raises(ValueError, match=error):
        loader(path)


def validate(dataset_files):
    articles, references, protocol = dataset_files
    return main(["validate-dataset", "--articles", str(articles), "--references", str(references),
                 "--protocol", str(protocol)])


def test_validate_reports_labels_missing_abstracts_and_fingerprints(dataset_files, capsys):
    assert validate(dataset_files) == 0
    result = capsys.readouterr()
    assert result.err == ""
    assert "Validated 2 articles and reference decisions" in result.out
    assert "INCLUDE 1, EXCLUDE 1" in result.out
    assert "Articles missing an abstract: 1" in result.out
    for path in dataset_files:
        assert hashlib.sha256(path.read_bytes()).hexdigest() in result.out


def test_validate_rejects_different_exact_id_populations(dataset_files, capsys):
    dataset_files[1].write_text("article_id,reference_decision\nA001,INCLUDE\na002,EXCLUDE\n", encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        validate(dataset_files)
    assert exc.value.code == 2
    assert "1 without a reference decision and 1 references without an article" in capsys.readouterr().err


def csv_screen(dataset_files, *, article_id="A002", primitive="noul"):
    articles, _, protocol = dataset_files
    return ["screen", "--articles", str(articles), "--article-id", article_id,
            "--protocol", str(protocol), "--primitive", primitive]


@pytest.mark.parametrize("primitive", ["noul", "choice"])
def test_dry_run_selects_one_article_and_keeps_labels_local(dataset_files, capsys, primitive):
    assert main([*csv_screen(dataset_files, primitive=primitive), "--dry-run"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["state"] == {"title": "Title, two", "abstract": "First line.\r\nSecond line."}
    assert payload["questions"]["screening"]["type"] == primitive
    assert "reference_decision" not in json.dumps(payload)
    assert "A002" not in json.dumps(payload)


def test_screen_records_csv_provenance_without_loading_references(dataset_files, tmp_path, mock_openrouter, api_body):
    articles, references, _ = dataset_files
    references.unlink()
    request_bodies = []

    def handler(request):
        request_bodies.append(request.content)
        return httpx.Response(200, json=api_body({"type": "noul", "noul": 0.75}))

    mock_openrouter(handler)
    output = tmp_path / "run"
    assert main([*csv_screen(dataset_files), "--output", str(output)]) == 0
    assert len(request_bodies) == 1
    assert request_bodies[0] == (output / "request.json").read_bytes()
    assert json.loads(request_bodies[0])["state"]["title"] == "Title, two"
    with (output / "result.csv").open(encoding="utf-8", newline="") as file:
        result, = csv.DictReader(file)
    assert result["article_id"] == "A002"
    assert result["decision"] == "INCLUDE"
    assert result["articles_file"] == articles.name
    assert result["articles_sha256"] == hashlib.sha256(articles.read_bytes()).hexdigest()
    assert "reference_decision" not in result


@pytest.mark.parametrize("article_id, extra, error", [
    ("A003", [], "was not found"),
    ("A001", [], "is missing an abstract"),
    ("A002", ["--abstract", "Another abstract"], "only used with --title"),
    ("A002", ["--title", "Another title"], "not allowed with argument --articles"),
])
def test_screen_rejects_invalid_csv_selection(dataset_files, capsys, article_id, extra, error):
    with pytest.raises(SystemExit) as exc:
        main([*csv_screen(dataset_files, article_id=article_id), "--dry-run", *extra])
    assert exc.value.code == 2
    assert error in capsys.readouterr().err
