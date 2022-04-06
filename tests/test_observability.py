"""Structured logging, health depth, and operational metrics."""

from __future__ import annotations

import json
import logging

import pytest

from solvara import observability
from tests.conftest import Runner


def test_json_logging_records_success_and_error(
    seeded: Runner, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("SOLVARA_LOG", "json")
    assert seeded("site", "list", as_json=False)[0] == 0
    status, payload, _ = seeded("site", "show", "NOPE-01", as_json=False)
    assert status == 1
    err = capsys.readouterr().err
    records = [json.loads(line) for line in err.splitlines() if line.startswith("{")]
    assert records, err
    success = [r for r in records if r["command"] == "site list"]
    failure = [r for r in records if r["command"] == "site show"]
    assert success and success[-1]["status"] == 0
    assert success[-1]["actor"] == "ops.lead"
    assert success[-1]["duration_ms"] >= 0
    assert failure and failure[-1]["status"] == 1
    assert failure[-1]["error"] == "site_not_found"


def test_logging_disabled_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SOLVARA_LOG", raising=False)
    assert observability.logging_enabled() is False
    assert observability.configure_logging() is False
    observability.log_command("site list", "ops.lead", 0, 0.0)  # no-op, no raise


def test_json_formatter_merges_fields() -> None:
    formatter = observability.JsonFormatter()
    record = logging.LogRecord("solvara", logging.INFO, __file__, 1, "command", (), None)
    record.fields = {"command": "health", "status": 0}  # type: ignore[attr-defined]
    payload = json.loads(formatter.format(record))
    assert payload == {
        "level": "info",
        "logger": "solvara",
        "event": "command",
        "command": "health",
        "status": 0,
    }


def test_health_and_metrics_depth(seeded: Runner) -> None:
    status, payload, _ = seeded("health")
    assert status == 0
    health = payload["health"]  # type: ignore[index]
    assert health["status"] == "ok"
    assert health["integrity"] == "ok"
    assert health["foreign_key_violations"] == 0
    assert health["schema_version"] == health["schema_expected"]
    assert health["database_bytes"] > 0
    assert health["last_audit_at"] is not None
    assert health["counts"]["assets"] == 2
    status, payload, _ = seeded("metrics")
    assert status == 0
    metrics = payload["metrics"]  # type: ignore[index]
    assert metrics["sites_operating"] == 1
    assert metrics["assets_operating"] == 2
    assert metrics["operating_rated_w"] == 750_000
    assert metrics["open_outages"] == 0
    assert metrics["overdue_billing_periods"] == 0
    assert metrics["decommissioning_in_progress"] == 0
    assert metrics["audit_entries"] > 0
