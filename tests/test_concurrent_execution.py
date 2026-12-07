import csv
import json
import signal
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from threading import Barrier, Event, Lock

import httpx
import pytest

from jev_screening import client, evaluation_reports as reports, execution, experiment_db as store, experiments
from jev_screening.cli import main
from jev_screening.execution_log import log_path
from jev_screening.mock_jev import MockJev


@pytest.fixture
def synthetic(research_database, tmp_path):
    def prepare(size=4):
        ids = [f"A{i:02d}" for i in range(size, 0, -1)]
        prompt = tmp_path / "protocol.txt"
        prompt.write_text("Assess whether this is a primary study of software reuse.", encoding="utf-8")
        with store.open_database(research_database) as db:
            db.execute("INSERT INTO Dataset VALUES ('synthetic', 'TEST')")
            db.executemany("INSERT INTO Articles VALUES (?, 'synthetic', ?, ?, ?, ?)",
                           [(key, key, f"An article about software and related topics {i}", *(["Included" if i % 2 else "Excluded"] * 2))
                            for i, key in enumerate(ids)])
            with store.transaction(db):
                store.register_sample(db, "sample", [(key, "INCLUDE" if i % 2 else "EXCLUDE") for i, key in enumerate(ids)],
                                      {"dataset": "TEST", "stratify_by": "screening", "actual_size": size})
            store.register_prompt(db, "TEST", "COT", prompt, prompt)
        return research_database, ids

    return prepare


def command(database, action, name, *options):
    return main([action, "--database", str(database), "--name", name, *options])


def run(database, name, *options):
    return command(database, "run", name, "--sample", "sample", "--dataset", "TEST", "--prompt", "COT",
                   "--primitive", "choice", "--mock", *options)


def use_handler(monkeypatch, handler):
    monkeypatch.setattr(execution, "MockJev", lambda: httpx.MockTransport(handler))


def events(database, event, name):
    rows = map(json.loads, log_path(database).read_text(encoding="utf-8").splitlines())
    return [row for row in rows if row["event"] == event and row["experiment_id"] == name]


def article_id(request):
    return json.loads(request.content)["state"]["title"]


