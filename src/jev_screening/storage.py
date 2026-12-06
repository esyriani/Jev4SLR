"""Write one experiment bundle with an exclusive output directory."""

import csv
import io
from collections.abc import Iterable
from contextlib import contextmanager, suppress
from pathlib import Path

RESULT_FIELDS = (
    "run_id", "article_id", "timestamp_utc", "model_requested", "model_returned", "primitive",
    "probability_include", "probability_exclude", "native_noul", "native_choice", "native_confidence",
    "threshold", "decision", "latency_ms", "input_tokens", "output_tokens", "cost_usd", "status",
    "error_message", "protocol_file", "protocol_sha256", "request_timeout_seconds", "http_status",
    "response_id", "provider", "articles_file", "articles_sha256", "backend",
    "probability_maybe_include", "probability_maybe_exclude",
)


def csv_bytes(columns: tuple[str, ...], rows: Iterable[Iterable]) -> bytes:
    with io.StringIO(newline="") as buffer:
        writer = csv.writer(buffer)
        writer.writerow(columns)
        writer.writerows(rows)
        return buffer.getvalue().encode("utf-8")


@contextmanager
def new_artifacts(files: dict[Path, bytes], *, directory: Path | None = None):
    if directory is not None:
        directory.mkdir(parents=True, exist_ok=False)
    created = []
    try:
        for path, content in files.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as file:
                created.append(path)
                file.write(content)
        yield
    except BaseException:
        for path in reversed(created):
            with suppress(OSError):
                path.unlink()
        if directory is not None:
            with suppress(OSError):
                directory.rmdir()
        raise


def write_request(directory: Path, request_json: bytes) -> None:
    with new_artifacts({directory / "request.json": request_json}, directory=directory):
        pass


def write_result(directory: Path, response_json: bytes, result: dict) -> None:
    values = [result.get(field) for field in RESULT_FIELDS]
    with new_artifacts({directory / "response.json": response_json,
                        directory / "result.csv": csv_bytes(RESULT_FIELDS, [values])}):
        pass
