"""Maintenance effectiveness: MTBF/MTTR by kind, repeats, planned share.

Seeding is through the CLI entry point throughout. The two stamps
the lifecycle writes from the wall clock -- fault ``resolved_at``
and work-order ``completed_at`` -- are backdated in SQLite after
the CLI transition, the same exception ``test_fault_aging`` makes,
because no command accepts a historical completion instant.

The default window is half-open January 2026: 31 days, 2,678,400
seconds. One asset therefore exposes 2,678,400 asset-seconds, and
the MTBF literals below are that figure (less any unplanned
outage union) floored per fault, written out rather than derived
from the code under test.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from solvara import maintenance_effectiveness
from solvara.cli import build_parser, leaf_commands
from solvara.cli_mutating import MUTATING
from solvara.store import Store
from solvara.timeutil import parse_instant
from tests.conftest import Runner

JAN = ("2026-01-01", "2026-02-01")
JAN_SECONDS = 31 * 86_400
KINDS = ("solar_array", "wind_turbine", "battery", "inverter")


def _site(run: Runner, code: str = "SITE-01") -> None:
    status, payload, _ = run(
        "site", "add", code, "--name", code, "--kind", "hybrid", "--grid-limit-kw", "10000"
    )
    assert status == 0, payload


def _asset(
    run: Runner,
    code: str = "PV-01",
    *,
    site: str = "SITE-01",
    kind: str = "solar_array",
    operating: bool = True,
) -> None:
    argv = [
        "asset",
        "add",
        code,
        "--site",
        site,
        "--kind",
        kind,
        "--name",
        code,
        "--rated-kw",
        "500",
    ]
    if kind == "battery":
        argv += ["--capacity-kwh", "1000"]
    status, payload, _ = run(*argv)
    assert status == 0, payload
    if operating:
        assert run("asset", "status", code, "installed")[0] == 0
        assert run("asset", "status", code, "operating")[0] == 0


def _stamp(db_path: Path, table: str, column: str, code: str, value: str | None) -> None:
    with sqlite3.connect(db_path) as conn:
        conn.execute(f"UPDATE {table} SET {column} = ? WHERE code = ?", (value, code))  # noqa: S608


def _fault(
    run: Runner,
    db_path: Path,
    code: str,
    asset: str = "PV-01",
    detected_at: str = "2026-01-05T00:00:00Z",
    *,
    severity: str = "major",
    resolved_at: str | None = None,
    acknowledge: bool = False,
) -> None:
    status, payload, _ = run(
        "fault",
        "add",
        code,
        "--asset",
        asset,
        "--detected-at",
        detected_at,
        "--severity",
        severity,
        "--description",
        f"fault {code}",
    )
    assert status == 0, payload
    if acknowledge:
        assert run("fault", "status", code, "acknowledged")[0] == 0
    if resolved_at is not None:
        status, payload, _ = run("fault", "status", code, "resolved", "--resolution", "repaired")
        assert status == 0, payload
        _stamp(db_path, "faults", "resolved_at", code, resolved_at)


def _work(
    run: Runner,
    db_path: Path,
    code: str,
    asset: str = "PV-01",
    *,
    kind: str = "preventive",
    completed_at: str | None = None,
    cancel: bool = False,
) -> None:
    status, payload, _ = run(
        "work", "add", code, "--asset", asset, "--title", f"work {code}", "--kind", kind
    )
    assert status == 0, payload
    if cancel:
        assert run("work", "status", code, "cancelled")[0] == 0
        return
    if completed_at is not None:
        assert run("work", "status", code, "in_progress")[0] == 0
        status, payload, _ = run("work", "status", code, "completed", "--note", "done")
        assert status == 0, payload
        _stamp(db_path, "work_orders", "completed_at", code, completed_at)


def _outage(
    run: Runner,
    code: str,
    asset: str = "PV-01",
    starts_at: str = "2026-01-10T00:00:00Z",
    ends_at: str | None = "2026-01-10T06:00:00Z",
    *,
    planned: bool = False,
    cause: str = "fault",
) -> None:
    argv = ["outage", "add", code, "--asset", asset, "--starts-at", starts_at, "--cause", cause]
    if ends_at is not None:
        argv += ["--ends-at", ends_at]
    if planned:
        argv.append("--planned")
    status, payload, _ = run(*argv)
    assert status == 0, payload


def _report(run: Runner, *extra: str, start: str = JAN[0], end: str = JAN[1]) -> tuple[int, dict]:  # type: ignore[type-arg]
    status, payload, _ = run("maintenance", "effectiveness", "--from", start, "--to", end, *extra)
    assert isinstance(payload, dict), payload
    return status, payload["maintenance_effectiveness"]  # type: ignore[index,return-value]


def _kind(report: dict, kind: str) -> dict:  # type: ignore[type-arg]
    return next(row for row in report["by_kind"] if row["kind"] == kind)


def _seeded(run: Runner) -> None:
    _site(run)
    _asset(run)


# ---------------------------------------------------------------- empty scopes


def test_empty_fleet_is_undefined_everywhere_and_passes(run: Runner) -> None:
    status, report = _report(run)
    assert status == 0
    assert report["from"] == "2026-01-01T00:00:00Z"
    assert report["to"] == "2026-02-01T00:00:00Z"
    assert report["window_seconds"] == JAN_SECONDS
    assert report["site"] is None
    assert report["max_repeat_rate_bp"] == 2000
    assert report["repeat_window_days"] == 30
    assert report["top"] == 10
    assert report["attention_required"] is False
    assert report["compliant"] is True
    assert report["kinds_over_threshold"] == []
    assert report["repeat_faults"] == []
    assert report["repeat_faults_total"] == 0
    assert report["inconsistent"] == []
    rollup = report["rollup"]
    assert rollup["kind"] == "fleet"
    assert rollup["assets"] == 0
    assert rollup["exposure_seconds"] == 0
    assert rollup["operating_seconds"] == 0
    assert rollup["faults"] == 0
    assert rollup["faults_by_severity"] == {"minor": 0, "major": 0, "critical": 0}
    assert rollup["faults_resolved"] == 0
    assert rollup["faults_unresolved"] == 0
    # Undefined, never a flattering infinity or 100%.
    assert rollup["mtbf_seconds"] is None
    assert rollup["mttr_seconds"] is None
    assert rollup["mttr_median_seconds"] is None
    assert rollup["repair_seconds_total"] == 0
    assert rollup["repeat_faults"] == 0
    assert rollup["repeat_rate_bp"] is None
    assert rollup["repeat_rate"] == "n/a"
    assert rollup["over_repeat_threshold"] is False
    assert rollup["work_completed"] == 0
    assert rollup["work_by_kind"] == {"preventive": 0, "corrective": 0, "upgrade": 0}
    assert rollup["planned_share_bp"] is None
    assert rollup["planned_share"] == "n/a"
    assert rollup["unplanned_share_bp"] is None
    assert rollup["upgrade_share_bp"] is None


def test_all_four_kinds_always_listed_in_asset_kind_order(run: Runner) -> None:
    _seeded(run)
    _, report = _report(run)
    assert [row["kind"] for row in report["by_kind"]] == list(KINDS)
    solar = _kind(report, "solar_array")
    assert solar["assets"] == 1
    assert solar["exposure_seconds"] == JAN_SECONDS
    assert solar["operating_seconds"] == JAN_SECONDS
    for kind in KINDS[1:]:
        row = _kind(report, kind)
        assert row["assets"] == 0
        assert row["exposure_seconds"] == 0
        assert row["mtbf_seconds"] is None
        assert row["repeat_rate_bp"] is None
        assert row["planned_share_bp"] is None


def test_site_without_assets_is_an_empty_scope_not_an_error(run: Runner) -> None:
    _site(run)
    status, report = _report(run, "--site", "SITE-01")
    assert status == 0
    assert report["site"] == "SITE-01"
    assert report["rollup"]["assets"] == 0
    assert report["rollup"]["mtbf_seconds"] is None


def test_unknown_site_is_an_error_not_an_empty_report(run: Runner) -> None:
    _seeded(run)
    status, payload, _ = run(
        "maintenance", "effectiveness", "--from", JAN[0], "--to", JAN[1], "--site", "NOPE-01"
    )
    assert status != 0
    assert isinstance(payload, dict)
    assert "error" in payload


def test_assets_without_faults_or_work_have_no_rates(run: Runner) -> None:
    _seeded(run)
    _asset(run, "WT-01", kind="wind_turbine")
    _asset(run, "BAT-01", kind="battery")
    _asset(run, "INV-01", kind="inverter")
    status, report = _report(run)
    assert status == 0
    assert report["rollup"]["assets"] == 4
    assert report["rollup"]["exposure_seconds"] == 4 * JAN_SECONDS
    for row in report["by_kind"]:
        assert row["assets"] == 1
        assert row["faults"] == 0
        assert row["mtbf_seconds"] is None
        assert row["mttr_seconds"] is None
        assert row["repeat_rate"] == "n/a"
        assert row["planned_share"] == "n/a"


# ---------------------------------------------------------------- MTBF / MTTR


def test_single_resolved_fault_mtbf_and_mttr(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _fault(run, db_path, "F-01", resolved_at="2026-01-07T00:00:00Z")
    status, report = _report(run)
    assert status == 0
    rollup = report["rollup"]
    assert rollup["faults"] == 1
    assert rollup["faults_by_severity"] == {"minor": 0, "major": 1, "critical": 0}
    assert rollup["faults_resolved"] == 1
    assert rollup["faults_unresolved"] == 0
    # No outage recorded: the whole asset-window is operating time.
    assert rollup["mtbf_seconds"] == JAN_SECONDS
    assert rollup["mttr_seconds"] == 2 * 86_400
    assert rollup["mttr_median_seconds"] == 2 * 86_400
    assert rollup["repair_seconds_total"] == 2 * 86_400
    assert rollup["repeat_faults"] == 0
    assert rollup["repeat_rate_bp"] == 0
    assert rollup["repeat_rate"] == "0.00%"
    solar = _kind(report, "solar_array")
    assert solar["mtbf_seconds"] == JAN_SECONDS
    assert solar["mttr_seconds"] == 2 * 86_400
    assert _kind(report, "battery")["faults"] == 0


def test_mtbf_floors_per_fault_across_assets(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _asset(run, "PV-02")
    _asset(run, "PV-03")
    for index in range(7):
        _fault(
            run,
            db_path,
            f"F-{index:02d}",
            "PV-01",
            f"2026-01-{3 + index:02d}T00:00:00Z",
            severity="minor",
        )
    _, report = _report(run)
    solar = _kind(report, "solar_array")
    assert solar["assets"] == 3
    assert solar["faults"] == 7
    # 3 * 2678400 / 7 = 1147885.71..., floored.
    assert solar["mtbf_seconds"] == 1_147_885
    assert report["rollup"]["mtbf_seconds"] == 1_147_885


def test_mttr_mean_rounds_half_up_and_median_is_exact(run: Runner, db_path: Path) -> None:
    _seeded(run)
    # Repairs of 1s and 2s: mean 1.5 -> 2 half-up, median 2 half-up.
    _fault(
        run, db_path, "F-01", detected_at="2026-01-05T00:00:00Z", resolved_at="2026-01-05T00:00:01Z"
    )
    _fault(
        run, db_path, "F-02", detected_at="2026-01-06T00:00:00Z", resolved_at="2026-01-06T00:00:02Z"
    )
    _, report = _report(run, "--max-repeat-rate-bp", "10000")
    assert report["rollup"]["mttr_seconds"] == 2
    assert report["rollup"]["mttr_median_seconds"] == 2
    assert report["rollup"]["repair_seconds_total"] == 3


def test_mttr_odd_median_and_mean(run: Runner, db_path: Path) -> None:
    _seeded(run)
    for index, hours in enumerate((1, 3, 10)):
        _fault(
            run,
            db_path,
            f"F-{index}",
            detected_at=f"2026-01-{5 + index:02d}T00:00:00Z",
            resolved_at=f"2026-01-{5 + index:02d}T{hours:02d}:00:00Z",
        )
    _, report = _report(run, "--max-repeat-rate-bp", "10000")
    # Mean (1+3+10)h/3 = 4h40m = 16800s; median 3h.
    assert report["rollup"]["mttr_seconds"] == 16_800
    assert report["rollup"]["mttr_median_seconds"] == 10_800


def test_unresolved_and_acknowledged_faults_never_enter_mttr(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _fault(run, db_path, "F-OPEN", detected_at="2026-01-05T00:00:00Z")
    _fault(run, db_path, "F-ACK", detected_at="2026-01-06T00:00:00Z", acknowledge=True)
    _fault(
        run,
        db_path,
        "F-DONE",
        detected_at="2026-01-07T00:00:00Z",
        resolved_at="2026-01-08T00:00:00Z",
    )
    _, report = _report(run, "--max-repeat-rate-bp", "10000")
    rollup = report["rollup"]
    assert rollup["faults"] == 3
    assert rollup["faults_resolved"] == 1
    assert rollup["faults_unresolved"] == 2
    assert rollup["mttr_seconds"] == 86_400
    assert rollup["mtbf_seconds"] == JAN_SECONDS // 3


def test_resolution_after_window_still_counts_for_cohort_mttr(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _fault(
        run,
        db_path,
        "F-LATE",
        detected_at="2026-01-30T00:00:00Z",
        resolved_at="2026-02-10T00:00:00Z",
    )
    _, report = _report(run)
    assert report["rollup"]["faults_resolved"] == 1
    assert report["rollup"]["mttr_seconds"] == 11 * 86_400


def test_fault_detected_before_window_is_not_cohort_even_if_resolved_inside(
    run: Runner, db_path: Path
) -> None:
    _seeded(run)
    _fault(
        run,
        db_path,
        "F-OLD",
        detected_at="2025-12-20T00:00:00Z",
        resolved_at="2026-01-10T00:00:00Z",
    )
    _, report = _report(run)
    assert report["rollup"]["faults"] == 0
    assert report["rollup"]["mttr_seconds"] is None
    assert report["rollup"]["mtbf_seconds"] is None


def test_fault_detected_after_window_is_excluded(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _fault(
        run,
        db_path,
        "F-FUTURE",
        detected_at="2026-02-05T00:00:00Z",
        resolved_at="2026-02-06T00:00:00Z",
    )
    _, report = _report(run)
    assert report["rollup"]["faults"] == 0
    assert report["repeat_faults_total"] == 0


def test_window_bounds_are_half_open_for_detection(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _fault(
        run,
        db_path,
        "F-AT-START",
        detected_at="2026-01-01T00:00:00Z",
        resolved_at="2026-01-01T01:00:00Z",
    )
    _fault(
        run,
        db_path,
        "F-AT-END",
        detected_at="2026-02-01T00:00:00Z",
        resolved_at="2026-02-01T01:00:00Z",
    )
    _fault(run, db_path, "F-LAST-SECOND", detected_at="2026-01-31T23:59:59Z")
    _, report = _report(run, "--max-repeat-rate-bp", "10000")
    assert report["rollup"]["faults"] == 2
    assert report["rollup"]["faults_resolved"] == 1
    assert report["rollup"]["mttr_seconds"] == 3600


def test_zero_duration_repair_is_valid_and_not_a_self_repeat(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _fault(
        run,
        db_path,
        "F-INSTANT",
        detected_at="2026-01-05T00:00:00Z",
        resolved_at="2026-01-05T00:00:00Z",
    )
    _, report = _report(run)
    assert report["rollup"]["mttr_seconds"] == 0
    assert report["rollup"]["faults_resolved"] == 1
    assert report["rollup"]["repeat_faults"] == 0


@pytest.mark.parametrize("severity", ["minor", "major", "critical"])
@pytest.mark.parametrize(
    "kind,code", list(zip(KINDS, ["PV-01", "WT-01", "BAT-01", "INV-01"], strict=True))
)
def test_severity_and_kind_matrix(
    run: Runner, db_path: Path, severity: str, kind: str, code: str
) -> None:
    _site(run)
    _asset(run, code, kind=kind)
    _fault(run, db_path, "F-01", code, severity=severity, resolved_at="2026-01-06T00:00:00Z")
    _, report = _report(run)
    row = _kind(report, kind)
    assert row["faults"] == 1
    assert row["faults_by_severity"][severity] == 1
    assert sum(row["faults_by_severity"].values()) == 1
    assert row["mttr_seconds"] == 86_400
    assert report["rollup"]["faults_by_severity"][severity] == 1
    for other in KINDS:
        if other != kind:
            assert _kind(report, other)["faults"] == 0


# ---------------------------------------------------------------- repeat failures


def test_repeat_after_fault_repair_within_window(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _fault(
        run, db_path, "F-01", detected_at="2026-01-02T00:00:00Z", resolved_at="2026-01-04T00:00:00Z"
    )
    _fault(run, db_path, "F-02", detected_at="2026-01-14T00:00:00Z", severity="critical")
    status, report = _report(run)
    # 1 repeat of 2 faults = 50% > 20% default ceiling.
    assert status == 1
    rollup = report["rollup"]
    assert rollup["repeat_faults"] == 1
    assert rollup["repeats_after_fault_repair"] == 1
    assert rollup["repeats_after_corrective_work"] == 0
    assert rollup["repeat_rate_bp"] == 5000
    assert rollup["repeat_rate"] == "50.00%"
    assert rollup["over_repeat_threshold"] is True
    assert report["kinds_over_threshold"] == ["solar_array"]
    assert report["attention_required"] is True
    assert report["compliant"] is False
    assert report["repeat_faults"] == [
        {
            "code": "F-02",
            "asset": "PV-01",
            "site": "SITE-01",
            "asset_kind": "solar_array",
            "severity": "critical",
            "detected_at": "2026-01-14T00:00:00Z",
            "prior_repair_kind": "fault",
            "prior_repair_code": "F-01",
            "prior_repair_at": "2026-01-04T00:00:00Z",
            "gap_seconds": 10 * 86_400,
            "gap_days": 10,
        }
    ]


def test_repeat_exactly_at_repeat_window_counts(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _fault(
        run, db_path, "F-01", detected_at="2025-12-01T00:00:00Z", resolved_at="2025-12-02T00:00:00Z"
    )
    _fault(run, db_path, "F-02", detected_at="2026-01-01T00:00:00Z")
    _, report = _report(run, "--max-repeat-rate-bp", "10000")
    # Prior repair precedes the window; gap is exactly 30 days.
    assert report["rollup"]["faults"] == 1
    assert report["rollup"]["repeat_faults"] == 1
    assert report["repeat_faults"][0]["gap_seconds"] == 30 * 86_400
    assert report["repeat_faults"][0]["prior_repair_code"] == "F-01"


def test_repeat_one_second_past_repeat_window_does_not_count(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _fault(
        run, db_path, "F-01", detected_at="2025-12-01T00:00:00Z", resolved_at="2025-12-01T23:59:59Z"
    )
    _fault(run, db_path, "F-02", detected_at="2026-01-01T00:00:00Z")
    _, report = _report(run)
    assert report["rollup"]["repeat_faults"] == 0
    assert report["rollup"]["repeat_rate_bp"] == 0


def test_repeat_gap_zero_at_repair_instant(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _fault(
        run, db_path, "F-01", detected_at="2026-01-02T00:00:00Z", resolved_at="2026-01-03T00:00:00Z"
    )
    _fault(run, db_path, "F-02", detected_at="2026-01-03T00:00:00Z")
    _, report = _report(run, "--repeat-window-days", "0", "--max-repeat-rate-bp", "10000")
    assert report["rollup"]["repeat_faults"] == 1
    assert report["repeat_faults"][0]["gap_seconds"] == 0
    assert report["repeat_faults"][0]["gap_days"] == 0


def test_custom_repeat_window_narrows_and_widens(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _fault(
        run, db_path, "F-01", detected_at="2026-01-02T00:00:00Z", resolved_at="2026-01-03T00:00:00Z"
    )
    _fault(run, db_path, "F-02", detected_at="2026-01-13T00:00:00Z")
    _, narrow = _report(run, "--repeat-window-days", "9")
    assert narrow["rollup"]["repeat_faults"] == 0
    _, exact = _report(run, "--repeat-window-days", "10", "--max-repeat-rate-bp", "10000")
    assert exact["rollup"]["repeat_faults"] == 1
    _, wide = _report(run, "--repeat-window-days", "365", "--max-repeat-rate-bp", "10000")
    assert wide["rollup"]["repeat_faults"] == 1


def test_latest_prior_repair_wins_attribution(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _fault(
        run,
        db_path,
        "F-OLD",
        detected_at="2025-11-01T00:00:00Z",
        resolved_at="2025-11-02T00:00:00Z",
    )
    _work(run, db_path, "WO-FIX", kind="corrective", completed_at="2026-01-10T00:00:00Z")
    _fault(run, db_path, "F-NEW", detected_at="2026-01-15T00:00:00Z")
    _, report = _report(run, "--max-repeat-rate-bp", "10000")
    assert report["rollup"]["repeat_faults"] == 1
    assert report["repeat_faults"][0]["prior_repair_kind"] == "work_order"
    assert report["repeat_faults"][0]["prior_repair_code"] == "WO-FIX"
    assert report["repeat_faults"][0]["gap_days"] == 5


def test_repeat_after_corrective_work_before_window(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _work(run, db_path, "WO-FIX", kind="corrective", completed_at="2025-12-20T00:00:00Z")
    _fault(run, db_path, "F-01", detected_at="2026-01-05T00:00:00Z")
    _, report = _report(run, "--max-repeat-rate-bp", "10000")
    assert report["rollup"]["repeats_after_corrective_work"] == 1
    assert report["rollup"]["repeats_after_fault_repair"] == 0
    # The December completion is a repair event, not window work.
    assert report["rollup"]["work_completed"] == 0


@pytest.mark.parametrize("kind", ["preventive", "upgrade"])
def test_non_corrective_completion_is_not_a_repair(run: Runner, db_path: Path, kind: str) -> None:
    _seeded(run)
    _work(run, db_path, "WO-01", kind=kind, completed_at="2026-01-03T00:00:00Z")
    _fault(run, db_path, "F-01", detected_at="2026-01-05T00:00:00Z")
    _, report = _report(run)
    assert report["rollup"]["repeat_faults"] == 0
    assert report["rollup"]["work_completed"] == 1


def test_cancelled_and_open_corrective_work_are_not_repairs(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _work(run, db_path, "WO-CANCEL", kind="corrective", cancel=True)
    _work(run, db_path, "WO-OPEN", kind="corrective")
    _fault(run, db_path, "F-01", detected_at="2026-01-05T00:00:00Z")
    _, report = _report(run)
    assert report["rollup"]["repeat_faults"] == 0
    assert report["rollup"]["work_completed"] == 0


def test_repair_on_other_asset_does_not_make_repeat(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _asset(run, "PV-02")
    _fault(
        run,
        db_path,
        "F-01",
        "PV-01",
        detected_at="2026-01-02T00:00:00Z",
        resolved_at="2026-01-03T00:00:00Z",
    )
    _fault(run, db_path, "F-02", "PV-02", detected_at="2026-01-05T00:00:00Z")
    _, report = _report(run)
    assert report["rollup"]["faults"] == 2
    assert report["rollup"]["repeat_faults"] == 0


def test_unresolved_prior_fault_is_not_a_repair(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _fault(run, db_path, "F-01", detected_at="2026-01-02T00:00:00Z")
    _fault(run, db_path, "F-02", detected_at="2026-01-05T00:00:00Z")
    _, report = _report(run)
    assert report["rollup"]["repeat_faults"] == 0


def test_repair_after_detection_does_not_count_backwards(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _fault(run, db_path, "F-01", detected_at="2026-01-10T00:00:00Z")
    _work(run, db_path, "WO-LATE", kind="corrective", completed_at="2026-01-12T00:00:00Z")
    _, report = _report(run)
    assert report["rollup"]["repeat_faults"] == 0


def test_chain_of_repeats_each_counts(run: Runner, db_path: Path) -> None:
    _seeded(run)
    for index in range(4):
        day = 2 + index * 5
        _fault(
            run,
            db_path,
            f"F-{index}",
            detected_at=f"2026-01-{day:02d}T00:00:00Z",
            resolved_at=f"2026-01-{day + 1:02d}T00:00:00Z",
        )
    status, report = _report(run)
    assert status == 1
    # First fault has no prior repair; the next three repeat.
    assert report["rollup"]["faults"] == 4
    assert report["rollup"]["repeat_faults"] == 3
    assert report["rollup"]["repeat_rate_bp"] == 7500
    assert [row["code"] for row in report["repeat_faults"]] == ["F-1", "F-2", "F-3"]
    assert [row["prior_repair_code"] for row in report["repeat_faults"]] == [
        "F-0",
        "F-1",
        "F-2",
    ]


def test_prior_repair_tie_breaks_to_work_order(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _fault(
        run, db_path, "F-01", detected_at="2026-01-02T00:00:00Z", resolved_at="2026-01-05T00:00:00Z"
    )
    _work(run, db_path, "WO-01", kind="corrective", completed_at="2026-01-05T00:00:00Z")
    _fault(run, db_path, "F-02", detected_at="2026-01-06T00:00:00Z")
    _, report = _report(run, "--max-repeat-rate-bp", "10000")
    assert report["repeat_faults"][0]["prior_repair_kind"] == "work_order"
    assert report["repeat_faults"][0]["prior_repair_code"] == "WO-01"


def test_repeat_list_ordering_by_detection_then_code(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _asset(run, "PV-02")
    _work(run, db_path, "WO-A", "PV-01", kind="corrective", completed_at="2026-01-01T00:00:00Z")
    _work(run, db_path, "WO-B", "PV-02", kind="corrective", completed_at="2026-01-01T00:00:00Z")
    _fault(run, db_path, "F-Z", "PV-02", detected_at="2026-01-03T00:00:00Z")
    _fault(run, db_path, "F-A", "PV-01", detected_at="2026-01-03T00:00:00Z")
    _fault(run, db_path, "F-M", "PV-01", detected_at="2026-01-02T00:00:00Z")
    _, report = _report(run, "--max-repeat-rate-bp", "10000")
    assert [row["code"] for row in report["repeat_faults"]] == ["F-M", "F-A", "F-Z"]


def test_top_limits_repeat_list_but_not_counts(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _work(run, db_path, "WO-FIX", kind="corrective", completed_at="2026-01-01T00:00:00Z")
    for index in range(5):
        _fault(run, db_path, f"F-{index}", detected_at=f"2026-01-{3 + index:02d}T00:00:00Z")
    _, report = _report(run, "--top", "2", "--max-repeat-rate-bp", "10000")
    assert len(report["repeat_faults"]) == 2
    assert report["repeat_faults_total"] == 5
    assert report["rollup"]["repeat_faults"] == 5
    _, zero = _report(run, "--top", "0", "--max-repeat-rate-bp", "10000")
    assert zero["repeat_faults"] == []
    assert zero["repeat_faults_total"] == 5
    _, all_rows = _report(run, "--top", "100", "--max-repeat-rate-bp", "10000")
    assert len(all_rows["repeat_faults"]) == 5


# ---------------------------------------------------------------- threshold judgement


def test_repeat_rate_exactly_at_ceiling_passes(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _work(run, db_path, "WO-FIX", kind="corrective", completed_at="2025-12-31T00:00:00Z")
    _fault(run, db_path, "F-REPEAT", detected_at="2026-01-05T00:00:00Z")
    for index in range(4):
        _asset(run, f"PV-1{index}")
        _fault(run, db_path, f"F-CLEAN-{index}", f"PV-1{index}", detected_at="2026-01-06T00:00:00Z")
    status, report = _report(run)
    # 1/5 = 20.00% exactly: at the ceiling, not above it.
    assert report["rollup"]["repeat_rate_bp"] == 2000
    assert report["rollup"]["over_repeat_threshold"] is False
    assert status == 0


def test_repeat_rate_one_fault_above_ceiling_exits_one(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _work(run, db_path, "WO-FIX", kind="corrective", completed_at="2025-12-31T00:00:00Z")
    _fault(run, db_path, "F-R1", detected_at="2026-01-05T00:00:00Z")
    _fault(run, db_path, "F-R2", detected_at="2026-01-06T00:00:00Z")
    for index in range(3):
        _asset(run, f"PV-1{index}")
        _fault(run, db_path, f"F-C{index}", f"PV-1{index}", detected_at="2026-01-07T00:00:00Z")
    status, report = _report(run)
    assert report["rollup"]["repeat_rate_bp"] == 4000
    assert status == 1
    assert report["attention_required"] is True


def test_threshold_judged_on_exact_fraction_not_rounded_bp(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _work(run, db_path, "WO-FIX", kind="corrective", completed_at="2025-12-31T00:00:00Z")
    _fault(run, db_path, "F-R", detected_at="2026-01-05T00:00:00Z")
    _asset(run, "PV-02")
    _asset(run, "PV-03")
    _fault(run, db_path, "F-C1", "PV-02", detected_at="2026-01-06T00:00:00Z")
    _fault(run, db_path, "F-C2", "PV-03", detected_at="2026-01-06T00:00:00Z")
    # 1/3 rounds to 3333bp but is strictly above a 3333bp ceiling.
    status, report = _report(run, "--max-repeat-rate-bp", "3333")
    assert report["rollup"]["repeat_rate_bp"] == 3333
    assert report["rollup"]["over_repeat_threshold"] is True
    assert status == 1
    status, report = _report(run, "--max-repeat-rate-bp", "3334")
    assert report["rollup"]["over_repeat_threshold"] is False
    assert status == 0


def test_failing_kind_does_not_hide_in_healthy_fleet(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _asset(run, "BAT-01", kind="battery")
    _work(run, db_path, "WO-FIX", "BAT-01", kind="corrective", completed_at="2025-12-31T00:00:00Z")
    _fault(run, db_path, "F-BAT", "BAT-01", detected_at="2026-01-05T00:00:00Z")
    for index in range(9):
        _asset(run, f"PV-2{index}")
        _fault(run, db_path, f"F-PV-{index}", f"PV-2{index}", detected_at="2026-01-06T00:00:00Z")
    status, report = _report(run)
    # Fleet 1/10 = 10% passes; battery 1/1 = 100% does not.
    assert report["rollup"]["repeat_rate_bp"] == 1000
    assert report["rollup"]["over_repeat_threshold"] is False
    assert _kind(report, "battery")["repeat_rate_bp"] == 10_000
    assert report["kinds_over_threshold"] == ["battery"]
    assert report["attention_required"] is True
    assert status == 1


def test_zero_ceiling_flags_any_repeat_but_not_clean_fleet(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _fault(run, db_path, "F-CLEAN", detected_at="2026-01-05T00:00:00Z")
    status, report = _report(run, "--max-repeat-rate-bp", "0")
    assert status == 0
    assert report["rollup"]["repeat_rate_bp"] == 0
    _work(run, db_path, "WO-FIX", kind="corrective", completed_at="2026-01-01T00:00:00Z")
    status, report = _report(run, "--max-repeat-rate-bp", "0")
    assert report["rollup"]["repeat_faults"] == 1
    assert status == 1


def test_perfect_ceiling_never_flags(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _work(run, db_path, "WO-FIX", kind="corrective", completed_at="2025-12-31T00:00:00Z")
    _fault(run, db_path, "F-R", detected_at="2026-01-05T00:00:00Z")
    status, report = _report(run, "--max-repeat-rate-bp", "10000")
    assert report["rollup"]["repeat_rate_bp"] == 10_000
    assert report["rollup"]["over_repeat_threshold"] is False
    assert status == 0


@pytest.mark.parametrize(
    "total,repeats,max_bp,expected_status",
    [
        (1, 0, 0, 0),
        (1, 1, 9999, 1),
        (2, 1, 5000, 0),
        (2, 1, 4999, 1),
        (4, 1, 2500, 0),
        (4, 1, 2499, 1),
        (5, 2, 4000, 0),
        (5, 2, 3999, 1),
        (10, 3, 3000, 0),
        (10, 3, 2999, 1),
    ],
)
def test_threshold_boundary_matrix(
    run: Runner,
    db_path: Path,
    total: int,
    repeats: int,
    max_bp: int,
    expected_status: int,
) -> None:
    _seeded(run)
    _work(run, db_path, "WO-FIX", kind="corrective", completed_at="2025-12-31T00:00:00Z")
    for index in range(repeats):
        _fault(run, db_path, f"F-R{index}", detected_at=f"2026-01-{3 + index:02d}T00:00:00Z")
    for index in range(total - repeats):
        _asset(run, f"PV-3{index}")
        _fault(run, db_path, f"F-C{index}", f"PV-3{index}", detected_at="2026-01-10T00:00:00Z")
    status, report = _report(run, "--max-repeat-rate-bp", str(max_bp))
    assert report["rollup"]["faults"] == total
    assert report["rollup"]["repeat_faults"] == repeats
    assert status == expected_status


# ---------------------------------------------------------------- planned vs unplanned


def test_planned_unplanned_upgrade_shares(run: Runner, db_path: Path) -> None:
    _seeded(run)
    for index in range(3):
        _work(
            run,
            db_path,
            f"WO-P{index}",
            kind="preventive",
            completed_at=f"2026-01-{5 + index:02d}T00:00:00Z",
        )
    _work(run, db_path, "WO-C0", kind="corrective", completed_at="2026-01-10T00:00:00Z")
    _work(run, db_path, "WO-U0", kind="upgrade", completed_at="2026-01-11T00:00:00Z")
    status, report = _report(run)
    assert status == 0
    rollup = report["rollup"]
    assert rollup["work_completed"] == 5
    assert rollup["work_by_kind"] == {"preventive": 3, "corrective": 1, "upgrade": 1}
    assert rollup["planned_work"] == 3
    assert rollup["unplanned_work"] == 1
    assert rollup["upgrade_work"] == 1
    assert rollup["planned_share_bp"] == 6000
    assert rollup["planned_share"] == "60.00%"
    assert rollup["unplanned_share_bp"] == 2000
    assert rollup["unplanned_share"] == "20.00%"
    assert rollup["upgrade_share_bp"] == 2000
    solar = _kind(report, "solar_array")
    assert solar["planned_share_bp"] == 6000
    assert _kind(report, "inverter")["work_completed"] == 0
    assert _kind(report, "inverter")["planned_share_bp"] is None


def test_shares_round_half_up_in_bp(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _work(run, db_path, "WO-P", kind="preventive", completed_at="2026-01-05T00:00:00Z")
    _work(run, db_path, "WO-C", kind="corrective", completed_at="2026-01-06T00:00:00Z")
    _work(run, db_path, "WO-U", kind="upgrade", completed_at="2026-01-07T00:00:00Z")
    _, report = _report(run)
    # Thirds: 3333.33bp rounds to 3333 for each share.
    assert report["rollup"]["planned_share_bp"] == 3333
    assert report["rollup"]["unplanned_share_bp"] == 3333
    assert report["rollup"]["upgrade_share_bp"] == 3333
    assert report["rollup"]["planned_share"] == "33.33%"


@pytest.mark.parametrize(
    "preventive,corrective,upgrade,planned_bp,unplanned_bp",
    [
        (1, 0, 0, 10_000, 0),
        (0, 1, 0, 0, 10_000),
        (0, 0, 1, 0, 0),
        (1, 1, 0, 5000, 5000),
        (2, 1, 0, 6667, 3333),
        (1, 2, 0, 3333, 6667),
        (3, 1, 1, 6000, 2000),
        (7, 2, 1, 7000, 2000),
        (1, 7, 2, 1000, 7000),
        (5, 3, 2, 5000, 3000),
    ],
)
def test_share_mix_matrix(
    run: Runner,
    db_path: Path,
    preventive: int,
    corrective: int,
    upgrade: int,
    planned_bp: int,
    unplanned_bp: int,
) -> None:
    _seeded(run)
    day = 2
    for kind, count in (
        ("preventive", preventive),
        ("corrective", corrective),
        ("upgrade", upgrade),
    ):
        for index in range(count):
            _work(
                run,
                db_path,
                f"WO-{kind[:2].upper()}-{index}",
                kind=kind,
                completed_at=f"2026-01-{day:02d}T00:00:00Z",
            )
            day += 1
    _, report = _report(run)
    rollup = report["rollup"]
    assert rollup["work_completed"] == preventive + corrective + upgrade
    assert rollup["planned_share_bp"] == planned_bp
    assert rollup["unplanned_share_bp"] == unplanned_bp


def test_completed_work_window_bounds_half_open(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _work(run, db_path, "WO-BEFORE", kind="preventive", completed_at="2025-12-31T23:59:59Z")
    _work(run, db_path, "WO-AT-START", kind="preventive", completed_at="2026-01-01T00:00:00Z")
    _work(run, db_path, "WO-LAST", kind="corrective", completed_at="2026-01-31T23:59:59Z")
    _work(run, db_path, "WO-AT-END", kind="upgrade", completed_at="2026-02-01T00:00:00Z")
    _, report = _report(run)
    assert report["rollup"]["work_completed"] == 2
    assert report["rollup"]["planned_work"] == 1
    assert report["rollup"]["unplanned_work"] == 1
    assert report["rollup"]["upgrade_work"] == 0


def test_open_on_hold_and_cancelled_work_excluded(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _work(run, db_path, "WO-OPEN", kind="preventive")
    _work(run, db_path, "WO-CANCEL", kind="corrective", cancel=True)
    status, _, _ = run(
        "work", "add", "WO-HOLD", "--asset", "PV-01", "--title", "hold", "--kind", "upgrade"
    )
    assert status == 0
    assert run("work", "status", "WO-HOLD", "in_progress")[0] == 0
    assert run("work", "status", "WO-HOLD", "on_hold")[0] == 0
    _, report = _report(run)
    assert report["rollup"]["work_completed"] == 0
    assert report["rollup"]["planned_share_bp"] is None
    assert report["inconsistent"] == []


def test_work_shares_split_by_asset_kind(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _asset(run, "WT-01", kind="wind_turbine")
    _work(run, db_path, "WO-PV", "PV-01", kind="preventive", completed_at="2026-01-05T00:00:00Z")
    _work(run, db_path, "WO-WT", "WT-01", kind="corrective", completed_at="2026-01-05T00:00:00Z")
    _, report = _report(run)
    assert _kind(report, "solar_array")["planned_share_bp"] == 10_000
    assert _kind(report, "wind_turbine")["unplanned_share_bp"] == 10_000
    assert report["rollup"]["planned_share_bp"] == 5000
    assert report["rollup"]["unplanned_share_bp"] == 5000


# ---------------------------------------------------------------- outage downtime / MTBF


def test_unplanned_outage_seconds_reduce_mtbf(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _outage(run, "OUT-01", starts_at="2026-01-10T00:00:00Z", ends_at="2026-01-11T00:00:00Z")
    _fault(
        run, db_path, "F-01", detected_at="2026-01-10T00:00:00Z", resolved_at="2026-01-11T00:00:00Z"
    )
    _, report = _report(run)
    rollup = report["rollup"]
    assert rollup["unplanned_downtime_seconds"] == 86_400
    assert rollup["planned_downtime_seconds"] == 0
    assert rollup["operating_seconds"] == JAN_SECONDS - 86_400
    assert rollup["mtbf_seconds"] == JAN_SECONDS - 86_400


def test_planned_outage_never_charged_to_mtbf(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _outage(
        run,
        "OUT-PLAN",
        starts_at="2026-01-10T00:00:00Z",
        ends_at="2026-01-12T00:00:00Z",
        planned=True,
        cause="maintenance",
    )
    _fault(run, db_path, "F-01", detected_at="2026-01-15T00:00:00Z")
    _, report = _report(run)
    assert report["rollup"]["planned_downtime_seconds"] == 2 * 86_400
    assert report["rollup"]["unplanned_downtime_seconds"] == 0
    assert report["rollup"]["mtbf_seconds"] == JAN_SECONDS


def test_overlapping_unplanned_outages_union_not_double_counted(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _outage(run, "OUT-01", starts_at="2026-01-10T00:00:00Z", ends_at="2026-01-10T12:00:00Z")
    _outage(run, "OUT-02", starts_at="2026-01-10T06:00:00Z", ends_at="2026-01-10T18:00:00Z")
    _fault(run, db_path, "F-01", detected_at="2026-01-10T00:00:00Z")
    _, report = _report(run)
    # Union is 18h, not 12h + 12h.
    assert report["rollup"]["unplanned_downtime_seconds"] == 18 * 3600
    assert report["rollup"]["mtbf_seconds"] == JAN_SECONDS - 18 * 3600


def test_outage_clipped_to_window_and_open_outage_clips_at_end(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _asset(run, "PV-02")
    _outage(
        run, "OUT-EARLY", "PV-01", starts_at="2025-12-30T00:00:00Z", ends_at="2026-01-03T00:00:00Z"
    )
    _outage(run, "OUT-OPEN", "PV-02", starts_at="2026-01-30T00:00:00Z", ends_at=None)
    _fault(run, db_path, "F-01", "PV-01", detected_at="2026-01-05T00:00:00Z")
    _, report = _report(run)
    # 2 days clipped at the start plus 2 days open at the end.
    assert report["rollup"]["unplanned_downtime_seconds"] == 4 * 86_400
    assert report["rollup"]["exposure_seconds"] == 2 * JAN_SECONDS
    assert report["rollup"]["operating_seconds"] == 2 * JAN_SECONDS - 4 * 86_400


def test_outage_touching_window_bounds_is_not_downtime(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _outage(run, "OUT-BEFORE", starts_at="2025-12-31T00:00:00Z", ends_at="2026-01-01T00:00:00Z")
    _outage(run, "OUT-AFTER", starts_at="2026-02-01T00:00:00Z", ends_at="2026-02-02T00:00:00Z")
    _fault(run, db_path, "F-01", detected_at="2026-01-05T00:00:00Z")
    _, report = _report(run)
    assert report["rollup"]["unplanned_downtime_seconds"] == 0
    assert report["rollup"]["mtbf_seconds"] == JAN_SECONDS


def test_downtime_split_by_kind(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _asset(run, "INV-01", kind="inverter")
    _outage(
        run, "OUT-PV", "PV-01", starts_at="2026-01-10T00:00:00Z", ends_at="2026-01-10T02:00:00Z"
    )
    _outage(
        run,
        "OUT-INV",
        "INV-01",
        starts_at="2026-01-10T00:00:00Z",
        ends_at="2026-01-10T05:00:00Z",
        planned=True,
        cause="maintenance",
    )
    _fault(run, db_path, "F-PV", "PV-01", detected_at="2026-01-10T00:00:00Z")
    _fault(run, db_path, "F-INV", "INV-01", detected_at="2026-01-10T00:00:00Z")
    _, report = _report(run)
    assert _kind(report, "solar_array")["unplanned_downtime_seconds"] == 7200
    assert _kind(report, "solar_array")["mtbf_seconds"] == JAN_SECONDS - 7200
    assert _kind(report, "inverter")["planned_downtime_seconds"] == 5 * 3600
    assert _kind(report, "inverter")["mtbf_seconds"] == JAN_SECONDS
    assert report["rollup"]["unplanned_downtime_seconds"] == 7200
    assert report["rollup"]["planned_downtime_seconds"] == 5 * 3600


# ---------------------------------------------------------------- scope / sites


def test_planned_and_decommissioned_assets_excluded_wholesale(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _asset(run, "PV-PLAN", operating=False)
    _asset(run, "PV-DECOM", operating=False)
    assert run("asset", "status", "PV-DECOM", "decommissioned")[0] == 0
    for code in ("PV-PLAN", "PV-DECOM"):
        _fault(
            run,
            db_path,
            f"F-{code}",
            code,
            detected_at="2026-01-05T00:00:00Z",
            resolved_at="2026-01-06T00:00:00Z",
        )
        _outage(run, f"OUT-{code}", code)
    _work(
        run, db_path, "WO-PLAN", "PV-PLAN", kind="preventive", completed_at="2026-01-07T00:00:00Z"
    )
    _, report = _report(run)
    rollup = report["rollup"]
    assert rollup["assets"] == 1
    assert rollup["faults"] == 0
    assert rollup["work_completed"] == 0
    assert rollup["unplanned_downtime_seconds"] == 0
    assert rollup["mtbf_seconds"] is None


@pytest.mark.parametrize("status", ["installed", "maintenance", "curtailed"])
def test_in_service_statuses_stay_in_scope(run: Runner, db_path: Path, status: str) -> None:
    _site(run)
    _asset(run, operating=False)
    assert run("asset", "status", "PV-01", "installed")[0] == 0
    if status != "installed":
        assert run("asset", "status", "PV-01", "operating")[0] == 0
        assert run("asset", "status", "PV-01", status)[0] == 0
    _fault(run, db_path, "F-01", detected_at="2026-01-05T00:00:00Z")
    _, report = _report(run)
    assert report["rollup"]["assets"] == 1
    assert report["rollup"]["faults"] == 1


def test_faulted_asset_stays_in_scope(run: Runner, db_path: Path) -> None:
    _seeded(run)
    # Recording the fault moves the operating asset to faulted.
    _fault(
        run, db_path, "F-01", detected_at="2026-01-05T00:00:00Z", resolved_at="2026-01-06T00:00:00Z"
    )
    _, report = _report(run)
    assert report["rollup"]["assets"] == 1
    assert report["rollup"]["faults"] == 1


def test_site_filter_scopes_every_figure(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _site(run, "SITE-02")
    _asset(run, "WT-01", site="SITE-02", kind="wind_turbine")
    _fault(
        run,
        db_path,
        "F-PV",
        "PV-01",
        detected_at="2026-01-05T00:00:00Z",
        resolved_at="2026-01-06T00:00:00Z",
    )
    _fault(
        run,
        db_path,
        "F-WT",
        "WT-01",
        detected_at="2026-01-05T00:00:00Z",
        resolved_at="2026-01-09T00:00:00Z",
    )
    _work(run, db_path, "WO-PV", "PV-01", kind="preventive", completed_at="2026-01-07T00:00:00Z")
    _work(run, db_path, "WO-WT", "WT-01", kind="corrective", completed_at="2026-01-07T00:00:00Z")
    _, fleet = _report(run)
    assert fleet["rollup"]["assets"] == 2
    assert fleet["rollup"]["faults"] == 2
    assert fleet["rollup"]["mttr_seconds"] == (86_400 + 4 * 86_400) // 2
    _, one = _report(run, "--site", "SITE-01")
    assert one["site"] == "SITE-01"
    assert one["rollup"]["assets"] == 1
    assert one["rollup"]["faults"] == 1
    assert one["rollup"]["mttr_seconds"] == 86_400
    assert one["rollup"]["planned_share_bp"] == 10_000
    assert _kind(one, "wind_turbine")["assets"] == 0
    _, two = _report(run, "--site", "SITE-02")
    assert two["rollup"]["mttr_seconds"] == 4 * 86_400
    assert two["rollup"]["unplanned_share_bp"] == 10_000
    assert _kind(two, "wind_turbine")["faults"] == 1


def test_repeat_site_named_in_chase_list(run: Runner, db_path: Path) -> None:
    _site(run, "SITE-02")
    _asset(run, "WT-01", site="SITE-02", kind="wind_turbine")
    _work(run, db_path, "WO-FIX", "WT-01", kind="corrective", completed_at="2026-01-01T00:00:00Z")
    _fault(run, db_path, "F-WT", "WT-01", detected_at="2026-01-04T00:00:00Z")
    _, report = _report(run, "--max-repeat-rate-bp", "10000")
    assert report["repeat_faults"][0]["site"] == "SITE-02"
    assert report["repeat_faults"][0]["asset_kind"] == "wind_turbine"
    assert _kind(report, "wind_turbine")["repeat_faults"] == 1
    assert _kind(report, "solar_array")["repeat_faults"] == 0


# ---------------------------------------------------------------- inconsistent rows


def test_resolved_without_stamp_flagged_and_excluded_from_mttr(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _fault(
        run,
        db_path,
        "F-NOSTAMP",
        detected_at="2026-01-05T00:00:00Z",
        resolved_at="2026-01-06T00:00:00Z",
    )
    _stamp(db_path, "faults", "resolved_at", "F-NOSTAMP", None)
    _fault(
        run, db_path, "F-OK", detected_at="2026-01-07T00:00:00Z", resolved_at="2026-01-09T00:00:00Z"
    )
    _, report = _report(run, "--max-repeat-rate-bp", "10000")
    assert report["rollup"]["faults"] == 2
    assert report["rollup"]["faults_resolved"] == 1
    assert report["rollup"]["faults_unresolved"] == 1
    assert report["rollup"]["mttr_seconds"] == 2 * 86_400
    assert report["inconsistent"] == [
        {
            "source": "fault",
            "code": "F-NOSTAMP",
            "asset": "PV-01",
            "site": "SITE-01",
            "asset_kind": "solar_array",
            "reason": "resolved_without_stamp",
        }
    ]


def test_resolved_before_detected_flagged_and_not_a_repair(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _fault(
        run,
        db_path,
        "F-BAD",
        detected_at="2026-01-10T00:00:00Z",
        resolved_at="2026-01-05T00:00:00Z",
    )
    _fault(run, db_path, "F-NEXT", detected_at="2026-01-12T00:00:00Z")
    _, report = _report(run)
    assert report["rollup"]["faults_resolved"] == 0
    assert report["rollup"]["mttr_seconds"] is None
    # The impossible resolution must not manufacture a repeat.
    assert report["rollup"]["repeat_faults"] == 0
    assert [row["reason"] for row in report["inconsistent"]] == ["resolved_before_detected"]


def test_open_fault_with_stamp_flagged_and_not_a_repair(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _fault(run, db_path, "F-OPEN", detected_at="2026-01-05T00:00:00Z")
    _stamp(db_path, "faults", "resolved_at", "F-OPEN", "2026-01-06T00:00:00Z")
    _fault(run, db_path, "F-NEXT", detected_at="2026-01-08T00:00:00Z")
    _, report = _report(run)
    assert report["rollup"]["faults_resolved"] == 0
    assert report["rollup"]["repeat_faults"] == 0
    assert [row["reason"] for row in report["inconsistent"]] == ["open_with_resolved_at"]


def test_acknowledged_fault_with_stamp_flagged(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _fault(run, db_path, "F-ACK", detected_at="2026-01-05T00:00:00Z", acknowledge=True)
    _stamp(db_path, "faults", "resolved_at", "F-ACK", "2026-01-06T00:00:00Z")
    _, report = _report(run)
    assert [row["reason"] for row in report["inconsistent"]] == ["open_with_resolved_at"]
    assert report["rollup"]["faults_unresolved"] == 1


def test_completed_work_without_stamp_flagged(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _work(run, db_path, "WO-NOSTAMP", kind="preventive", completed_at="2026-01-05T00:00:00Z")
    _stamp(db_path, "work_orders", "completed_at", "WO-NOSTAMP", None)
    _, report = _report(run)
    assert report["rollup"]["work_completed"] == 0
    assert report["inconsistent"] == [
        {
            "source": "work_order",
            "code": "WO-NOSTAMP",
            "asset": "PV-01",
            "site": "SITE-01",
            "asset_kind": "solar_array",
            "reason": "completed_without_stamp",
        }
    ]


def test_stamp_without_completion_flagged_and_not_a_repair(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _work(run, db_path, "WO-OPEN", kind="corrective")
    _stamp(db_path, "work_orders", "completed_at", "WO-OPEN", "2026-01-03T00:00:00Z")
    _fault(run, db_path, "F-01", detected_at="2026-01-05T00:00:00Z")
    _, report = _report(run)
    assert report["rollup"]["work_completed"] == 0
    assert report["rollup"]["repeat_faults"] == 0
    assert [row["reason"] for row in report["inconsistent"]] == ["stamp_without_completion"]


def test_inconsistent_rows_sorted_by_source_then_code(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _fault(
        run, db_path, "F-Z", detected_at="2026-01-05T00:00:00Z", resolved_at="2026-01-04T00:00:00Z"
    )
    _fault(
        run, db_path, "F-A", detected_at="2026-01-06T00:00:00Z", resolved_at="2026-01-05T00:00:00Z"
    )
    _work(run, db_path, "WO-A", kind="preventive", completed_at="2026-01-05T00:00:00Z")
    _stamp(db_path, "work_orders", "completed_at", "WO-A", None)
    _, report = _report(run, "--max-repeat-rate-bp", "10000")
    assert [(row["source"], row["code"]) for row in report["inconsistent"]] == [
        ("fault", "F-A"),
        ("fault", "F-Z"),
        ("work_order", "WO-A"),
    ]


def test_inconsistent_outside_cohort_not_flagged(run: Runner, db_path: Path) -> None:
    _seeded(run)
    # Detected before the window: not cohort, so its bad stamp is
    # fault aging's business, not this report's.
    _fault(
        run,
        db_path,
        "F-OLD-BAD",
        detected_at="2025-12-10T00:00:00Z",
        resolved_at="2025-12-05T00:00:00Z",
    )
    _, report = _report(run)
    assert report["inconsistent"] == []
    assert report["rollup"]["faults"] == 0


# ---------------------------------------------------------------- window bounds / validation


def test_timestamp_bounds_and_offsets(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _fault(
        run, db_path, "F-01", detected_at="2026-01-05T12:00:00Z", resolved_at="2026-01-05T13:00:00Z"
    )
    status, report = _report(
        run, start="2026-01-05T14:00:00+02:00", end="2026-01-06T14:00:00+02:00"
    )
    assert status == 0
    assert report["from"] == "2026-01-05T12:00:00Z"
    assert report["to"] == "2026-01-06T12:00:00Z"
    assert report["window_seconds"] == 86_400
    assert report["rollup"]["faults"] == 1
    assert report["rollup"]["mtbf_seconds"] == 86_400
    assert report["rollup"]["mttr_seconds"] == 3600


def test_leap_february_window_seconds(run: Runner) -> None:
    _seeded(run)
    _, report = _report(run, start="2028-02-01", end="2028-03-01")
    assert report["window_seconds"] == 29 * 86_400
    assert report["rollup"]["exposure_seconds"] == 29 * 86_400


def test_single_day_window(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _fault(
        run, db_path, "F-01", detected_at="2026-01-05T00:00:00Z", resolved_at="2026-01-05T06:00:00Z"
    )
    _fault(run, db_path, "F-02", detected_at="2026-01-06T00:00:00Z")
    _, report = _report(run, start="2026-01-05", end="2026-01-06")
    assert report["window_seconds"] == 86_400
    assert report["rollup"]["faults"] == 1
    assert report["rollup"]["mtbf_seconds"] == 86_400
    assert report["rollup"]["mttr_seconds"] == 6 * 3600


@pytest.mark.parametrize(
    "start,end",
    [
        ("2026-01-01", "2026-01-01"),
        ("2026-02-01", "2026-01-01"),
        ("2026-01-02T00:00:00Z", "2026-01-01T00:00:00Z"),
    ],
)
def test_empty_or_reversed_window_rejected(run: Runner, start: str, end: str) -> None:
    _seeded(run)
    status, payload, _ = run("maintenance", "effectiveness", "--from", start, "--to", end)
    assert status == 2
    assert payload["error"] == "bad_period"  # type: ignore[index]


@pytest.mark.parametrize(
    "extra,code",
    [
        (("--max-repeat-rate-bp", "-1"), "percent_out_of_range"),
        (("--max-repeat-rate-bp", "10001"), "percent_out_of_range"),
        (("--repeat-window-days", "-1"), "bad_repeat_window"),
        (("--repeat-window-days", "3651"), "bad_repeat_window"),
        (("--top", "-1"), "negative_value"),
    ],
)
def test_numeric_option_validation(run: Runner, extra: tuple[str, str], code: str) -> None:
    _seeded(run)
    status, payload, _ = run(
        "maintenance", "effectiveness", "--from", JAN[0], "--to", JAN[1], *extra
    )
    assert status == 2
    assert payload["error"] == code  # type: ignore[index]


@pytest.mark.parametrize(
    "extra",
    [
        ("--max-repeat-rate-bp", "0"),
        ("--max-repeat-rate-bp", "10000"),
        ("--repeat-window-days", "0"),
        ("--repeat-window-days", "3650"),
        ("--top", "0"),
    ],
)
def test_numeric_option_boundaries_accepted(run: Runner, extra: tuple[str, str]) -> None:
    _seeded(run)
    status, _ = _report(run, *extra)
    assert status == 0


@pytest.mark.parametrize(
    "start,end",
    [
        ("not-a-date", "2026-02-01"),
        ("2026-01-01", "2026-13-01"),
        ("2026-01-01T00:00:00", "2026-02-01"),
        ("2026-01-01", "2026-02-01T00:00:00"),
    ],
)
def test_bad_bound_formats_rejected(run: Runner, start: str, end: str) -> None:
    _seeded(run)
    status, payload, _ = run("maintenance", "effectiveness", "--from", start, "--to", end)
    assert status == 2
    assert "error" in payload  # type: ignore[operator]


@pytest.mark.parametrize(
    "argv",
    [
        ("maintenance", "effectiveness"),
        ("maintenance", "effectiveness", "--from", "2026-01-01"),
        ("maintenance", "effectiveness", "--to", "2026-02-01"),
        (
            "maintenance",
            "effectiveness",
            "--from",
            "2026-01-01",
            "--to",
            "2026-02-01",
            "--max-repeat-rate-bp",
            "1.5",
        ),
        (
            "maintenance",
            "effectiveness",
            "--from",
            "2026-01-01",
            "--to",
            "2026-02-01",
            "--repeat-window-days",
            "thirty",
        ),
        (
            "maintenance",
            "effectiveness",
            "--from",
            "2026-01-01",
            "--to",
            "2026-02-01",
            "--top",
            "2.5",
        ),
        (
            "maintenance",
            "effectiveness",
            "--from",
            "2026-01-01",
            "--to",
            "2026-02-01",
            "--bogus",
            "1",
        ),
    ],
)
def test_argparse_rejects_missing_and_non_integer(run: Runner, argv: tuple[str, ...]) -> None:
    with pytest.raises(SystemExit):
        run(*argv)


def test_module_api_validation_and_defaults(db_path: Path, run: Runner) -> None:
    _seeded(run)
    start = parse_instant("2026-01-01T00:00:00Z")
    end = parse_instant("2026-02-01T00:00:00Z")
    with Store(db_path) as store:
        report = maintenance_effectiveness.effectiveness_report(store, start=start, end=end)
        assert report["max_repeat_rate_bp"] == 2000
        assert report["repeat_window_days"] == 30
        assert report["rollup"]["assets"] == 1
        with pytest.raises(Exception) as caught:
            maintenance_effectiveness.effectiveness_report(store, start=end, end=start)
        assert getattr(caught.value, "code", None) == "bad_period"
        with pytest.raises(Exception) as caught:
            maintenance_effectiveness.effectiveness_report(
                store, start=start, end=end, repeat_window_days=3651
            )
        assert getattr(caught.value, "code", None) == "bad_repeat_window"


# ---------------------------------------------------------------- surface / text / read-only


def test_leaf_is_a_read_and_parser_defaults() -> None:
    leaves = leaf_commands(build_parser())
    assert "maintenance effectiveness" in leaves
    assert "maintenance effectiveness" not in MUTATING
    args = build_parser().parse_args(
        ["maintenance", "effectiveness", "--from", "2026-01-01", "--to", "2026-02-01"]
    )
    assert args.from_at == "2026-01-01"
    assert args.to_at == "2026-02-01"
    assert args.site is None
    assert args.max_repeat_rate_bp == 2000
    assert args.repeat_window_days == 30
    assert args.top == 10


def test_text_output_headline_table_and_chase_lists(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _work(run, db_path, "WO-FIX", kind="corrective", completed_at="2026-01-02T00:00:00Z")
    _work(run, db_path, "WO-PLAN", kind="preventive", completed_at="2026-01-03T00:00:00Z")
    _fault(run, db_path, "F-REPEAT", detected_at="2026-01-06T00:00:00Z", severity="critical")
    _fault(
        run,
        db_path,
        "F-BAD",
        detected_at="2026-01-08T00:00:00Z",
        resolved_at="2026-01-07T00:00:00Z",
    )
    status, _, text = run(
        "maintenance",
        "effectiveness",
        "--from",
        JAN[0],
        "--to",
        JAN[1],
        "--site",
        "SITE-01",
        "--repeat-window-days",
        "5",
        as_json=False,
    )
    assert status == 1
    assert "SITE-01 maintenance effectiveness" in text
    assert "2 faults" in text
    assert "MTBF" in text
    assert "MTTR n/a" in text
    assert "1 repeat faults within 5d (50.00%, max 2000bp)" in text
    assert "completed work 2 planned 50.00% unplanned 50.00%" in text
    assert "solar_array" in text
    assert "wind_turbine" in text
    assert "over repeat threshold: solar_array" in text
    assert "repeat F-REPEAT on PV-01 at SITE-01" in text
    assert "4d after work_order WO-FIX" in text
    assert "inconsistent fault F-BAD on PV-01 at SITE-01: resolved_before_detected" in text


def test_text_output_empty_fleet(run: Runner) -> None:
    status, _, text = run(
        "maintenance", "effectiveness", "--from", JAN[0], "--to", JAN[1], as_json=False
    )
    assert status == 0
    assert "fleet maintenance effectiveness" in text
    assert "0 assets, 0 faults" in text
    assert "MTBF n/a MTTR n/a" in text
    assert "planned n/a unplanned n/a" in text


def test_report_is_read_only_and_idempotent(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _fault(
        run, db_path, "F-01", detected_at="2026-01-05T00:00:00Z", resolved_at="2026-01-06T00:00:00Z"
    )
    _work(run, db_path, "WO-01", kind="preventive", completed_at="2026-01-07T00:00:00Z")

    def counts() -> dict[str, int]:
        with sqlite3.connect(db_path) as conn:
            return {
                table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: S608
                for table in ("assets", "faults", "work_orders", "outages", "audit_log")
            }

    before = counts()
    first_status, first = _report(run)
    second_status, second = _report(run)
    assert first_status == second_status == 0
    assert first == second
    assert counts() == before


# ---------------------------------------------------------------- generated cases


@pytest.mark.parametrize(
    "gap_days,expected_repeat",
    [
        (0, 1),
        (1, 1),
        (7, 1),
        (29, 1),
        (30, 1),
        (31, 0),
        (60, 0),
    ],
)
def test_generated_repeat_gap_matrix(
    run: Runner, db_path: Path, gap_days: int, expected_repeat: int
) -> None:
    _seeded(run)
    _work(run, db_path, "WO-FIX", kind="corrective", completed_at="2026-01-01T00:00:00Z")
    moment = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(days=gap_days)
    detected = moment.strftime("%Y-%m-%dT%H:%M:%SZ")
    start, end = ("2026-01-01", "2026-03-15") if gap_days > 30 else JAN
    _fault(run, db_path, "F-01", detected_at=detected)
    _, report = _report(run, "--max-repeat-rate-bp", "10000", start=start, end=end)
    assert report["rollup"]["repeat_faults"] == expected_repeat
    if expected_repeat:
        assert report["repeat_faults"][0]["gap_days"] == gap_days
        assert report["repeat_faults"][0]["gap_seconds"] == gap_days * 86_400


@pytest.mark.parametrize(
    "window_days,expected_repeat",
    [
        (0, 0),
        (1, 0),
        (6, 0),
        (7, 1),
        (8, 1),
        (90, 1),
    ],
)
def test_generated_repeat_window_matrix(
    run: Runner, db_path: Path, window_days: int, expected_repeat: int
) -> None:
    _seeded(run)
    _fault(
        run, db_path, "F-01", detected_at="2026-01-02T00:00:00Z", resolved_at="2026-01-03T00:00:00Z"
    )
    _fault(run, db_path, "F-02", detected_at="2026-01-10T00:00:00Z")
    _, report = _report(
        run, "--repeat-window-days", str(window_days), "--max-repeat-rate-bp", "10000"
    )
    assert report["repeat_window_days"] == window_days
    assert report["rollup"]["repeat_faults"] == expected_repeat


@pytest.mark.parametrize(
    "repair_hours,mean_seconds,median_seconds",
    [
        ((2,), 7200, 7200),
        ((1, 2), 5400, 5400),
        ((1, 2, 9), 14_400, 7200),
        ((4, 4, 4, 4), 14_400, 14_400),
        ((1, 1, 1, 25), 25_200, 3600),
        ((24, 48, 72), 172_800, 172_800),
        ((1, 3, 5, 7, 9), 18_000, 18_000),
    ],
)
def test_generated_mttr_sets(
    run: Runner,
    db_path: Path,
    repair_hours: tuple[int, ...],
    mean_seconds: int,
    median_seconds: int,
) -> None:
    _seeded(run)
    for index, hours in enumerate(repair_hours):
        _asset(run, f"PV-4{index}")
        _fault(
            run,
            db_path,
            f"F-{index}",
            f"PV-4{index}",
            detected_at="2026-01-05T00:00:00Z",
            resolved_at=f"2026-01-{5 + hours // 24:02d}T{hours % 24:02d}:00:00Z",
        )
    _, report = _report(run)
    assert report["rollup"]["faults_resolved"] == len(repair_hours)
    assert report["rollup"]["mttr_seconds"] == mean_seconds
    assert report["rollup"]["mttr_median_seconds"] == median_seconds
    assert report["rollup"]["repair_seconds_total"] == sum(repair_hours) * 3600


@pytest.mark.parametrize(
    "assets,faults,expected_mtbf",
    [
        (1, 1, JAN_SECONDS),
        (1, 2, JAN_SECONDS // 2),
        (2, 1, 2 * JAN_SECONDS),
        (2, 3, 2 * JAN_SECONDS // 3),
        (3, 7, 3 * JAN_SECONDS // 7),
        (5, 5, JAN_SECONDS),
        (4, 9, 4 * JAN_SECONDS // 9),
    ],
)
def test_generated_mtbf_matrix(
    run: Runner, db_path: Path, assets: int, faults: int, expected_mtbf: int
) -> None:
    _seeded(run)
    for index in range(1, assets):
        _asset(run, f"PV-5{index}")
    for index in range(faults):
        _fault(run, db_path, f"F-{index}", detected_at=f"2026-01-{3 + index:02d}T00:00:00Z")
    _, report = _report(run)
    assert report["rollup"]["assets"] == assets
    assert report["rollup"]["faults"] == faults
    assert report["rollup"]["exposure_seconds"] == assets * JAN_SECONDS
    assert report["rollup"]["mtbf_seconds"] == expected_mtbf


def test_generated_fleet_cross_kind_aggregation(run: Runner, db_path: Path) -> None:
    """A seeded fleet whose expected figures are tallied from the seed.

    Two assets per kind. Fault seed rows are (asset, detected day,
    repair days or None, severity); work rows are (asset, kind,
    completed day). Expected values are computed here from those
    tables with plain arithmetic, not read back from the report.
    """
    _site(run)
    fleet = [
        ("PV-01", "solar_array"),
        ("PV-02", "solar_array"),
        ("WT-01", "wind_turbine"),
        ("WT-02", "wind_turbine"),
        ("BAT-01", "battery"),
        ("BAT-02", "battery"),
        ("INV-01", "inverter"),
        ("INV-02", "inverter"),
    ]
    for code, kind in fleet:
        _asset(run, code, kind=kind)
    fault_seed = [
        ("PV-01", 3, 1, "minor"),
        ("PV-01", 20, 2, "major"),
        ("PV-02", 6, None, "critical"),
        ("WT-01", 4, 3, "major"),
        ("WT-01", 25, 1, "minor"),
        ("WT-02", 8, 2, "major"),
        ("BAT-01", 5, 4, "critical"),
        ("BAT-02", 12, None, "minor"),
        ("INV-01", 7, 1, "major"),
        ("INV-02", 15, 5, "minor"),
    ]
    for index, (asset, day, repair_days, severity) in enumerate(fault_seed):
        resolved = f"2026-01-{day + repair_days:02d}T00:00:00Z" if repair_days else None
        _fault(
            run,
            db_path,
            f"F-{index:02d}",
            asset,
            detected_at=f"2026-01-{day:02d}T00:00:00Z",
            severity=severity,
            resolved_at=resolved,
        )
    work_seed = [
        ("PV-01", "preventive", 10),
        ("PV-02", "preventive", 11),
        ("WT-01", "corrective", 12),
        ("WT-02", "preventive", 13),
        ("BAT-01", "corrective", 14),
        ("BAT-02", "upgrade", 15),
        ("INV-01", "preventive", 16),
        ("INV-02", "corrective", 17),
    ]
    for index, (asset, kind, day) in enumerate(work_seed):
        _work(
            run,
            db_path,
            f"WO-{index:02d}",
            asset,
            kind=kind,
            completed_at=f"2026-01-{day:02d}T00:00:00Z",
        )
    status, report = _report(run, "--max-repeat-rate-bp", "10000")
    assert status == 0
    rollup = report["rollup"]
    assert rollup["assets"] == 8
    assert rollup["exposure_seconds"] == 8 * JAN_SECONDS
    assert rollup["faults"] == 10
    assert rollup["faults_by_severity"] == {"minor": 4, "major": 4, "critical": 2}
    assert rollup["faults_resolved"] == 8
    assert rollup["faults_unresolved"] == 2
    # Repair days 1,2,3,1,2,4,1,5 sum to 19 days over 8 faults.
    assert rollup["repair_seconds_total"] == 19 * 86_400
    assert rollup["mttr_seconds"] == 19 * 86_400 // 8
    assert rollup["mtbf_seconds"] == 8 * JAN_SECONDS // 10
    assert rollup["work_completed"] == 8
    assert rollup["planned_work"] == 4
    assert rollup["unplanned_work"] == 3
    assert rollup["upgrade_work"] == 1
    assert rollup["planned_share_bp"] == 5000
    assert rollup["unplanned_share_bp"] == 3750
    assert rollup["upgrade_share_bp"] == 1250
    # Repeats: PV-01 second fault 16d after its first fault repair;
    # WT-01 second fault 13d after its corrective completion (the
    # latest prior repair, ahead of its first fault repair).
    assert rollup["repeat_faults"] == 2
    assert rollup["repeats_after_fault_repair"] == 1
    assert rollup["repeats_after_corrective_work"] == 1
    assert rollup["repeat_rate_bp"] == 2000
    expected_by_kind = {
        "solar_array": (3, 2, 2),
        "wind_turbine": (3, 3, 2),
        "battery": (2, 1, 2),
        "inverter": (2, 2, 2),
    }
    for kind, (faults, resolved, work) in expected_by_kind.items():
        row = _kind(report, kind)
        assert row["assets"] == 2
        assert row["faults"] == faults
        assert row["faults_resolved"] == resolved
        assert row["work_completed"] == work
        assert row["exposure_seconds"] == 2 * JAN_SECONDS
        assert row["mtbf_seconds"] == 2 * JAN_SECONDS // faults
    assert _kind(report, "solar_array")["repeat_faults"] == 1
    assert _kind(report, "wind_turbine")["repeat_faults"] == 1
    assert _kind(report, "battery")["repeat_faults"] == 0
    assert _kind(report, "inverter")["repeat_faults"] == 0
    # Kind figures sum back to the fleet rollup.
    for field in (
        "assets",
        "faults",
        "faults_resolved",
        "work_completed",
        "repeat_faults",
        "exposure_seconds",
        "repair_seconds_total",
    ):
        assert sum(row[field] for row in report["by_kind"]) == rollup[field]


def test_generated_repeat_chain_lengths(run: Runner, db_path: Path) -> None:
    """Chains of length n produce n-1 repeats at a known rate."""
    _seeded(run)
    for index in range(6):
        day = 2 + index * 4
        _fault(
            run,
            db_path,
            f"F-{index}",
            detected_at=f"2026-01-{day:02d}T00:00:00Z",
            resolved_at=f"2026-01-{day + 1:02d}T00:00:00Z",
        )
    _, report = _report(run, "--max-repeat-rate-bp", "10000")
    assert report["rollup"]["faults"] == 6
    assert report["rollup"]["repeat_faults"] == 5
    # 5/6 = 8333.33bp -> 8333.
    assert report["rollup"]["repeat_rate_bp"] == 8333
    assert report["rollup"]["repeat_rate"] == "83.33%"
    gaps = [row["gap_days"] for row in report["repeat_faults"]]
    assert gaps == [3, 3, 3, 3, 3]


def test_generated_multi_site_fleet_sums(run: Runner, db_path: Path) -> None:
    for site_index in range(3):
        site = f"SITE-0{site_index + 1}"
        _site(run, site)
        _asset(run, f"PV-{site_index}", site=site)
        _fault(
            run,
            db_path,
            f"F-{site_index}",
            f"PV-{site_index}",
            detected_at="2026-01-05T00:00:00Z",
            resolved_at=f"2026-01-{6 + site_index:02d}T00:00:00Z",
        )
        _work(
            run,
            db_path,
            f"WO-{site_index}",
            f"PV-{site_index}",
            kind="preventive",
            completed_at="2026-01-10T00:00:00Z",
        )
    _, fleet = _report(run)
    assert fleet["rollup"]["assets"] == 3
    assert fleet["rollup"]["faults"] == 3
    # Repairs of 1, 2 and 3 days: mean and median both 2 days.
    assert fleet["rollup"]["mttr_seconds"] == 2 * 86_400
    assert fleet["rollup"]["mttr_median_seconds"] == 2 * 86_400
    assert fleet["rollup"]["planned_share_bp"] == 10_000
    for site_index in range(3):
        _, one = _report(run, "--site", f"SITE-0{site_index + 1}")
        assert one["rollup"]["assets"] == 1
        assert one["rollup"]["faults"] == 1
        assert one["rollup"]["mttr_seconds"] == (1 + site_index) * 86_400
