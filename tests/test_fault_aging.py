"""Fleet fault aging report: severity/band aging, repeats, time to close.

Everything is seeded through the CLI entry point (site/asset/fault
lifecycle). The one exception is ``resolved_at``: the status command
stamps ``now``, so closed faults are moved into the report window
with a direct database update of that stamp, exactly the
import/restore/direct-edit route an aging audit exists to catch --
which is also how the inconsistent rows (missing/early resolution
stamps, an open fault carrying one) are produced. Statuses
themselves always arrive via the real transitions.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from solvara.cli_mutating import MUTATING
from tests.conftest import Runner

AS_OF = "2026-03-28"  # evaluated at 2026-03-29T00:00:00Z, end of day
# The default 90-day window is [2025-12-29T00:00:00Z, 2026-03-29T00:00:00Z).


def aging(run: Runner, as_of: str = AS_OF, *extra: str) -> tuple[int, dict, str]:  # type: ignore[type-arg]
    status, payload, text = run("fault", "aging", "--as-of", as_of, *extra)
    report = (
        payload["fault_aging"] if isinstance(payload, dict) and "fault_aging" in payload else {}
    )
    return status, report, text


def item(report: dict, code: str) -> dict:  # type: ignore[type-arg]
    return next(entry for entry in report["faults"] if entry["code"] == code)


def add_site(run: Runner, code: str) -> None:
    status, payload, _ = run(
        "site", "add", code, "--name", code, "--kind", "hybrid", "--grid-limit-kw", "500"
    )
    assert status == 0, payload


def add_asset(run: Runner, code: str, site: str = "SITE-01", kind: str = "solar_array") -> None:
    status, payload, _ = run(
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
        "100",
    )
    assert status == 0, payload


def set_resolved_at(db_path: Path, code: str, resolved_at: str | None) -> None:
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE faults SET resolved_at = ? WHERE code = ?", (resolved_at, code))


def fault(
    run: Runner,
    code: str,
    *,
    asset: str = "PV-01",
    detected: str = "2026-03-01T00:00:00Z",
    severity: str = "major",
    status: str = "open",
    db_path: Path | None = None,
    resolved_at: str | None = None,
    clear_resolved: bool = False,
) -> None:
    """Record one fault through the CLI, then age its resolution stamp."""
    added = run(
        "fault",
        "add",
        code,
        "--asset",
        asset,
        "--detected-at",
        detected,
        "--severity",
        severity,
        "--description",
        f"{code} description",
    )
    assert added[0] == 0, added
    if status == "acknowledged":
        assert run("fault", "status", code, "acknowledged")[0] == 0
    elif status == "resolved":
        assert run("fault", "status", code, "resolved", "--resolution", "fixed")[0] == 0
    if resolved_at is not None:
        assert db_path is not None
        set_resolved_at(db_path, code, resolved_at)
    if clear_resolved:
        assert db_path is not None
        set_resolved_at(db_path, code, None)


def test_empty_fleet_is_clean_and_fully_shaped(seeded: Runner) -> None:
    status, report, _ = aging(seeded)
    assert status == 0
    assert report["as_of"] == AS_OF
    assert report["as_of_end_exclusive"] == "2026-03-29T00:00:00Z"
    assert report["site"] is None
    assert report["max_age_days"] == 30
    assert report["window_days"] == 90
    assert report["window_start"] == "2025-12-29T00:00:00Z"
    assert report["window_end_exclusive"] == "2026-03-29T00:00:00Z"
    assert report["repeat_min"] == 2
    assert report["attention_required"] is False
    assert report["faults"] == []
    assert report["critical_old"] == []
    assert report["beyond_max_age"] == []
    assert report["oldest_items"] == []
    assert report["repeat_assets"] == []
    assert report["inconsistent_resolved"] == []
    assert report["rules"]["severities"] == ["minor", "major", "critical"]
    assert report["rules"]["open_statuses"] == ["open", "acknowledged"]
    assert report["rules"]["age_bands"] == ["0_7", "8_30", "31_60", "61_90", "over_90"]
    for severity in ("minor", "major", "critical"):
        summary = report["by_severity"][severity]
        assert summary["count"] == 0
        assert summary["mean_age_days"] is None
        assert summary["median_age_days"] is None
        assert summary["max_age_days"] is None
        assert summary["oldest"] is None
        assert summary["buckets"] == {"0_7": 0, "8_30": 0, "31_60": 0, "61_90": 0, "over_90": 0}
    assert [band["band"] for band in report["bands"]] == [
        "0_7",
        "8_30",
        "31_60",
        "61_90",
        "over_90",
    ]
    assert all(band["count"] == 0 for band in report["bands"])
    closed = report["closed"]
    assert closed["count"] == 0
    assert closed["mean_close_days"] is None
    assert closed["median_close_seconds"] is None
    assert closed["faults"] == []
    assert report["sites"] == [
        {
            "site": "SITE-01",
            "total": 0,
            "open": 0,
            "by_status": {"open": 0, "acknowledged": 0, "resolved": 0},
            "open_by_severity": {"minor": 0, "major": 0, "critical": 0},
            "buckets": {"0_7": 0, "8_30": 0, "31_60": 0, "61_90": 0, "over_90": 0},
            "oldest_open_age_days": None,
            "beyond_max_age": 0,
            "critical_old": 0,
            "closed_in_window": 0,
            "mean_close_days": None,
            "repeat_assets": 0,
            "attention_required": False,
        }
    ]
    rollup = report["rollup"]
    assert rollup["total"] == 0
    assert rollup["open"] == 0
    assert rollup["resolved"] == 0
    assert rollup["mean_age_days"] is None
    assert rollup["oldest_age_days"] is None
    assert rollup["sites"] == 1
    assert rollup["attention_required"] is False


def test_no_sites_at_all(run: Runner) -> None:
    status, report, _ = aging(run)
    assert status == 0
    assert report["sites"] == []
    assert report["rollup"]["sites"] == 0
    assert report["rollup"]["total"] == 0


def test_open_faults_by_severity_band_and_status(seeded: Runner) -> None:
    fault(seeded, "F-CRIT-OLD", detected="2026-01-01T00:00:00Z", severity="critical")  # 87d
    fault(
        seeded,
        "F-MAJ-ACK",
        asset="BAT-01",
        detected="2026-02-26T00:00:00Z",
        severity="major",
        status="acknowledged",
    )  # 31d
    fault(seeded, "F-MIN-NEW", detected="2026-03-22T00:00:00Z", severity="minor")  # 7d
    fault(
        seeded, "F-CRIT-NEW", asset="BAT-01", detected="2026-03-01T00:00:00Z", severity="critical"
    )  # 28d
    status, report, _ = aging(seeded)
    assert status == 1  # the 87-day critical fault is beyond 30 days
    assert report["attention_required"] is True
    # Oldest first.
    assert [entry["code"] for entry in report["faults"]] == [
        "F-CRIT-OLD",
        "F-MAJ-ACK",
        "F-CRIT-NEW",
        "F-MIN-NEW",
    ]
    old = item(report, "F-CRIT-OLD")
    assert old["asset"] == "PV-01"
    assert old["asset_kind"] == "solar_array"
    assert old["site"] == "SITE-01"
    assert old["severity"] == "critical"
    assert old["status"] == "open"
    assert old["age_days"] == 87
    assert old["age_seconds"] == 87 * 86400
    assert old["age_hours"] == 2088.0
    assert old["band"] == "61_90"
    assert old["beyond_max_age"] is True
    assert old["critical_old"] is True
    assert old["future_dated"] is False
    assert old["flags"] == ["critical_old", "beyond_max_age"]
    assert old["description"] == "F-CRIT-OLD description"
    ack = item(report, "F-MAJ-ACK")
    assert ack["status"] == "acknowledged"
    assert ack["age_days"] == 31
    assert ack["band"] == "31_60"
    assert ack["beyond_max_age"] is True
    assert ack["critical_old"] is False  # only critical faults fail the report
    assert ack["flags"] == ["beyond_max_age"]
    assert item(report, "F-MIN-NEW")["band"] == "0_7"
    assert item(report, "F-CRIT-NEW")["band"] == "8_30"
    assert item(report, "F-CRIT-NEW")["flags"] == []
    critical = report["by_severity"]["critical"]
    assert critical["count"] == 2
    assert critical["buckets"] == {"0_7": 0, "8_30": 1, "31_60": 0, "61_90": 1, "over_90": 0}
    assert critical["by_status"] == {"open": 2, "acknowledged": 0}
    assert critical["mean_age_days"] == 57.5
    assert critical["median_age_days"] == 58  # half-up midpoint of 28 and 87
    assert critical["max_age_days"] == 87
    assert critical["oldest"] == {"code": "F-CRIT-OLD", "age_days": 87}
    assert critical["beyond_max_age"] == 1
    assert critical["critical_old"] == 1
    assert report["by_severity"]["major"]["count"] == 1
    assert report["by_severity"]["minor"]["mean_age_days"] == 7.0
    assert report["by_status"]["open"]["count"] == 3
    assert report["by_status"]["acknowledged"]["count"] == 1
    assert report["by_status"]["acknowledged"]["by_severity"] == {
        "minor": 0,
        "major": 1,
        "critical": 0,
    }
    bands = {band["band"]: band for band in report["bands"]}
    assert bands["0_7"]["by_severity"] == {"minor": 1, "major": 0, "critical": 0}
    assert bands["31_60"]["by_status"] == {"open": 0, "acknowledged": 1}
    assert bands["61_90"]["critical_old"] == 1
    assert bands["over_90"]["count"] == 0
    assert [entry["code"] for entry in report["critical_old"]] == ["F-CRIT-OLD"]
    assert report["beyond_max_age"] == ["F-CRIT-OLD", "F-MAJ-ACK"]
    assert [entry["code"] for entry in report["oldest_items"]] == [
        "F-CRIT-OLD",
        "F-MAJ-ACK",
        "F-CRIT-NEW",
        "F-MIN-NEW",
    ]
    rollup = report["rollup"]
    assert rollup["total"] == 4
    assert rollup["open"] == 4
    assert rollup["by_status"] == {"open": 3, "acknowledged": 1, "resolved": 0}
    assert rollup["open_by_severity"] == {"minor": 1, "major": 1, "critical": 2}
    assert rollup["buckets"] == {"0_7": 1, "8_30": 1, "31_60": 1, "61_90": 1, "over_90": 0}
    assert rollup["mean_age_days"] == 38.25
    assert rollup["median_age_days"] == 30  # half-up midpoint of 28 and 31
    assert rollup["oldest_age_days"] == 87
    assert rollup["critical_old"] == 1
    assert rollup["sites_with_critical_old"] == 1


@pytest.mark.parametrize(
    ("detected", "age_days", "band"),
    [
        ("2026-03-28T12:00:00Z", 0, "0_7"),
        ("2026-03-22T00:00:00Z", 7, "0_7"),
        ("2026-03-21T00:00:00Z", 8, "8_30"),
        ("2026-02-27T00:00:00Z", 30, "8_30"),
        ("2026-02-26T00:00:00Z", 31, "31_60"),
        ("2026-01-28T00:00:00Z", 60, "31_60"),
        ("2026-01-27T00:00:00Z", 61, "61_90"),
        ("2025-12-29T00:00:00Z", 90, "61_90"),
        ("2025-12-28T00:00:00Z", 91, "over_90"),
    ],
)
def test_age_band_boundaries(seeded: Runner, detected: str, age_days: int, band: str) -> None:
    fault(seeded, "F-BAND", detected=detected, severity="minor")
    status, report, _ = aging(seeded)
    assert status == 0
    found = item(report, "F-BAND")
    assert found["age_days"] == age_days
    assert found["band"] == band
    assert report["rollup"]["buckets"][band] == 1


def test_critical_exactly_at_max_age_passes(seeded: Runner) -> None:
    fault(seeded, "F-EDGE", detected="2026-02-27T00:00:00Z", severity="critical")  # 30d
    status, report, _ = aging(seeded)
    assert status == 0
    assert item(report, "F-EDGE")["age_days"] == 30
    assert item(report, "F-EDGE")["beyond_max_age"] is False
    assert report["attention_required"] is False


def test_critical_one_second_past_whole_day_allowance_still_passes(
    seeded: Runner,
) -> None:
    # Age is whole days: 30 days and one second is still age 30.
    fault(seeded, "F-EDGE", detected="2026-02-26T23:59:59Z", severity="critical")
    status, report, _ = aging(seeded)
    assert status == 0
    assert item(report, "F-EDGE")["age_seconds"] == 30 * 86400 + 1
    assert item(report, "F-EDGE")["age_days"] == 30
    assert item(report, "F-EDGE")["critical_old"] is False


def test_critical_one_day_past_max_age_fails(seeded: Runner) -> None:
    fault(seeded, "F-OLD", detected="2026-02-26T00:00:00Z", severity="critical")  # 31d
    status, report, _ = aging(seeded)
    assert status == 1
    assert item(report, "F-OLD")["flags"] == ["critical_old", "beyond_max_age"]
    assert [entry["code"] for entry in report["critical_old"]] == ["F-OLD"]


def test_acknowledged_critical_also_fails(seeded: Runner) -> None:
    fault(
        seeded,
        "F-ACK-OLD",
        detected="2026-01-15T00:00:00Z",
        severity="critical",
        status="acknowledged",
    )
    status, report, _ = aging(seeded)
    assert status == 1
    assert report["critical_old"][0]["status"] == "acknowledged"


def test_old_major_and_minor_warn_but_pass(seeded: Runner) -> None:
    fault(seeded, "F-MAJ-OLD", detected="2025-11-01T00:00:00Z", severity="major")
    fault(seeded, "F-MIN-OLD", asset="BAT-01", detected="2025-11-01T00:00:00Z", severity="minor")
    status, report, _ = aging(seeded)
    assert status == 0
    assert report["rollup"]["beyond_max_age"] == 2
    assert report["rollup"]["critical_old"] == 0
    assert report["beyond_max_age"] == ["F-MAJ-OLD", "F-MIN-OLD"] or set(
        report["beyond_max_age"]
    ) == {"F-MAJ-OLD", "F-MIN-OLD"}


def test_custom_max_age_days(seeded: Runner) -> None:
    fault(seeded, "F-CRIT", detected="2026-03-18T00:00:00Z", severity="critical")  # 11d
    assert aging(seeded)[0] == 0
    assert aging(seeded, AS_OF, "--max-age-days", "11")[0] == 0
    status, report, _ = aging(seeded, AS_OF, "--max-age-days", "10")
    assert status == 1
    assert report["max_age_days"] == 10
    assert report["rollup"]["critical_old"] == 1
    assert aging(seeded, AS_OF, "--max-age-days", "365")[0] == 0


def test_max_age_zero(seeded: Runner) -> None:
    fault(seeded, "F-TODAY", detected="2026-03-28T12:00:00Z", severity="critical")
    assert aging(seeded, AS_OF, "--max-age-days", "0")[0] == 0
    fault(
        seeded, "F-YDAY", asset="BAT-01", detected="2026-03-27T00:00:00Z", severity="critical"
    )  # 2d at the bound
    status, report, _ = aging(seeded, AS_OF, "--max-age-days", "0")
    assert status == 1
    assert [entry["code"] for entry in report["critical_old"]] == ["F-YDAY"]


def test_future_dated_fault_clamps_and_flags(seeded: Runner) -> None:
    fault(seeded, "F-FUTURE", detected="2026-04-15T00:00:00Z", severity="critical")
    status, report, _ = aging(seeded)
    assert status == 0
    found = item(report, "F-FUTURE")
    assert found["age_seconds"] == 0
    assert found["age_days"] == 0
    assert found["band"] == "0_7"
    assert found["future_dated"] is True
    assert found["flags"] == ["future_dated"]
    assert report["rollup"]["future_dated"] == 1


def test_detected_exactly_at_bound_is_future_dated(seeded: Runner) -> None:
    fault(seeded, "F-BOUND", detected="2026-03-29T00:00:00Z", severity="minor")
    status, report, _ = aging(seeded)
    assert status == 0
    assert item(report, "F-BOUND")["future_dated"] is True
    assert item(report, "F-BOUND")["age_days"] == 0


def test_resolved_faults_leave_the_open_list(seeded: Runner, db_path: Path) -> None:
    fault(
        seeded,
        "F-DONE",
        detected="2026-01-01T00:00:00Z",
        severity="critical",
        status="resolved",
        db_path=db_path,
        resolved_at="2026-01-11T00:00:00Z",
    )
    fault(seeded, "F-OPEN", asset="BAT-01", detected="2026-03-20T00:00:00Z", severity="minor")
    status, report, _ = aging(seeded)
    assert status == 0  # a resolved critical fault never fails, however old
    assert [entry["code"] for entry in report["faults"]] == ["F-OPEN"]
    assert report["rollup"]["total"] == 2
    assert report["rollup"]["resolved"] == 1
    assert report["rollup"]["open"] == 1
    assert report["by_severity"]["critical"]["count"] == 0


def test_mean_time_to_close_in_window(seeded: Runner, db_path: Path) -> None:
    fault(
        seeded,
        "F-C1",
        detected="2026-03-01T00:00:00Z",
        severity="minor",
        status="resolved",
        db_path=db_path,
        resolved_at="2026-03-03T00:00:00Z",
    )  # 2d
    fault(
        seeded,
        "F-C2",
        asset="BAT-01",
        detected="2026-03-01T00:00:00Z",
        severity="major",
        status="resolved",
        db_path=db_path,
        resolved_at="2026-03-05T00:00:00Z",
    )  # 4d
    fault(
        seeded,
        "F-C3",
        detected="2026-02-01T00:00:00Z",
        severity="critical",
        status="resolved",
        db_path=db_path,
        resolved_at="2026-02-10T00:00:00Z",
    )  # 9d
    status, report, _ = aging(seeded)
    assert status == 0
    closed = report["closed"]
    assert closed["count"] == 3
    assert closed["mean_close_seconds"] == 5 * 86400
    assert closed["mean_close_days"] == 5.0
    assert closed["mean_close_hours"] == 120.0
    assert closed["median_close_seconds"] == 4 * 86400
    assert closed["median_close_days"] == 4.0
    assert closed["min_close_seconds"] == 2 * 86400
    assert closed["max_close_seconds"] == 9 * 86400
    assert closed["max_close_days"] == 9.0
    # Slowest close first.
    assert [entry["code"] for entry in closed["faults"]] == ["F-C3", "F-C2", "F-C1"]
    assert closed["faults"][0]["close_days"] == 9.0
    assert closed["faults"][0]["severity"] == "critical"
    assert closed["by_severity"]["minor"]["mean_close_days"] == 2.0
    assert closed["by_severity"]["major"]["count"] == 1
    assert closed["by_severity"]["critical"]["max_close_days"] == 9.0
    assert report["rollup"]["closed_in_window"] == 3
    assert report["rollup"]["mean_close_days"] == 5.0
    site = report["sites"][0]
    assert site["closed_in_window"] == 3
    assert site["mean_close_days"] == 5.0


def test_close_time_uses_exact_seconds(seeded: Runner, db_path: Path) -> None:
    fault(
        seeded,
        "F-H1",
        detected="2026-03-01T00:00:00Z",
        severity="minor",
        status="resolved",
        db_path=db_path,
        resolved_at="2026-03-01T12:00:00Z",
    )  # 12h
    fault(
        seeded,
        "F-H2",
        asset="BAT-01",
        detected="2026-03-01T00:00:00Z",
        severity="minor",
        status="resolved",
        db_path=db_path,
        resolved_at="2026-03-02T12:00:00Z",
    )  # 36h
    _, report, _ = aging(seeded)
    closed = report["closed"]
    assert closed["mean_close_seconds"] == 86400
    assert closed["mean_close_hours"] == 24.0
    assert closed["mean_close_days"] == 1.0
    assert closed["median_close_seconds"] == 86400
    by_code = {entry["code"]: entry for entry in closed["faults"]}
    assert by_code["F-H1"]["close_hours"] == 12.0
    assert by_code["F-H1"]["close_days"] == 0.5
    assert by_code["F-H2"]["close_days"] == 1.5


def test_closed_window_boundaries(seeded: Runner, db_path: Path) -> None:
    # Resolved exactly at the window start: inside.
    fault(
        seeded,
        "F-AT-START",
        detected="2025-12-20T00:00:00Z",
        severity="minor",
        status="resolved",
        db_path=db_path,
        resolved_at="2025-12-29T00:00:00Z",
    )
    # Resolved one second before the window: outside.
    fault(
        seeded,
        "F-BEFORE",
        asset="BAT-01",
        detected="2025-12-20T00:00:00Z",
        severity="minor",
        status="resolved",
        db_path=db_path,
        resolved_at="2025-12-28T23:59:59Z",
    )
    # Resolved exactly at the as-of bound: outside (half-open).
    fault(
        seeded,
        "F-AT-BOUND",
        detected="2026-03-01T00:00:00Z",
        severity="minor",
        status="resolved",
        db_path=db_path,
        resolved_at="2026-03-29T00:00:00Z",
    )
    # Resolved after the bound: outside, and not open either (current status).
    fault(
        seeded,
        "F-AFTER",
        asset="BAT-01",
        detected="2026-03-01T00:00:00Z",
        severity="critical",
        status="resolved",
        db_path=db_path,
        resolved_at="2026-04-10T00:00:00Z",
    )
    # Detected long before the window but resolved inside it: inside.
    fault(
        seeded,
        "F-LONG",
        detected="2025-06-01T00:00:00Z",
        severity="major",
        status="resolved",
        db_path=db_path,
        resolved_at="2026-03-28T00:00:00Z",
    )
    status, report, _ = aging(seeded)
    assert status == 0
    codes = [entry["code"] for entry in report["closed"]["faults"]]
    assert set(codes) == {"F-AT-START", "F-LONG"}
    assert report["closed"]["count"] == 2
    assert report["rollup"]["resolved"] == 5
    assert report["faults"] == []


def test_custom_window_days(seeded: Runner, db_path: Path) -> None:
    fault(
        seeded,
        "F-RECENT",
        detected="2026-03-20T00:00:00Z",
        severity="minor",
        status="resolved",
        db_path=db_path,
        resolved_at="2026-03-22T00:00:00Z",
    )
    fault(
        seeded,
        "F-OLDER",
        asset="BAT-01",
        detected="2026-02-01T00:00:00Z",
        severity="minor",
        status="resolved",
        db_path=db_path,
        resolved_at="2026-02-05T00:00:00Z",
    )
    _, wide, _ = aging(seeded)
    assert wide["closed"]["count"] == 2
    status, narrow, _ = aging(seeded, AS_OF, "--window-days", "7")
    assert status == 0
    assert narrow["window_days"] == 7
    assert narrow["window_start"] == "2026-03-22T00:00:00Z"
    assert [entry["code"] for entry in narrow["closed"]["faults"]] == ["F-RECENT"]
    assert narrow["closed"]["mean_close_days"] == 2.0


def test_inconsistent_resolved_rows_are_flagged_and_excluded(seeded: Runner, db_path: Path) -> None:
    fault(
        seeded,
        "F-NOSTAMP",
        detected="2026-03-01T00:00:00Z",
        severity="major",
        status="resolved",
        db_path=db_path,
        clear_resolved=True,
    )
    fault(
        seeded,
        "F-EARLY",
        asset="BAT-01",
        detected="2026-03-10T00:00:00Z",
        severity="major",
        status="resolved",
        db_path=db_path,
        resolved_at="2026-03-01T00:00:00Z",
    )
    fault(
        seeded,
        "F-GOOD",
        detected="2026-03-01T00:00:00Z",
        severity="minor",
        status="resolved",
        db_path=db_path,
        resolved_at="2026-03-04T00:00:00Z",
    )
    status, report, _ = aging(seeded)
    assert status == 0
    assert report["inconsistent_resolved"] == [
        {"code": "F-NOSTAMP", "site": "SITE-01", "asset": "PV-01", "reason": "missing_resolved_at"},
        {
            "code": "F-EARLY",
            "site": "SITE-01",
            "asset": "BAT-01",
            "reason": "resolved_before_detected",
        },
    ]
    assert report["rollup"]["inconsistent_resolved"] == 2
    assert [entry["code"] for entry in report["closed"]["faults"]] == ["F-GOOD"]
    assert report["closed"]["mean_close_days"] == 3.0


def test_open_fault_with_resolved_stamp_is_flagged(seeded: Runner, db_path: Path) -> None:
    fault(
        seeded,
        "F-STAMPED",
        detected="2026-03-01T00:00:00Z",
        severity="major",
        db_path=db_path,
        resolved_at="2026-03-05T00:00:00Z",
    )
    status, report, _ = aging(seeded)
    assert status == 0
    found = item(report, "F-STAMPED")
    assert found["flags"] == ["open_with_resolved_at"]
    assert report["rollup"]["open_with_resolved_at"] == 1
    # It is open, so it never enters the close-time mean.
    assert report["closed"]["count"] == 0


def test_repeat_fault_assets(seeded: Runner, db_path: Path) -> None:
    fault(
        seeded,
        "F-R1",
        detected="2026-02-01T00:00:00Z",
        severity="critical",
        status="resolved",
        db_path=db_path,
        resolved_at="2026-02-03T00:00:00Z",
    )
    fault(seeded, "F-R2", detected="2026-02-20T00:00:00Z", severity="major", status="acknowledged")
    fault(seeded, "F-R3", detected="2026-03-10T00:00:00Z", severity="critical")
    fault(seeded, "F-SOLO", asset="BAT-01", detected="2026-03-10T00:00:00Z", severity="minor")
    status, report, _ = aging(seeded)
    assert status == 0  # F-R3 is 19 days old: inside the allowance
    assert report["rollup"]["repeat_assets"] == 1
    repeat = report["repeat_assets"]
    assert len(repeat) == 1
    row = repeat[0]
    assert row["asset"] == "PV-01"
    assert row["site"] == "SITE-01"
    assert row["asset_kind"] == "solar_array"
    assert row["faults_in_window"] == 3
    assert row["open"] == 2
    assert row["critical"] == 2
    assert row["by_severity"] == {"minor": 0, "major": 1, "critical": 2}
    assert row["by_status"] == {"open": 1, "acknowledged": 1, "resolved": 1}
    assert row["first_detected_at"] == "2026-02-01T00:00:00Z"
    assert row["last_detected_at"] == "2026-03-10T00:00:00Z"
    assert row["span_days"] == 37
    assert row["codes"] == ["F-R1", "F-R2", "F-R3"]
    assert report["sites"][0]["repeat_assets"] == 1
    # Raising the threshold past the count empties the list.
    _, strict, _ = aging(seeded, AS_OF, "--repeat-min", "4")
    assert strict["repeat_assets"] == []
    assert strict["repeat_min"] == 4
    _, exact, _ = aging(seeded, AS_OF, "--repeat-min", "3")
    assert [entry["asset"] for entry in exact["repeat_assets"]] == ["PV-01"]


def test_repeat_window_boundaries(seeded: Runner) -> None:
    # Detected exactly at the window start counts; before it does not.
    fault(seeded, "F-W1", detected="2025-12-29T00:00:00Z", severity="minor")
    fault(seeded, "F-W2", detected="2025-12-28T23:59:59Z", severity="minor")
    fault(seeded, "F-W3", asset="BAT-01", detected="2026-03-28T00:00:00Z", severity="minor")
    fault(
        seeded, "F-W4", asset="BAT-01", detected="2026-03-29T00:00:00Z", severity="minor"
    )  # at the bound: outside the half-open window
    _, report, _ = aging(seeded)
    assert report["repeat_assets"] == []
    fault(seeded, "F-W5", detected="2026-03-01T00:00:00Z", severity="minor")
    _, report, _ = aging(seeded)
    assert [entry["asset"] for entry in report["repeat_assets"]] == ["PV-01"]
    assert report["repeat_assets"][0]["codes"] == ["F-W1", "F-W5"]


def test_repeat_sorting_by_count_then_critical(seeded: Runner) -> None:
    add_asset(seeded, "WT-01", kind="wind_turbine")
    for index, severity in enumerate(("minor", "minor", "minor")):
        fault(seeded, f"F-P{index}", detected="2026-03-01T00:00:00Z", severity=severity)
    for index, severity in enumerate(("critical", "minor")):
        fault(
            seeded,
            f"F-B{index}",
            asset="BAT-01",
            detected="2026-03-02T00:00:00Z",
            severity=severity,
        )
    for index, severity in enumerate(("minor", "minor")):
        fault(
            seeded, f"F-W{index}", asset="WT-01", detected="2026-03-03T00:00:00Z", severity=severity
        )
    _, report, _ = aging(seeded)
    assert [entry["asset"] for entry in report["repeat_assets"]] == [
        "PV-01",
        "BAT-01",
        "WT-01",
    ]
    assert report["repeat_assets"][1]["critical"] == 1


def test_per_site_rollup_includes_empty_sites(seeded: Runner, db_path: Path) -> None:
    add_site(seeded, "SITE-02")
    add_asset(seeded, "PV-02", site="SITE-02")
    add_site(seeded, "SITE-03")  # no assets, no faults: still in the rollup
    fault(seeded, "F-A", detected="2026-01-01T00:00:00Z", severity="critical")
    fault(seeded, "F-B", asset="PV-02", detected="2026-03-20T00:00:00Z", severity="minor")
    fault(
        seeded,
        "F-C",
        asset="PV-02",
        detected="2026-03-01T00:00:00Z",
        severity="major",
        status="resolved",
        db_path=db_path,
        resolved_at="2026-03-06T00:00:00Z",
    )
    status, report, _ = aging(seeded)
    assert status == 1
    sites = {row["site"]: row for row in report["sites"]}
    assert [row["site"] for row in report["sites"]] == ["SITE-01", "SITE-02", "SITE-03"]
    assert sites["SITE-01"]["total"] == 1
    assert sites["SITE-01"]["open"] == 1
    assert sites["SITE-01"]["open_by_severity"] == {"minor": 0, "major": 0, "critical": 1}
    assert sites["SITE-01"]["buckets"]["61_90"] == 1
    assert sites["SITE-01"]["oldest_open_age_days"] == 87
    assert sites["SITE-01"]["critical_old"] == 1
    assert sites["SITE-01"]["attention_required"] is True
    assert sites["SITE-02"]["total"] == 2
    assert sites["SITE-02"]["open"] == 1
    assert sites["SITE-02"]["by_status"] == {"open": 1, "acknowledged": 0, "resolved": 1}
    assert sites["SITE-02"]["oldest_open_age_days"] == 9
    assert sites["SITE-02"]["closed_in_window"] == 1
    assert sites["SITE-02"]["mean_close_days"] == 5.0
    assert sites["SITE-02"]["repeat_assets"] == 1  # PV-02 faulted twice in window
    assert sites["SITE-02"]["attention_required"] is False
    assert sites["SITE-03"]["total"] == 0
    assert sites["SITE-03"]["oldest_open_age_days"] is None
    assert report["rollup"]["sites"] == 3
    assert report["rollup"]["sites_with_critical_old"] == 1


def test_site_scope_filters_everything(seeded: Runner, db_path: Path) -> None:
    add_site(seeded, "SITE-02")
    add_asset(seeded, "PV-02", site="SITE-02")
    fault(seeded, "F-A", detected="2026-01-01T00:00:00Z", severity="critical")
    fault(seeded, "F-B", asset="PV-02", detected="2026-03-20T00:00:00Z", severity="minor")
    fault(
        seeded,
        "F-C",
        asset="PV-02",
        detected="2026-03-01T00:00:00Z",
        severity="major",
        status="resolved",
        db_path=db_path,
        resolved_at="2026-03-06T00:00:00Z",
    )
    # Scoped to the clean site, the old critical elsewhere is out of scope.
    status, scoped, _ = aging(seeded, AS_OF, "--site", "SITE-02")
    assert status == 0
    assert scoped["site"] == "SITE-02"
    assert [entry["code"] for entry in scoped["faults"]] == ["F-B"]
    assert [row["site"] for row in scoped["sites"]] == ["SITE-02"]
    assert scoped["rollup"]["total"] == 2
    assert scoped["rollup"]["critical_old"] == 0
    assert scoped["closed"]["count"] == 1
    assert [entry["asset"] for entry in scoped["repeat_assets"]] == ["PV-02"]
    assert scoped["attention_required"] is False
    status, scoped, _ = aging(seeded, AS_OF, "--site", "SITE-01")
    assert status == 1
    assert scoped["rollup"]["critical_old"] == 1
    assert scoped["closed"]["count"] == 0
    assert scoped["repeat_assets"] == []


def test_oldest_limit(seeded: Runner) -> None:
    for index in range(5):
        fault(seeded, f"F-O{index}", detected=f"2026-03-0{index + 1}T00:00:00Z", severity="minor")
    _, report, _ = aging(seeded)
    assert len(report["oldest_items"]) == 5
    _, limited, _ = aging(seeded, AS_OF, "--oldest", "2")
    assert [entry["code"] for entry in limited["oldest_items"]] == ["F-O0", "F-O1"]
    assert len(limited["faults"]) == 5  # the full open list is not truncated
    _, none, _ = aging(seeded, AS_OF, "--oldest", "0")
    assert none["oldest_items"] == []


def test_open_sorting_ties_break_by_severity_then_code(seeded: Runner) -> None:
    fault(seeded, "F-Z-MIN", detected="2026-03-01T00:00:00Z", severity="minor")
    fault(seeded, "F-A-MIN", asset="BAT-01", detected="2026-03-01T00:00:00Z", severity="minor")
    fault(seeded, "F-M-CRIT", detected="2026-03-01T00:00:00Z", severity="critical")
    fault(seeded, "F-B-MAJ", asset="BAT-01", detected="2026-03-01T00:00:00Z", severity="major")
    _, report, _ = aging(seeded)
    assert [entry["code"] for entry in report["faults"]] == [
        "F-M-CRIT",
        "F-B-MAJ",
        "F-A-MIN",
        "F-Z-MIN",
    ]


def test_earlier_as_of_ages_less(seeded: Runner) -> None:
    fault(seeded, "F-CRIT", detected="2026-01-01T00:00:00Z", severity="critical")
    status, report, _ = aging(seeded, "2026-01-20")
    assert status == 0
    assert item(report, "F-CRIT")["age_days"] == 20
    assert report["window_start"] == "2025-10-23T00:00:00Z"
    assert aging(seeded, "2026-01-30")[0] == 0  # exactly 30 days at the bound
    assert aging(seeded, "2026-01-31")[0] == 1  # 31 days: beyond the allowance


@pytest.mark.parametrize(
    ("extra", "error", "expected_status"),
    [
        (("--as-of", "2026-13-01"), "bad_date", 2),
        (("--as-of", "28-03-2026"), "bad_date", 2),
        (("--as-of", "not-a-date"), "bad_date", 2),
        (("--as-of", "2026-02-30"), "bad_date", 2),
        (("--as-of", AS_OF, "--max-age-days", "-1"), "negative_value", 2),
        (("--as-of", AS_OF, "--window-days", "0"), "non_positive_value", 2),
        (("--as-of", AS_OF, "--window-days", "-7"), "non_positive_value", 2),
        (("--as-of", AS_OF, "--repeat-min", "1"), "bad_threshold", 2),
        (("--as-of", AS_OF, "--repeat-min", "0"), "bad_threshold", 2),
        (("--as-of", AS_OF, "--oldest", "-1"), "negative_value", 2),
        (("--as-of", AS_OF, "--site", "bad code!"), "bad_code", 2),
        (("--as-of", AS_OF, "--site", "SITE-99"), "site_not_found", 1),
    ],
)
def test_bad_inputs_are_validation_errors(
    seeded: Runner, extra: tuple[str, ...], error: str, expected_status: int
) -> None:
    status, payload, _ = seeded("fault", "aging", *extra)
    assert status == expected_status
    assert payload["error"] == error  # type: ignore[index]


def test_missing_as_of_is_an_argparse_error(seeded: Runner) -> None:
    with pytest.raises(SystemExit):
        seeded("fault", "aging")


def test_report_is_read_only_and_repeatable(seeded: Runner, db_path: Path) -> None:
    fault(seeded, "F-OPEN", detected="2026-03-01T00:00:00Z", severity="major")
    fault(
        seeded,
        "F-DONE",
        asset="BAT-01",
        detected="2026-03-01T00:00:00Z",
        severity="minor",
        status="resolved",
        db_path=db_path,
        resolved_at="2026-03-04T00:00:00Z",
    )
    first_status, first, _ = aging(seeded)
    second_status, second, _ = aging(seeded)
    assert first_status == second_status == 0
    assert first == second
    status, payload, _ = seeded("fault", "list")
    assert status == 0
    assert payload["count"] == 2  # type: ignore[index]
    assert {row["status"] for row in payload["faults"]} == {"open", "resolved"}  # type: ignore[index]
    assert "fault aging" not in MUTATING


def test_text_rendering_names_the_chase_lists(seeded: Runner, db_path: Path) -> None:
    fault(seeded, "F-CRIT-OLD", detected="2026-01-01T00:00:00Z", severity="critical")
    fault(seeded, "F-REP", detected="2026-03-10T00:00:00Z", severity="minor")
    fault(
        seeded,
        "F-DONE",
        asset="BAT-01",
        detected="2026-03-01T00:00:00Z",
        severity="major",
        status="resolved",
        db_path=db_path,
        resolved_at="2026-03-06T00:00:00Z",
    )
    status, _, text = seeded("fault", "aging", "--as-of", AS_OF, as_json=False)
    assert status == 1
    assert "fleet fault aging as of 2026-03-28: 2 open" in text
    assert "(open 2, acknowledged 0, resolved 1)" in text
    assert "1 critical beyond 30d" in text
    assert "closed in 90d window 1 mean close 5.0d" in text
    assert "1 repeat assets" in text
    assert "SITE-01" in text
    assert "critical old F-CRIT-OLD on PV-01 at SITE-01: 87d (open)" in text
    assert "repeat PV-01 at SITE-01: 2 faults in 90d (2 open, 1 critical)" in text
    assert "F-CRIT-OLD, F-REP" in text
    assert "oldest F-CRIT-OLD on PV-01 at SITE-01: 87d (61_90, critical, open)" in text


def test_text_rendering_empty_fleet(seeded: Runner) -> None:
    status, _, text = seeded("fault", "aging", "--as-of", AS_OF, as_json=False)
    assert status == 0
    assert "fleet fault aging as of 2026-03-28: 0 open" in text
    assert "mean age n/a" in text
    assert "mean close n/a" in text
    assert "critical old" not in text


def test_text_rendering_site_scope(seeded: Runner) -> None:
    fault(seeded, "F-OPEN", detected="2026-03-20T00:00:00Z", severity="minor")
    status, _, text = seeded("fault", "aging", "--as-of", AS_OF, "--site", "SITE-01", as_json=False)
    assert status == 0
    assert "SITE-01 fault aging as of 2026-03-28: 1 open" in text


def test_as_of_calendar_edges_do_not_crash(seeded: Runner) -> None:
    fault(seeded, "F-OPEN", detected="2026-03-01T00:00:00Z", severity="minor")
    status, report, _ = aging(seeded, "9999-12-31")
    assert status == 0
    assert item(report, "F-OPEN")["age_days"] > 2_900_000
    assert item(report, "F-OPEN")["band"] == "over_90"
    status, report, _ = aging(seeded, "0001-01-01")
    assert status == 0
    assert item(report, "F-OPEN")["flags"] == ["future_dated"]
    assert item(report, "F-OPEN")["age_days"] == 0


def test_leap_day_ages_exactly(seeded: Runner) -> None:
    fault(seeded, "F-LEAP", detected="2024-02-28T00:00:00Z", severity="minor")
    status, report, _ = aging(seeded, "2024-03-01")
    assert status == 0
    # End of 2024-03-01 is three midnights after 2024-02-28T00:00 (leap year).
    assert item(report, "F-LEAP")["age_days"] == 3
    assert item(report, "F-LEAP")["age_hours"] == 72.0


@pytest.mark.parametrize(
    ("severity", "expected_status"),
    [("minor", 0), ("major", 0), ("critical", 1)],
)
def test_only_critical_severity_fails(seeded: Runner, severity: str, expected_status: int) -> None:
    fault(seeded, "F-OLD", detected="2025-12-01T00:00:00Z", severity=severity)
    status, report, _ = aging(seeded)
    assert status == expected_status
    assert report["rollup"]["beyond_max_age"] == 1
    assert report["rollup"]["critical_old"] == (1 if severity == "critical" else 0)
    assert report["by_severity"][severity]["beyond_max_age"] == 1


@pytest.mark.parametrize("status_name", ["open", "acknowledged"])
def test_every_open_status_ages(seeded: Runner, status_name: str) -> None:
    fault(seeded, "F-ONE", detected="2026-03-01T00:00:00Z", severity="major", status=status_name)
    status, report, _ = aging(seeded)
    assert status == 0
    assert item(report, "F-ONE")["status"] == status_name
    assert report["by_status"][status_name]["count"] == 1
    assert report["rollup"]["open"] == 1


def test_asset_kind_and_status_are_reported(seeded: Runner) -> None:
    # PV-01 is operating in the seeded fleet; recording a fault faults it.
    fault(seeded, "F-ONE", detected="2026-03-01T00:00:00Z", severity="major")
    fault(seeded, "F-TWO", asset="BAT-01", detected="2026-03-02T00:00:00Z", severity="minor")
    _, report, _ = aging(seeded)
    assert item(report, "F-ONE")["asset_kind"] == "solar_array"
    assert item(report, "F-ONE")["asset_status"] == "faulted"
    assert item(report, "F-TWO")["asset_kind"] == "battery"
    assert item(report, "F-TWO")["asset_status"] == "faulted"


def test_close_mean_rounding_is_half_up_on_seconds(seeded: Runner, db_path: Path) -> None:
    # Durations of 1s and 2s: mean 1.5s rounds half-up to 2s, median too.
    fault(
        seeded,
        "F-S1",
        detected="2026-03-01T00:00:00Z",
        severity="minor",
        status="resolved",
        db_path=db_path,
        resolved_at="2026-03-01T00:00:01Z",
    )
    fault(
        seeded,
        "F-S2",
        asset="BAT-01",
        detected="2026-03-01T00:00:00Z",
        severity="minor",
        status="resolved",
        db_path=db_path,
        resolved_at="2026-03-01T00:00:02Z",
    )
    _, report, _ = aging(seeded)
    assert report["closed"]["mean_close_seconds"] == 2
    assert report["closed"]["median_close_seconds"] == 2
    assert report["closed"]["min_close_seconds"] == 1
    assert report["closed"]["max_close_seconds"] == 2


def test_repeat_uses_the_same_custom_window(seeded: Runner) -> None:
    fault(seeded, "F-R1", detected="2026-02-01T00:00:00Z", severity="minor")
    fault(seeded, "F-R2", detected="2026-03-20T00:00:00Z", severity="minor")
    _, wide, _ = aging(seeded)
    assert [entry["asset"] for entry in wide["repeat_assets"]] == ["PV-01"]
    _, narrow, _ = aging(seeded, AS_OF, "--window-days", "7")
    assert narrow["repeat_assets"] == []  # only F-R2 was detected in the last week
    assert narrow["rollup"]["repeat_assets"] == 0


def test_closed_means_split_by_site(seeded: Runner, db_path: Path) -> None:
    add_site(seeded, "SITE-02")
    add_asset(seeded, "PV-02", site="SITE-02")
    fault(
        seeded,
        "F-A1",
        detected="2026-03-01T00:00:00Z",
        severity="minor",
        status="resolved",
        db_path=db_path,
        resolved_at="2026-03-03T00:00:00Z",
    )  # 2d
    fault(
        seeded,
        "F-A2",
        asset="BAT-01",
        detected="2026-03-01T00:00:00Z",
        severity="minor",
        status="resolved",
        db_path=db_path,
        resolved_at="2026-03-05T00:00:00Z",
    )  # 4d
    fault(
        seeded,
        "F-B1",
        asset="PV-02",
        detected="2026-03-01T00:00:00Z",
        severity="critical",
        status="resolved",
        db_path=db_path,
        resolved_at="2026-03-10T00:00:00Z",
    )  # 9d
    _, report, _ = aging(seeded)
    sites = {row["site"]: row for row in report["sites"]}
    assert sites["SITE-01"]["mean_close_days"] == 3.0
    assert sites["SITE-02"]["mean_close_days"] == 9.0
    assert report["closed"]["mean_close_days"] == 5.0
    assert report["closed"]["by_severity"]["minor"]["mean_close_days"] == 3.0
    assert report["closed"]["by_severity"]["critical"]["mean_close_days"] == 9.0
    assert report["closed"]["by_severity"]["major"]["count"] == 0


def test_rollup_cross_foots_with_detail(seeded: Runner, db_path: Path) -> None:
    add_site(seeded, "SITE-02")
    add_asset(seeded, "WT-02", site="SITE-02", kind="wind_turbine")
    severities = ("minor", "major", "critical")
    detected_days = ("2026-03-25", "2026-03-10", "2026-02-15", "2026-01-20", "2025-12-01")
    assets = ("PV-01", "BAT-01", "WT-02")
    for index in range(15):
        status_name = ("open", "acknowledged", "resolved")[index % 3]
        fault(
            seeded,
            f"F-X{index:02d}",
            asset=assets[index % 3],
            detected=f"{detected_days[index % 5]}T00:00:00Z",
            severity=severities[index % 3],
            status=status_name,
            db_path=db_path,
            resolved_at="2026-03-27T00:00:00Z" if status_name == "resolved" else None,
        )
    _, report, _ = aging(seeded)
    rollup = report["rollup"]
    assert rollup["total"] == 15
    assert rollup["open"] == len(report["faults"]) == 10
    assert rollup["resolved"] == 5
    assert sum(rollup["by_status"].values()) == 15
    assert sum(rollup["open_by_severity"].values()) == 10
    assert sum(rollup["buckets"].values()) == 10
    assert sum(band["count"] for band in report["bands"]) == 10
    assert sum(report["by_severity"][sev]["count"] for sev in severities) == 10
    assert sum(row["total"] for row in report["sites"]) == 15
    assert sum(row["open"] for row in report["sites"]) == 10
    assert sum(row["closed_in_window"] for row in report["sites"]) == (report["closed"]["count"])
    assert rollup["critical_old"] == len(report["critical_old"])
    assert rollup["beyond_max_age"] == len(report["beyond_max_age"])
    for band in report["bands"]:
        assert sum(band["by_severity"].values()) == band["count"]
        assert sum(band["by_status"].values()) == band["count"]
    for entry in report["faults"]:
        assert entry["age_days"] >= 0
        assert entry["band"] in report["rules"]["age_bands"]


def test_by_severity_age_statistics(seeded: Runner) -> None:
    for index, detected in enumerate(
        ("2026-03-26T00:00:00Z", "2026-03-19T00:00:00Z", "2026-03-05T00:00:00Z")
    ):  # ages 3, 10, 24
        fault(seeded, f"F-M{index}", detected=detected, severity="major")
    fault(seeded, "F-N1", asset="BAT-01", detected="2026-03-24T00:00:00Z", severity="minor")  # 5d
    fault(seeded, "F-N2", asset="BAT-01", detected="2026-03-16T00:00:00Z", severity="minor")  # 13d
    _, report, _ = aging(seeded)
    major = report["by_severity"]["major"]
    assert major["mean_age_days"] == 12.33
    assert major["median_age_days"] == 10
    assert major["max_age_days"] == 24
    assert major["oldest"] == {"code": "F-M2", "age_days": 24}
    minor = report["by_severity"]["minor"]
    assert minor["mean_age_days"] == 9.0
    assert minor["median_age_days"] == 9  # half-up midpoint of 5 and 13
    assert report["rollup"]["median_age_days"] == 10


def test_help_lists_the_new_leaf(seeded: Runner) -> None:
    with pytest.raises(SystemExit):
        seeded("fault", "--help", as_json=False)


def test_one_day_window(seeded: Runner, db_path: Path) -> None:
    fault(
        seeded,
        "F-IN",
        detected="2026-03-27T00:00:00Z",
        severity="minor",
        status="resolved",
        db_path=db_path,
        resolved_at="2026-03-28T12:00:00Z",
    )
    fault(
        seeded,
        "F-OUT",
        asset="BAT-01",
        detected="2026-03-20T00:00:00Z",
        severity="minor",
        status="resolved",
        db_path=db_path,
        resolved_at="2026-03-27T23:59:59Z",
    )
    _, report, _ = aging(seeded, AS_OF, "--window-days", "1")
    assert report["window_start"] == "2026-03-28T00:00:00Z"
    assert [entry["code"] for entry in report["closed"]["faults"]] == ["F-IN"]
    assert report["closed"]["mean_close_days"] == 1.5


def test_repeat_span_same_day_is_zero(seeded: Runner) -> None:
    fault(seeded, "F-D1", detected="2026-03-10T01:00:00Z", severity="minor")
    fault(seeded, "F-D2", detected="2026-03-10T23:00:00Z", severity="major")
    _, report, _ = aging(seeded)
    row = report["repeat_assets"][0]
    assert row["span_days"] == 0
    assert row["first_detected_at"] == "2026-03-10T01:00:00Z"
    assert row["last_detected_at"] == "2026-03-10T23:00:00Z"
    assert row["codes"] == ["F-D1", "F-D2"]


def test_closed_sorting_ties_break_by_code(seeded: Runner, db_path: Path) -> None:
    fault(
        seeded,
        "F-ZED",
        detected="2026-03-01T00:00:00Z",
        severity="minor",
        status="resolved",
        db_path=db_path,
        resolved_at="2026-03-04T00:00:00Z",
    )
    fault(
        seeded,
        "F-ALPHA",
        asset="BAT-01",
        detected="2026-03-02T00:00:00Z",
        severity="minor",
        status="resolved",
        db_path=db_path,
        resolved_at="2026-03-05T00:00:00Z",
    )
    _, report, _ = aging(seeded)
    assert [entry["code"] for entry in report["closed"]["faults"]] == [
        "F-ALPHA",
        "F-ZED",
    ]


def test_inconsistent_rows_respect_site_scope(seeded: Runner, db_path: Path) -> None:
    add_site(seeded, "SITE-02")
    add_asset(seeded, "PV-02", site="SITE-02")
    fault(
        seeded,
        "F-BAD",
        asset="PV-02",
        detected="2026-03-01T00:00:00Z",
        severity="major",
        status="resolved",
        db_path=db_path,
        clear_resolved=True,
    )
    _, scoped, _ = aging(seeded, AS_OF, "--site", "SITE-01")
    assert scoped["inconsistent_resolved"] == []
    assert scoped["rollup"]["inconsistent_resolved"] == 0
    _, scoped, _ = aging(seeded, AS_OF, "--site", "SITE-02")
    assert [entry["code"] for entry in scoped["inconsistent_resolved"]] == ["F-BAD"]


def test_acknowledged_then_resolved_counts_once_closed(seeded: Runner, db_path: Path) -> None:
    fault(seeded, "F-LIFE", detected="2026-03-01T00:00:00Z", severity="critical")
    assert seeded("fault", "status", "F-LIFE", "acknowledged")[0] == 0
    _, report, _ = aging(seeded)
    assert report["by_status"]["acknowledged"]["count"] == 1
    assert seeded("fault", "status", "F-LIFE", "resolved", "--resolution", "replaced")[0] == 0
    set_resolved_at(db_path, "F-LIFE", "2026-03-11T00:00:00Z")
    status, report, _ = aging(seeded)
    assert status == 0
    assert report["faults"] == []
    assert report["closed"]["count"] == 1
    assert report["closed"]["mean_close_days"] == 10.0
    assert report["closed"]["by_severity"]["critical"]["count"] == 1
