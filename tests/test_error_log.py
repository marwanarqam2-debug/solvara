"""Persistent error log: append, inspect via CLI, health surfacing."""

from __future__ import annotations

import json
import stat
import time
from pathlib import Path

import pytest

from solvara import error_log, error_reports
from tests.conftest import Runner


def _fail(run: Runner, code: str = "NOPE-01", request_id: str = "") -> dict:  # type: ignore[type-arg]
    argv = ["--request-id", request_id] if request_id else []
    status, payload, _ = run(*argv, "site", "show", code)
    assert status == 1
    return payload  # type: ignore[return-value]


def test_failed_command_appends_log_entry(seeded: Runner, db_path: Path) -> None:
    payload = _fail(seeded, request_id="log-1")
    directory = db_path.with_name(db_path.name + ".errors")
    entries, corrupt = error_log.read_entries(directory)
    assert corrupt == 0
    assert len(entries) == 1
    entry = entries[0]
    assert entry["error"] == "site_not_found"
    assert entry["kind"] == "error"
    assert entry["command"] == "site show"
    assert entry["request_id"] == "log-1"
    assert entry["report_file"] == Path(payload["error_report"]).name
    assert "traceback" not in entry
    assert stat.S_IMODE(error_log.log_path(directory).stat().st_mode) == 0o600


def test_success_appends_nothing(seeded: Runner, db_path: Path) -> None:
    assert seeded("site", "list")[0] == 0
    directory = db_path.with_name(db_path.name + ".errors")
    assert error_log.read_entries(directory) == ([], 0)
    assert not error_log.log_path(directory).exists()


def test_errors_list_filters_and_limits(seeded: Runner) -> None:
    _fail(seeded, request_id="a-1")
    _fail(seeded, code="NOPE-02", request_id="a-2")
    status, payload, _ = seeded("errors", "list")
    assert status == 0
    assert payload["count"] == 2  # type: ignore[index]
    assert [e["request_id"] for e in payload["errors"]] == ["a-1", "a-2"]  # type: ignore[index]
    status, payload, _ = seeded("errors", "list", "--limit", "1")
    assert [e["request_id"] for e in payload["errors"]] == ["a-2"]  # type: ignore[index]
    status, payload, _ = seeded("errors", "list", "--code", "site_not_found", "--kind", "error")
    assert payload["count"] == 2  # type: ignore[index]
    status, payload, _ = seeded("errors", "list", "--kind", "crash")
    assert payload["count"] == 0  # type: ignore[index]
    status, payload, _ = seeded("errors", "list", "--command", "asset show")
    assert payload["count"] == 0  # type: ignore[index]
    status, _, text = seeded("errors", "list", as_json=False)
    assert status == 0 and "site_not_found" in text


def test_errors_show_by_request_id_prefix_and_missing(seeded: Runner) -> None:
    _fail(seeded, request_id="show-me")
    status, payload, _ = seeded("errors", "list")
    report_id = payload["errors"][0]["report_id"]  # type: ignore[index]
    for needle in ("show-me", report_id, report_id[:6]):
        status, payload, _ = seeded("errors", "show", needle)
        assert status == 0, needle
        entry = payload["error_entry"]  # type: ignore[index]
        assert entry["report_id"] == report_id
        assert entry["report_available"] is True
        assert entry["report"]["error"] == "site_not_found"
    status, payload, _ = seeded("errors", "show", "no-such-entry")
    assert status == 1
    assert payload["error"] == "error_entry_not_found"  # type: ignore[index]


def test_errors_summary_counts_and_crash_exit(seeded: Runner, db_path: Path) -> None:
    status, payload, _ = seeded("errors", "summary")
    assert status == 0
    assert payload["error_summary"]["total"] == 0  # type: ignore[index]
    _fail(seeded)
    _fail(seeded, code="NOPE-02")
    status, payload, _ = seeded("errors", "summary")
    assert status == 0  # typed refusals alone do not alert
    summary = payload["error_summary"]  # type: ignore[index]
    assert summary["total"] == 2
    assert summary["crashes"] == 0
    assert summary["by_code"] == {"site_not_found": 2}
    assert summary["by_command"] == {"site show": 2}
    assert summary["last_error"] == "site_not_found"
    # A crash on record flips the summary to exit 1 for wrappers.
    error_reports.write_error_report(
        command="site list",
        actor="ops.lead",
        request_id="crash-1",
        error_code="internal_error",
        message="boom",
        exit_status=2,
        started=time.monotonic(),
        db_path=db_path,
        exc=RuntimeError("boom"),
    )
    status, payload, text = seeded("errors", "summary", as_json=False)
    assert status == 1
    assert "1 crashes" in text
    status, payload, _ = seeded("errors", "summary")
    assert payload["error_summary"]["crashes"] == 1  # type: ignore[index]
    assert payload["error_summary"]["by_kind"] == {"error": 2, "crash": 1}  # type: ignore[index]