def test_mock_integration_five_concurrency_levels(synthetic, monkeypatch, tmp_path):
    database, ordered = synthetic(18)
    original = MockJev()
    client_factory = client.connection_pool
    pools = []

    def open_pool(timeout, transport, *, size=None):
        connection = client_factory(timeout, transport, size=size)
        pools.append(connection)
        return connection

    monkeypatch.setattr(client, "connection_pool", open_pool)
    baseline = None
    metrics = (*reports.CONFUSION_FIELDS, *reports.METRIC_FIELDS)
    for limit in (1, 2, 4, 8, 16):
        name = f"mock-c{limit:02d}"
        first_wave = Barrier(limit, timeout=8)
        refill = Event()
        lock = Lock()
        active = set()
        peak = 0

        def respond(request):
            nonlocal peak
            key = article_id(request)
            with lock:
                assert key not in active
                active.add(key)
                peak = max(peak, len(active))
                assert peak <= limit
            try:
                with store.open_database(database, writable=False) as db:
                    attempt = experiments.selected_attempts(db, name)[key]
                    assert attempt["status"] == "running" and attempt["request_json"] == request.content
                    if key == ordered[limit]:
                        assert any(row["status"] == "ok" for row in experiments.selected_attempts(db, name).values())
                        refill.set()
                assert set(json.loads(request.content)["state"]) == {"title", "abstract"}
                assert "cookie" not in request.headers
                if key in ordered[:limit]:
                    first_wave.wait()
                if key == ordered[0] and limit > 1:
                    assert refill.wait(8), "A free slot must refill while the oldest request is blocked."
                response = original._respond(request)
                response.headers["Set-Cookie"] = "test_cookie=must_not_be_reused"
                return response
            finally:
                with lock:
                    active.remove(key)

        use_handler(monkeypatch, respond)
        assert run(database, name, "--concurrency", str(limit)) == 0
        output = tmp_path / f"{name}.csv"
        assert command(database, "export", name, "--output", str(output)) == 0
        with output.open(newline="", encoding="utf-8") as file:
            assert [row["article_id"] for row in csv.DictReader(file)] == ordered
        with store.open_database(database, writable=False) as db:
            predictions = experiments.selected_attempts(db, name)
            assert set(predictions) == set(ordered) and all(row["attempt_count"] == 1 for row in predictions.values())
            canonical = {key: (row["request_json"], row["response_json"]) for key, row in predictions.items()}
            summary = reports.evaluate(db, name).summary
            observed = canonical, {field: summary[field] for field in metrics}
        if baseline is None:
            baseline = observed
        assert observed == baseline

        [session] = events(database, "session_finished", name)
        completions = events(database, "attempt_completed", name)
        assert session["actual_maximum_in_flight"] == peak == limit
        assert session["configured_concurrency"] == limit and session["accepted_predictions"] == len(ordered)
        assert session["input_tokens"] == session["output_tokens"] == session["cost_usd"] == "0"
        assert session["accepted_predictions_per_second"] == pytest.approx(len(ordered) / session["wall_seconds"])
        assert session["requests_per_second"] == session["accepted_predictions_per_second"]
        assert session["mean_in_flight"] <= limit and session["initialization_seconds"] >= 0
        assert len(completions) == len(ordered) == len(events(database, "attempt_dispatched", name))
        assert all(r["queueing_seconds"] >= 0 and r["article_processing_seconds"] * 1000 >= r["http_latency_ms"]
                   and r["article_end_to_end_seconds"] >= r["article_processing_seconds"]
                   and r["request_started_utc"] <= r["request_completed_utc"] for r in completions)
        for row in completions:
            points = row["offsets_seconds"]
            ordered_points = [points[key] for key in (
                "eligible", "registration_start", "registration_commit", "submission", "worker_start",
                "http_start", "http_end", "worker_finish", "retrieval", "persistence_start", "persistence_commit")]
            assert ordered_points == sorted(ordered_points)
        operation_counts = session["transaction_counts"]
        assert 1 <= operation_counts["registration"] <= len(ordered)
        assert 1 <= operation_counts["persistence"] <= len(ordered)
        if limit > 1:
            assert operation_counts["registration"] < len(ordered)
            assert completions[0]["article_id"] != ordered[0]
            assert refill.is_set()
        assert len(pools) == (1, 2, 4, 8, 16).index(limit) + 1 and pools[-1].is_closed
        print(f"Mock concurrency {limit:2}: peak={peak:2} accepted={len(ordered)} wall={session['wall_seconds']:.3f}s "
              f"throughput={session['accepted_predictions_per_second']:.1f}/s")

    first = events(database, "session_finished", "mock-c01")[0]
    assert command(database, "resume", "mock-c01", "--dry-run", "--concurrency", "16") == 0
    assert command(database, "resume", "mock-c01", "--concurrency", "16") == 0
    resumed = events(database, "session_finished", "mock-c01")[-1]
    assert resumed["session_id"] != first["session_id"] and resumed["experiment_input_sha256"] == first["experiment_input_sha256"]
    assert resumed["configured_concurrency"] == 16 and resumed["dispatched_attempts"] == 0


