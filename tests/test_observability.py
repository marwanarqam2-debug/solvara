"""Structured logging, health depth, and operational metrics."""

from __future__ import annotations

import json
import logging

import pytest

from solvara import observability
from tests.conftest import Runner


def test_json_logging_records_success_and_error(
    seeded: Runner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SOLVARA_LOG", "json")
    status, _, out = seeded("site", "list", as_json=False)
    assert status == 0
    status, payload, err_text = seeded("site", "show", "NOPE-01", as_json=False)
    assert status == 1
    err = out + err_text
    records = [json.loads(line) for line in err.splitlines() if line.startswith("{")]
    assert records, err
    success = [
        r for r in records if r.get("command") == "site list" and r["event"] == "command"
    ]
    failure = [
        r for r in records if r.get("command") == "site show" and r["event"] == "command"
    ]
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
    assert payload.pop("ts").endswith("Z")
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


def test_request_id_correlates_log_and_error_payload(
    seeded: Runner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SOLVARA_LOG", "json")
    # The runner puts global options first; a request id is one.
    status, _, text = seeded("--request-id", "cron-42", "site", "show", "NOPE-01", as_json=False)
    assert status == 1
    # The text error carries the same id as the structured log line.
    assert "error [site_not_found]" in text
    assert "(request_id cron-42)" in text
    records = [json.loads(line) for line in text.splitlines() if line.startswith("{")]
    failure = [
        r for r in records if r.get("command") == "site show" and r["event"] == "command"
    ][-1]
    assert failure["request_id"] == "cron-42"
    assert failure["level"] == "warning"
    assert failure["ts"].endswith("Z")
    assert observability.current_request_id() == ""


def test_request_id_from_environment_and_minted(
    seeded: Runner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SOLVARA_LOG", "json")
    monkeypatch.setenv("SOLVARA_REQUEST_ID", "wrapper.7")
    status, _, text = seeded("site", "list", as_json=False)
    assert status == 0
    records = [json.loads(line) for line in text.splitlines() if line.startswith("{")]
    assert records[-1]["request_id"] == "wrapper.7"
    monkeypatch.delenv("SOLVARA_REQUEST_ID")
    status, _, text = seeded("site", "list", as_json=False)
    assert status == 0
    records = [json.loads(line) for line in text.splitlines() if line.startswith("{")]
    minted = records[-1]["request_id"]
    assert len(minted) == 16 and observability.valid_request_id(minted)


def test_invalid_request_id_refused_before_command(
    seeded: Runner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SOLVARA_LOG", "json")
    status, _, text = seeded("--request-id", "bad id!", "site", "list", as_json=False)
    assert status == 2
    assert "error [bad_request_id]" in text
    records = [json.loads(line) for line in text.splitlines() if line.startswith("{")]
    assert records[-1]["level"] == "error"
    assert records[-1]["error"] == "bad_request_id"
    assert "request_id" not in records[-1]


def test_resolve_request_id_precedence(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOLVARA_REQUEST_ID", "from-env")
    assert observability.resolve_request_id("explicit") == "explicit"
    assert observability.resolve_request_id("") == "from-env"
    monkeypatch.delenv("SOLVARA_REQUEST_ID")
    assert observability.valid_request_id(observability.resolve_request_id(None))
    with pytest.raises(ValueError, match="request id"):
        observability.resolve_request_id("-leading-dash")
    with pytest.raises(ValueError, match="request id"):
        observability.resolve_request_id("x" * 65)


def test_log_event_carries_bound_request_id(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("SOLVARA_LOG", "json")
    assert observability.configure_logging() is True
    token = observability.set_request_id("evt-1")
    try:
        observability.log_event("checkpoint", rows=3)
    finally:
        observability.reset_request_id(token)
    assert observability.current_request_id() == ""
    record = json.loads(capsys.readouterr().err.strip().splitlines()[-1])
    assert record["event"] == "checkpoint"
    assert record["request_id"] == "evt-1"
    assert record["rows"] == 3


def test_health_checks_and_warnings(seeded: Runner) -> None:
    status, payload, _ = seeded("health")
    assert status == 0
    health = payload["health"]  # type: ignore[index]
    checks = {c["name"]: c for c in health["checks"]}
    assert set(checks) == {
        "integrity",
        "foreign_keys",
        "schema",
        "journal_mode",
        "freelist",
        "audit_trail",
        "disk_space",
        "database_file",
        "wal",
        "fk_enforcement",
        "synchronous",
        "error_reports",
    }
    assert all(c["status"] == "pass" for c in checks.values())
    assert health["failed_checks"] == []
    assert health["warnings"] == []
    assert health["table_count"] > 100
    assert health["total_rows"] >= health["counts"]["assets"]
    assert health["audit_entries"] > 0
    assert health["checked_at"].endswith("Z")


def test_metrics_depth(seeded: Runner) -> None:
    status, payload, _ = seeded("metrics")
    assert status == 0
    metrics = payload["metrics"]  # type: ignore[index]
    assert metrics["sites_total"] == 1
    assert metrics["assets_total"] == 2
    assert metrics["sites_by_status"] == {"operating": 1}
    assert metrics["assets_by_status"] == {"operating": 2}
    assert metrics["open_critical_faults"] == 0
    assert metrics["overdue_work_orders"] == 0
    assert metrics["permits_expiring_7d"] == 0
    assert metrics["estimated_readings"] == 0
    assert metrics["settlements_draft"] == 0
    assert metrics["settlements_partial"] == 0
    assert metrics["users_total"] == 0
    assert metrics["audit_entries_24h"] == metrics["audit_entries"]
    assert metrics["database_bytes"] > 0
    assert metrics["schema_version"] > 0
    assert metrics["total_rows"] > 0


def test_health_strict_promotes_warnings(seeded: Runner) -> None:
    # The seeded fleet is healthy with no warnings, so strict passes.
    status, payload, _ = seeded("health", "--strict")
    assert status == 0
    assert payload["health"]["warnings"] == []  # type: ignore[index]


def test_metrics_prometheus_exposition(seeded: Runner) -> None:
    status, _, text = seeded("metrics", "--prometheus", as_json=False)
    assert status == 0
    assert "# TYPE solvara_sites_operating gauge" in text
    assert "solvara_sites_operating 1" in text
    assert 'solvara_assets{status="operating"} 2' in text
    assert "solvara_operating_rated_w 750000" in text


def test_prometheus_text_skips_non_numeric() -> None:
    from solvara.ops_health import prometheus_text

    text = prometheus_text(
        {"open_faults": 2, "note": "hi", "sites_by_status": {"operating": 1, "planned": 0}}
    )
    assert "solvara_open_faults 2" in text
    assert "note" not in text
    assert 'solvara_sites{status="planned"} 0' in text
    assert text.endswith("\n")


def test_error_payload_carries_request_id(seeded: Runner) -> None:
    status, payload, _ = seeded("--request-id", "req-9", "site", "show", "NOPE-01")
    assert status == 1
    assert payload["request_id"] == "req-9"  # type: ignore[index]
    assert payload["error"] == "site_not_found"  # type: ignore[index]
