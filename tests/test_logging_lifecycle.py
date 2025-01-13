"""Command lifecycle logging: start/finish pairs, outcomes, log file."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from solvara import observability
from tests.conftest import Runner


def _records(text: str) -> list[dict[str, object]]:
    return [json.loads(line) for line in text.splitlines() if line.startswith("{")]


def test_lifecycle_pair_shares_command_id(seeded: Runner, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOLVARA_LOG", "json")
    status, _, text = seeded("--request-id", "life-1", "site", "list", as_json=False)
    assert status == 0
    records = [r for r in _records(text) if r.get("command_id") == "life-1"]
    started = [r for r in records if r["event"] == "command_started"]
    finished = [r for r in records if r["event"] == "command"]
    assert len(started) == len(finished) == 1
    assert started[0]["phase"] == "started"
    assert started[0]["command"] == "site list"
    assert started[0]["actor"] == "ops.lead"
    assert finished[0]["phase"] == "finished"
    assert finished[0]["outcome"] == "success"
    assert finished[0]["status"] == 0
    assert finished[0]["request_id"] == "life-1"
    assert float(finished[0]["duration_ms"]) >= 0  # type: ignore[arg-type]


def test_outcome_words_for_negative_and_error(
    seeded: Runner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SOLVARA_LOG", "json")
    status, _, text = seeded("site", "show", "NOPE-01", as_json=False)
    assert status == 1
    finished = [r for r in _records(text) if r["event"] == "command"][-1]
    assert finished["outcome"] == "negative"
    assert finished["error"] == "site_not_found"
    status, _, text = seeded("--request-id", "bad id!", "site", "list", as_json=False)
    assert status == 2
    finished = [r for r in _records(text) if r["event"] == "command"][-1]
    assert finished["outcome"] == "error"
    assert observability.outcome_for_status(0) == "success"
    assert observability.outcome_for_status(1) == "negative"
    assert observability.outcome_for_status(2) == "error"


def test_log_event_carries_command_id(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("SOLVARA_LOG", "json")
    assert observability.configure_logging() is True
    token = observability.set_request_id("evt-9")
    try:
        observability.log_event("checkpoint", rows=2)
    finally:
        observability.reset_request_id(token)
    record = _records(capsys.readouterr().err)[-1]
    assert record["command_id"] == record["request_id"] == "evt-9"


def test_formatter_survives_unserialisable_fields_and_exceptions() -> None:
    formatter = observability.JsonFormatter()
    record = logging.LogRecord("solvara", logging.ERROR, __file__, 1, "boom", (), None)
    record.fields = {"path": Path("/tmp/x.db")}  # type: ignore[attr-defined]
    try:
        raise ValueError("kaput")
    except ValueError:
        import sys

        record.exc_info = sys.exc_info()
    payload = json.loads(formatter.format(record))
    assert payload["path"] == "/tmp/x.db"
    assert payload["exception"] == "ValueError"
    assert payload["exception_message"] == "kaput"


def test_rotating_log_file_mirrors_records(
    seeded: Runner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log_file = tmp_path / "solvara.log"
    monkeypatch.setenv("SOLVARA_LOG", "json")
    monkeypatch.setenv("SOLVARA_LOG_FILE", str(log_file))
    monkeypatch.setenv("SOLVARA_LOG_MAX_BYTES", "not-a-number")  # falls back, never fails
    status, _, _ = seeded("--request-id", "file-1", "site", "list", as_json=False)
    assert status == 0
    for handler in logging.getLogger("solvara").handlers:
        handler.flush()
    records = _records(log_file.read_text())
    assert [r["event"] for r in records if r.get("command_id") == "file-1"] == [
        "command_started",
        "command",
    ]
    # Removing the setting detaches the file handler on next configure.
    monkeypatch.delenv("SOLVARA_LOG_FILE")
    assert observability.configure_logging() is True
    assert not any(
        getattr(h, "_solvara_log_file", None) for h in logging.getLogger("solvara").handlers
    )


def test_unopenable_log_file_does_not_fail_command(
    seeded: Runner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SOLVARA_LOG", "json")
    monkeypatch.setenv("SOLVARA_LOG_FILE", str(tmp_path / "nope" / "x.log"))
    status, _, text = seeded("site", "list", as_json=False)
    assert status == 0
    assert _records(text)  # stderr logging still worked
    monkeypatch.delenv("SOLVARA_LOG_FILE")
    observability.configure_logging()


def test_health_checked_event_is_correlated(
    seeded: Runner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SOLVARA_LOG", "json")
    status, _, text = seeded("--request-id", "health-1", "health", as_json=False)
    assert status == 0
    events = [r for r in _records(text) if r["event"] == "health_checked"]
    assert events and events[-1]["command_id"] == "health-1"
    assert events[-1]["health_status"] == "ok"
    assert events[-1]["failed_checks"] == []


def test_schema_migration_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from solvara.schema import SCHEMA_VERSION
    from solvara.store import Store

    monkeypatch.setenv("SOLVARA_LOG", "json")
    observability.configure_logging()
    with Store(tmp_path / "fresh.db") as store:
        store.migrate()
        store.migrate()  # second call is a no-op and logs nothing
    events = [r for r in _records(capsys.readouterr().err) if r["event"] == "schema_migrated"]
    assert len(events) == 1
    assert events[0]["from_version"] == 0
    assert events[0]["to_version"] == SCHEMA_VERSION