def test_concurrent_retry_rate_limit_timeout_and_exhaustion(synthetic, monkeypatch):
    database, ordered = synthetic()
    original = MockJev()
    calls = Counter()
    in_flight = set()
    lock = Lock()
    effective_delay = experiments._retry_delay
    recorded_delays = []

    def retry_delay(attempt, outcome):
        recorded_delays.append(effective_delay(attempt, outcome))
        return 0  # Exercise scheduling deterministically without waiting on simulated backoff.

    def respond(request):
        key = article_id(request)
        with lock:
            assert key not in in_flight
            in_flight.add(key)
            calls[key] += 1
        try:
            if key == ordered[0] and calls[key] == 1:
                return httpx.Response(429, json={"error": "limit"}, headers={"Retry-After": "7", "x-openrouter-cache-status": "MISS"})
            if key == ordered[1] and calls[key] == 1:
                raise httpx.ReadTimeout("test timeout", request=request)
            if key in ordered[2:]:
                return httpx.Response(503 if key == ordered[2] else 400, json={"error": "test failure"})
            return original._respond(request)
        finally:
            with lock:
                in_flight.remove(key)

    use_handler(monkeypatch, respond)
    monkeypatch.setattr(experiments, "_retry_delay", retry_delay)
    assert run(database, "retry", "--max-attempts", "2", "--concurrency", "16") == 1
    assert [calls[key] for key in ordered] == [2, 2, 2, 1]
    assert sorted(recorded_delays) == [1, 1, 7]
    [session] = events(database, "session_finished", "retry")
    assert session["accepted_predictions"] == 2 and session["failed_attempts"] == 5 and session["retries"] == 3
    assert session["rate_limit_responses"] == session["transport_timeouts"] == 1
    assert session["timed_requests"] == 7 and session["actual_maximum_in_flight"] <= len(ordered)
    [limited] = [row for row in events(database, "attempt_completed", "retry") if row["http_status"] == 429]
    assert limited["retry_after_seconds"] == 7 and limited["cache_headers"] == {"x-openrouter-cache-status": "MISS"}
    assert command(database, "resume", "retry", "--concurrency", "2") == 1
    assert [calls[key] for key in ordered] == [2, 2, 2, 1]
    with store.open_database(database, writable=False) as db:
        records = experiments.selected_attempts(db, "retry")
        assert [records[key]["status"] for key in ordered] == ["ok", "ok", "error", "error"]
        assert db.execute("SELECT COUNT(*) FROM jev_attempts WHERE http_status = 429 AND response_json IS NOT NULL").fetchone()[0] == 1


def test_sigint_drains_dispatched_requests_and_resumes_at_new_concurrency(synthetic, monkeypatch):
    database, ordered = synthetic()
    original = MockJev()
    barrier = Barrier(2, timeout=6)
    stop_received = Event()
    calls = Counter()
    previous_signal = signal.getsignal(signal.SIGINT)

    def respond(request):
        key = article_id(request)
        calls[key] += 1
        barrier.wait()
        return original._respond(request)

    finish_attempt = experiments._finish_attempt

    def interrupt_during_persistence(db, *args):
        assert db.in_transaction
        finish_attempt(db, *args)
        if not stop_received.is_set():
            stop = signal.getsignal(signal.SIGINT)
            assert stop is not previous_signal
            stop(signal.SIGINT, None)
            stop_received.set()

    use_handler(monkeypatch, respond)
    monkeypatch.setattr(experiments, "_finish_attempt", interrupt_during_persistence)
    assert run(database, "interrupt", "--concurrency", "2") == 130
    assert signal.getsignal(signal.SIGINT) == previous_signal
    assert calls == {key: 1 for key in ordered[:2]}
    with store.open_database(database, writable=False) as db:
        assert all(row["status"] == "ok" for row in experiments.selected_attempts(db, "interrupt").values())

    def resume(request):
        calls[article_id(request)] += 1
        return original._respond(request)

    use_handler(monkeypatch, resume)
    assert command(database, "resume", "interrupt", "--concurrency", "8") == 0
    assert calls == {key: 1 for key in ordered}
    before, after = events(database, "session_finished", "interrupt")
    assert before["interrupted"] and before["accepted_predictions"] == before["actual_maximum_in_flight"] == 2
    assert after["configured_concurrency"] == 8 and after["accepted_predictions"] == 2
    assert before["experiment_input_sha256"] == after["experiment_input_sha256"]


def test_registration_rollback_dispatches_no_uncommitted_requests(synthetic, monkeypatch, capsys):
    database, ordered = synthetic()
    insert = experiments._start_attempt

    def fail_second(db, experiment_id, article, attempt, body):
        insert(db, experiment_id, article, attempt, body)
        if article == ordered[1]:
            raise sqlite3.OperationalError("registration write failed")

    monkeypatch.setattr(experiments, "_start_attempt", fail_second)
    use_handler(monkeypatch, lambda request: pytest.fail("Dispatched before the committed registration"))
    assert run(database, "register-failure", "--concurrency", "2") == 1
    assert "registration write failed" in capsys.readouterr().err
    with store.open_database(database, writable=False) as db:
        assert not experiments.selected_attempts(db, "register-failure")


