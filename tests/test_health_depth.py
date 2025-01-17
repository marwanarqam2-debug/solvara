"""Health depth: disk, WAL, database file, pragmas, error reports."""

from __future__ import annotations

import shutil
from collections import namedtuple
from pathlib import Path

import pytest

from solvara import ops_health
from solvara.store import Store
from tests.conftest import Runner

Usage = namedtuple("Usage", ["total", "used", "free"])


def _health(seeded: Runner) -> dict[str, object]:
    status, payload, _ = seeded("health")
    assert status == 0
    return payload["health"]  # type: ignore[index,return-value]


def _checks(health: dict[str, object]) -> dict[str, dict[str, str]]:
    return {c["name"]: c for c in health["checks"]}  # type: ignore[index,attr-defined,return-value]


def test_health_disk_and_file_facts(seeded: Runner, db_path: Path) -> None:
    health = _health(seeded)
    assert health["database_file_bytes"] == db_path.stat().st_size
    assert health["database_file_bytes"] == health["database_bytes"]
    assert health["wal_bytes"] == 0
    assert health["journal_bytes"] == 0
    assert int(health["disk_total_bytes"]) > 0  # type: ignore[arg-type]
    assert int(health["disk_free_bytes"]) > 0  # type: ignore[arg-type]
    assert 0 < int(health["disk_free_bp"]) <= 10000  # type: ignore[arg-type]
    assert health["sqlite_version"]
    assert health["encoding"] == "UTF-8"
    assert health["foreign_keys_enforced"] is True
    assert int(health["synchronous"]) > 0  # type: ignore[arg-type]
    assert health["busy_timeout_ms"] == 5000
    assert int(health["index_count"]) > 0  # type: ignore[arg-type]
    checks = _checks(health)
    for name in (
        "disk_space",
        "database_file",
        "wal",
        "fk_enforcement",
        "synchronous",
        "error_reports",
    ):
        assert checks[name]["status"] == "pass", checks[name]
    assert health["status"] == "ok"
    assert health["failed_checks"] == []


def test_health_counts_tracked_error_reports(seeded: Runner) -> None:
    assert seeded("site", "show", "NOPE-01")[0] == 1
    assert seeded("site", "show", "NOPE-02")[0] == 1
    health = _health(seeded)
    assert health["error_report_count"] == 2
    assert str(health["last_error_report"]).startswith("solvara-error-")
    assert _checks(health)["error_reports"]["status"] == "pass"
    # Tracked errors are information, not degradation.
    assert health["status"] == "ok"


def test_health_disk_pressure_warns_then_fails(
    seeded: Runner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        ops_health.shutil, "disk_usage", lambda path: Usage(10000, 9500, 500)
    )
    health = _health(seeded)  # 5% free: warn, still exit 0
    assert health["disk_free_bp"] == 500
    assert _checks(health)["disk_space"]["status"] == "warn"
    assert "disk_space" in health["warnings"]  # type: ignore[operator]
    status, payload, _ = seeded("health", "--strict")
    assert status == 1  # strict promotes the disk warning
    monkeypatch.setattr(
        ops_health.shutil, "disk_usage", lambda path: Usage(10000, 9950, 50)
    )
    status, payload, _ = seeded("health")  # 0.5% free: fail
    assert status == 1
    health = payload["health"]  # type: ignore[index]
    assert health["status"] == "degraded"
    assert "disk_space" in health["failed_checks"]


def test_health_disk_unavailable_warns_not_crashes(
    seeded: Runner, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(path: object) -> Usage:
        raise OSError("no such volume")

    monkeypatch.setattr(ops_health.shutil, "disk_usage", boom)
    health = _health(seeded)
    assert health["disk_total_bytes"] == 0
    assert _checks(health)["disk_space"]["status"] == "warn"
    assert "unavailable" in _checks(health)["disk_space"]["detail"]


def test_health_oversized_wal_warns(seeded: Runner, monkeypatch: pytest.MonkeyPatch) -> None:
    real = ops_health._file_bytes

    def fake(path: Path) -> int:
        if path.name.endswith("-wal"):
            return ops_health.WAL_WARN_BYTES + 1
        return real(path)

    monkeypatch.setattr(ops_health, "_file_bytes", fake)
    health = _health(seeded)
    assert health["wal_bytes"] == ops_health.WAL_WARN_BYTES + 1
    assert _checks(health)["wal"]["status"] == "warn"
    assert health["status"] == "ok"  # a warning, not degradation


def test_health_missing_database_file_fails(
    seeded: Runner, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = ops_health._file_bytes
    monkeypatch.setattr(
        ops_health, "_file_bytes", lambda p: 0 if p.suffix == ".db" else real(p)
    )
    status, payload, _ = seeded("health")
    assert status == 1
    health = payload["health"]  # type: ignore[index]
    assert _checks(health)["database_file"]["status"] == "fail"
    assert health["status"] == "degraded"


def test_health_fk_enforcement_off_fails(tmp_path: Path) -> None:
    with Store(tmp_path / "x.db") as store:
        store.migrate()
        store.conn.execute("PRAGMA foreign_keys = OFF")
        health = ops_health.health(store)
    assert health["foreign_keys_enforced"] is False
    assert _checks(health)["fk_enforcement"]["status"] == "fail"
    assert health["status"] == "degraded"


def test_health_synchronous_off_warns(tmp_path: Path) -> None:
    with Store(tmp_path / "x.db") as store:
        store.migrate()
        store.conn.execute("PRAGMA synchronous = OFF")
        health = ops_health.health(store)
    assert health["synchronous"] == 0
    assert _checks(health)["synchronous"]["status"] == "warn"


def test_health_text_line_shows_disk(seeded: Runner) -> None:
    status, _, text = seeded("health", as_json=False)
    assert status == 0
    assert "disk_free" in text and "%" in text


def test_metrics_carry_observability_counters(seeded: Runner) -> None:
    assert seeded("site", "show", "NOPE-01")[0] == 1
    status, payload, _ = seeded("metrics")
    assert status == 0
    metrics = payload["metrics"]  # type: ignore[index]
    assert metrics["error_report_count"] == 1
    assert 0 < metrics["disk_free_bp"] <= 10000
    assert metrics["wal_bytes"] == 0
    status, _, text = seeded("metrics", "--prometheus", as_json=False)
    assert status == 0
    assert "solvara_error_report_count 1" in text
    assert "solvara_disk_free_bp" in text


def test_disk_facts_helper(tmp_path: Path) -> None:
    total, used, free, free_bp = ops_health._disk_facts(tmp_path / "x.db")
    usage = shutil.disk_usage(tmp_path)
    assert total == usage.total
    assert free_bp == free * 10000 // total
    assert used + free <= total + usage.free  # reserved blocks may differ