def test_log_outlives_report_pruning(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOLVARA_ERROR_REPORT_KEEP", "2")
    directory = tmp_path / "reports"
    for index in range(4):
        error_reports.write_error_report(
            command="site show",
            actor="ops.lead",
            request_id=f"prune-{index}",
            error_code="site_not_found",
            message="nope",
            exit_status=1,
            started=time.monotonic(),
            db_path=tmp_path / "fleet.db",
            explicit_dir=str(directory),
        )
    assert len(list(directory.glob("solvara-error-*.json"))) == 2
    entries, _ = error_log.read_entries(directory)
    assert [e["request_id"] for e in entries] == [f"prune-{i}" for i in range(4)]


def test_log_prune_bound_and_corrupt_lines(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOLVARA_ERROR_LOG_KEEP", "3")
    directory = tmp_path / "reports"
    directory.mkdir()
    for index in range(5):
        report = {
            "report_id": f"id-{index}",
            "ts": "2026-12-24T00:00:00.000Z",
            "kind": "error",
            "command": "site show",
            "error": "site_not_found",
        }
        assert error_log.append_error(directory, report, f"r{index}.json")
    entries, _ = error_log.read_entries(directory)
    assert [e["report_id"] for e in entries] == ["id-2", "id-3", "id-4"]
    # A torn/hand-edited line is counted and skipped, never fatal.
    with error_log.log_path(directory).open("a", encoding="utf-8") as handle:
        handle.write("{not json\n")
        handle.write(json.dumps({"no_error_field": True}) + "\n")
        handle.write("\n")
    entries, corrupt = error_log.read_entries(directory)
    assert len(entries) == 3
    assert corrupt == 2
    summary = error_log.summarize(directory)
    assert summary["corrupt_lines"] == 2
    assert summary["total"] == 3


def test_ambiguous_prefix_matches_nothing(tmp_path: Path) -> None:
    directory = tmp_path / "reports"
    directory.mkdir()
    for report_id in ("abcdef01", "abcdef02"):
        error_log.append_error(
            directory,
            {"report_id": report_id, "kind": "error", "error": "x", "command": "c"},
            "r.json",
        )
    entries, _ = error_log.read_entries(directory)
    assert error_log.find_entry(entries, "abcdef") is None
    assert error_log.find_entry(entries, "abcdef01") is not None


def test_health_and_metrics_surface_error_log(seeded: Runner, db_path: Path) -> None:
    _fail(seeded)
    status, payload, _ = seeded("health")
    assert status == 0
    health = payload["health"]  # type: ignore[index]
    assert health["error_log_total"] == 1
    assert health["error_log_crashes"] == 0
    assert health["error_log_last_error"] == "site_not_found"
    check = next(c for c in health["checks"] if c["name"] == "error_reports")
    assert check["status"] == "pass"
    assert "error log 1 entries" in check["detail"]
    status, payload, _ = seeded("metrics")
    assert status == 0
    assert payload["metrics"]["error_log_total"] == 1  # type: ignore[index]
    # A crash warns in health (strict wrappers notice) without
    # degrading the database status itself.
    error_reports.write_error_report(
        command="site list",
        actor="ops.lead",
        request_id="crash-health",
        error_code="internal_error",
        message="boom",
        exit_status=2,
        started=time.monotonic(),
        db_path=db_path,
        exc=RuntimeError("boom"),
    )
    status, payload, _ = seeded("health")
    health = payload["health"]  # type: ignore[index]
    assert health["error_log_crashes"] == 1
    check = next(c for c in health["checks"] if c["name"] == "error_reports")
    assert check["status"] == "warn"
    status, _, _ = seeded("health", "--strict")
    assert status == 1


def test_errors_commands_are_reads_in_docs() -> None:
    from solvara.cli import MUTATING, build_parser, leaf_commands

    leaves = leaf_commands(build_parser())
    for leaf in ("errors list", "errors show", "errors summary", "errors trend"):
        assert leaf in leaves
        assert leaf not in MUTATING
    docs = Path("docs/commands.md").read_text(encoding="utf-8")
    for leaf in ("errors list", "errors show", "errors summary", "errors trend"):
        assert leaf in docs


def test_read_entries_tolerates_non_utf8_bytes(tmp_path: Path) -> None:
    # A torn append can split a multi-byte character; the tolerant
    # read counts that line corrupt instead of crashing the history.
    error_log.log_path(tmp_path).write_bytes(
        b'\xff\xfe torn\n{"error": "site_not_found", "report_id": "abc"}\n'
    )
    entries, corrupt = error_log.read_entries(tmp_path)
    assert corrupt == 1
    assert [entry["error"] for entry in entries] == ["site_not_found"]
    assert error_log.summarize(tmp_path)["corrupt_lines"] == 1


def test_find_entry_blank_needle_matches_nothing() -> None:
    entries = [{"report_id": "abc123", "request_id": "req-1", "error": "x"}]
    assert error_log.find_entry(entries, "") is None
    assert error_log.find_entry(entries, "   ") is None
    assert error_log.find_entry(entries, "abc") is entries[0]
    assert error_log.find_entry(entries, "req-1") is entries[0]


def test_append_error_writes_whole_long_entry(tmp_path: Path) -> None:
    report = {
        "report_id": "r1",
        "ts": "2026-01-01T00:00:00.000Z",
        "kind": "error",
        "command": "site show",
        "actor": "ops.lead",
        "request_id": "req-1",
        "error": "site_not_found",
        "message": "x" * 200_000,
        "exit_status": 1,
        "duration_ms": 1.5,
        "solvara_version": "1.34.0",
    }
    assert error_log.append_error(tmp_path, report, "solvara-error-r1.json") is True
    entries, corrupt = error_log.read_entries(tmp_path)
    assert corrupt == 0
    assert entries[0]["message"] == "x" * 200_000
