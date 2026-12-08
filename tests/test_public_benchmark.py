import csv
import io

from scripts.export_public_benchmark import TABLES, _public_csv


def test_public_export_selects_only_review_level_fields(tmp_path):
    path = tmp_path / "metrics.csv"
    _, fields = TABLES["frozen-results.csv"]
    private = ("article_id", "title", "request_json", "response_json")
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=(*fields, *private))
        writer.writeheader()
        writer.writerow({"dataset": "DEMO", "configuration": "COT", "N": 4, "UK": 1,
                         **dict.fromkeys(private, "private evidence")})
    published = _public_csv(path, fields).decode("utf-8")
    rows = list(csv.DictReader(io.StringIO(published)))
    assert tuple(rows[0]) == fields
    assert rows[0]["N"] == "4" and rows[0]["UK"] == "1" and rows[0]["UK_POS"] == ""
    assert "private evidence" not in published