def test_interruption_after_registration_and_before_dispatch_preserves_attempt_budget(synthetic, monkeypatch):
    database, ordered = synthetic()
    submit = experiments.ThreadPoolExecutor.submit

    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(experiments.ThreadPoolExecutor, "submit", interrupted)
    use_handler(monkeypatch, lambda request: pytest.fail("An interrupted registration sent an HTTP request."))
    assert run(database, "between-registration-and-dispatch", "--concurrency", "2") == 130
    with store.open_database(database, writable=False) as db:
        pending = experiments.selected_attempts(db, "between-registration-and-dispatch")
        assert pending.keys() == set(ordered[:2])
        assert all(row["status"] == "running" and row["attempt"] == 1 for row in pending.values())
    monkeypatch.setattr(experiments.ThreadPoolExecutor, "submit", submit)
    use_handler(monkeypatch, MockJev()._respond)
    assert command(database, "resume", "between-registration-and-dispatch", "--concurrency", "2") == 0
    with store.open_database(database, writable=False) as db:
        accepted = experiments.selected_attempts(db, "between-registration-and-dispatch")
        assert [accepted[key]["attempt"] for key in ordered] == [2, 2, 1, 1]
        assert all(row["status"] == "ok" for row in accepted.values())


def test_persistence_rollback_applies_backpressure_and_is_recoverable(synthetic, monkeypatch, capsys):
    database, ordered = synthetic()
    original = MockJev()
    calls = Counter()
    barrier = Barrier(2, timeout=6)
    persistence_started = Event()
    other_response_ready = Event()
    complete = experiments._finish_attempt

    def initial_response(request):
        key = article_id(request)
        assert key in ordered[:2]
        calls[key] += 1
        barrier.wait()
        if key == ordered[1]:
            assert persistence_started.wait(6)
            other_response_ready.set()
        return original._respond(request)

    def failed_write(db, *args):
        complete(db, *args)
        assert db.in_transaction
        persistence_started.set()
        assert other_response_ready.wait(6)
        assert calls.keys() == set(ordered[:2])
        raise sqlite3.OperationalError("response write failed")

    use_handler(monkeypatch, initial_response)
    monkeypatch.setattr(experiments, "_finish_attempt", failed_write)
    assert run(database, "persist-failure", "--concurrency", "2") == 1
    assert "response write failed" in capsys.readouterr().err
    with store.open_database(database, writable=False) as db:
        attempts = experiments.selected_attempts(db, "persist-failure")
        assert attempts.keys() == set(ordered[:2])
        assert all(row["status"] == "running" and row["response_json"] is None for row in attempts.values())

    monkeypatch.setattr(experiments, "_finish_attempt", complete)
    use_handler(monkeypatch, original._respond)
    assert command(database, "resume", "persist-failure", "--concurrency", "2") == 0
    with store.open_database(database, writable=False) as db:
        accepted = experiments.selected_attempts(db, "persist-failure")
        assert sorted(row["attempt_count"] for row in accepted.values()) == [1, 1, 2, 2]
        assert all(row["status"] == "ok" for row in accepted.values())


def test_invalid_concurrency_cli_is_rejected(synthetic, capsys):
    database, _ = synthetic()
    for value in ("0", "1.2", "many"):
        with pytest.raises(SystemExit) as result:
            run(database, "invalid", "--concurrency", value)
        assert result.value.code == 2 and "Concurrency must be a positive integer" in capsys.readouterr().err, value
    assert not log_path(database).exists()
    with store.open_database(database, writable=False) as db:
        assert db.execute("SELECT count(*) FROM jev_experiments").fetchone()[0] == 0


def test_retry_after_http_date_and_invalid_values():
    now = datetime(2026, 12, 7, 12, tzinfo=timezone.utc)
    assert client.retry_after_seconds("Mon, 07 Dec 2026 12:00:09 GMT", now=now) == 9
    assert client.retry_after_seconds("Mon, 07 Dec 2026 11:59:59 GMT", now=now) == 0
    assert client.retry_after_seconds("-1") is None
    assert client.retry_after_seconds("invalid") is None
