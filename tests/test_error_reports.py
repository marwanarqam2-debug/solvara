"""Structured error/crash reports written on typed errors."""

from __future__ import annotations

import json
import os
import stat
import time
from pathlib import Path

import pytest

from solvara import error_reports
from solvara.schema import SCHEMA_VERSION
from tests.conftest import Runner


def _reports(db_path: Path) -> list[Path]:
    directory = db_path.with_name(db_path.name + ".errors")
    return sorted(directory.glob("solvara-error-*.json")) if directory.exists() else []


def test_typed_error_writes_report_beside_db(seeded: Runner, db_path: Path) -> None:
    status, payload, _ = seeded("--request-id", "rep-1", "site", "show", "NOPE-01")
    assert status == 1
    assert payload["error"] == "site_not_found"  # type: ignore[index]
    report_path = Path(payload["error_report"])  # type: ignore[index,arg-type]
    assert report_path.parent == db_path.with_name(db_path.name + ".errors")
    assert report_path in _reports(db_path)
    report = json.loads(report_path.read_text())
    assert report["kind"] == "error"
    assert report["error"] == "site_not_found"
    assert report["exception"] == "NotFoundError"
    assert "traceback" not in report  # typed refusals are not crashes
    assert report["command"] == "site show"
    assert report["actor"] == "ops.lead"
    assert report["command_id"] == report["request_id"] == "rep-1"
    assert report["exit_status"] == 1
    assert report["database"] == db_path.name  # basename only, no layout leak
    assert report["schema_expected"] == SCHEMA_VERSION
    assert report["ts"].endswith("Z")
    assert float(report["duration_ms"]) >= 0
    assert stat.S_IMODE(report_path.stat().st_mode) == 0o600


def test_success_writes_no_report(seeded: Runner, db_path: Path) -> None:
    before = _reports(db_path)
    assert seeded("site", "list")[0] == 0
    assert _reports(db_path) == before


def test_report_dir_override_flag_and_env(
    seeded: Runner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    flagged = tmp_path / "flagged"
    status, payload, _ = seeded(
        "--error-report-dir", str(flagged), "site", "show", "NOPE-01"
    )
    assert status == 1
    assert Path(payload["error_report"]).parent == flagged  # type: ignore[index,arg-type]
    from_env = tmp_path / "from-env"
    monkeypatch.setenv("SOLVARA_ERROR_REPORT_DIR", str(from_env))
    status, payload, _ = seeded("site", "show", "NOPE-01")
    assert status == 1
    assert Path(payload["error_report"]).parent == from_env  # type: ignore[index,arg-type]
    # The flag still wins over the environment.
    status, payload, _ = seeded(
        "--error-report-dir", str(flagged), "site", "show", "NOPE-01"
    )
    assert Path(payload["error_report"]).parent == flagged  # type: ignore[index,arg-type]


def test_reports_can_be_disabled(
    seeded: Runner, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SOLVARA_ERROR_REPORTS", "off")
    status, payload, _ = seeded("site", "show", "NOPE-01")
    assert status == 1
    assert "error_report" not in payload  # type: ignore[operator]
    assert _reports(db_path) == []
    assert error_reports.reports_enabled() is False


def test_unwritable_report_dir_never_masks_error(
    seeded: Runner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("a file, not a directory")
    monkeypatch.setenv("SOLVARA_ERROR_REPORT_DIR", str(blocker / "reports"))
    status, payload, _ = seeded("site", "show", "NOPE-01")
    assert status == 1
    assert payload["error"] == "site_not_found"  # type: ignore[index]
    assert "error_report" not in payload  # type: ignore[operator]


def test_retention_keeps_newest_reports(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOLVARA_ERROR_REPORT_KEEP", "3")
    directory = tmp_path / "reports"
    written = []
    for index in range(5):
        path = error_reports.write_error_report(
            command="site show",
            actor="ops.lead",
            request_id=f"keep-{index}",
            error_code="site_not_found",
            message="nope",
            exit_status=1,
            started=time.monotonic(),
            db_path=tmp_path / "fleet.db",
            explicit_dir=str(directory),
        )
        assert path is not None
        # Distinct mtimes so "newest" is unambiguous on coarse clocks.
        os.utime(path, (1_700_000_000 + index, 1_700_000_000 + index))
        written.append(path)
    remaining = sorted(directory.glob("solvara-error-*.json"))
    assert len(remaining) == 3
    assert written[-1] in remaining
    assert written[0] not in remaining


def test_unexpected_crash_is_tracked_with_traceback(seeded: Runner, db_path: Path) -> None:
    # Drive the real command funnel with a handler that raises, the
    # way a domain bug would surface in production.
    import argparse

    from solvara import cli

    args = argparse.Namespace(
        db=str(db_path),
        actor="ops.lead",
        json=True,
        error_report_dir="",
        command="site",
        site_action="list",
    )

    def handler(ns: argparse.Namespace, store: object) -> None:
        raise RuntimeError("injected crash")

    status = cli._run(args, handler, time.monotonic(), "crash-1")  # type: ignore[arg-type]
    assert status == 2
    reports = _reports(db_path)
    assert reports
    report = json.loads(reports[-1].read_text())
    assert report["kind"] == "crash"
    assert report["error"] == "internal_error"
    assert report["exception"] == "RuntimeError"
    assert any("injected crash" in line for line in report["traceback"])
    assert report["command_id"] == "crash-1"


def test_bad_request_id_also_tracked(seeded: Runner, db_path: Path) -> None:
    status, payload, _ = seeded("--request-id", "bad id!", "site", "list")
    assert status == 2
    assert payload["error"] == "bad_request_id"  # type: ignore[index]
    report = json.loads(Path(payload["error_report"]).read_text())  # type: ignore[index,arg-type]
    assert report["error"] == "bad_request_id"
    assert report["command_id"] == ""


def test_text_error_mentions_report(seeded: Runner) -> None:
    status, _, text = seeded("site", "show", "NOPE-01", as_json=False)
    assert status == 1
    assert "error [site_not_found]" in text
    assert "[report " in text and ".errors" in text
