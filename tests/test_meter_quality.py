"""Meter data-quality report: cadence, gaps, resets, rollbacks, stale.

Everything goes through the CLI entry point. The exceptions are
seeding rollbacks (``reading add`` refuses a counter going backwards
without the reset flag, so a rollback row is moved into place with a
direct database update -- the import/restore/direct-edit route the
report exists to catch) and one bulk history-cap seed.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from solvara.cli_mutating import MUTATING
from tests.conftest import Runner

FROM, TO = "2026-01-01", "2026-01-08"  # seven whole days, half-open


def quality(run: Runner, *extra: str, start: str = FROM, end: str = TO) -> tuple[int, dict, str]:  # type: ignore[type-arg]
    status, payload, text = run("meter", "quality", "--from", start, "--to", end, *extra)
    report = payload["quality"] if isinstance(payload, dict) and "quality" in payload else {}
    return status, report, text


def entry(report: dict, code: str = "M-GEN-01") -> dict:  # type: ignore[type-arg]
    return next(item for item in report["meters"] if item["meter"] == code)


def meter(run: Runner, code: str = "M-GEN-01", kind: str = "generation", *extra: str) -> None:
    argv = ["meter", "add", code, "--site", "SITE-01", "--kind", kind]
    if kind == "generation":
        argv += ["--asset", "PV-01"]
    status, payload, _ = run(*argv, *extra)
    assert status == 0, payload


def reading(run: Runner, at: str, kwh: str, code: str = "M-GEN-01", *extra: str) -> None:
    status, payload, _ = run("reading", "add", code, "--at", at, "--cumulative-kwh", kwh, *extra)
    assert status == 0, payload


def daily(run: Runner, days: list[str], start_kwh: int = 100, code: str = "M-GEN-01") -> None:
    for index, day in enumerate(days):
        reading(run, f"{day}T00:00:00Z", str(start_kwh + 100 * index), code)


def history(run: Runner, code: str = "M-GEN-01") -> None:
    """Four daily pre-window readings: cadence inference sees 24h."""
    daily(run, ["2025-12-28", "2025-12-29", "2025-12-30", "2025-12-31"], code=code)


def move_counter(db_path: Path, code: str, at: str, cumulative_wh: int) -> None:
    """Place a counter where ``reading add`` would refuse to put it."""
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE readings SET cumulative_wh = ? WHERE at = ? AND meter_id ="
            " (SELECT id FROM meters WHERE code = ?)",
            (cumulative_wh, at, code),
        )


def test_empty_fleet_is_healthy(run: Runner) -> None:
    status, report, _ = quality(run)
    assert status == 0
    assert report["meters"] == []
    assert report["by_site"] == []
    assert report["healthy"] is True
    assert report["from"] == "2026-01-01T00:00:00Z"
    assert report["to"] == "2026-01-08T00:00:00Z"
    assert report["window_seconds"] == 7 * 86_400
    assert report["window_hours"] == 168.0
    assert report["site_filter"] is None
    assert report["include_retired"] is False
    assert report["expected_interval_hours"] is None
    rollup = report["rollup"]
    assert rollup["meter_count"] == 0
    assert rollup["active_count"] == 0
    assert rollup["retired_count"] == 0
    assert rollup["excluded_not_yet_installed"] == 0
    assert rollup["site_count"] == 0
    assert rollup["reading_count"] == 0
    assert rollup["stale_count"] == 0
    assert rollup["stale_meters"] == []
    assert rollup["rollback_count"] == 0
    assert rollup["reset_count"] == 0
    assert rollup["expected_readings"] is None
    assert rollup["completeness_bp"] is None
    assert rollup["longest_gap"] is None
    assert rollup["healthy"] is True


def test_payload_shape_top_level(seeded: Runner) -> None:
    meter(seeded)
    status, payload, _ = seeded("meter", "quality", "--from", FROM, "--to", TO)
    assert status == 1  # the one meter is stale
    assert list(payload) == ["quality"]  # type: ignore[arg-type]
    report = payload["quality"]  # type: ignore[index]
    assert set(report) == {
        "from",
        "to",
        "window_seconds",
        "window_hours",
        "site_filter",
        "include_retired",
        "expected_interval_hours",
        "meters",
        "by_site",
        "rollup",
        "healthy",
    }
    assert set(entry(report)) == {
        "meter",
        "site",
        "asset",
        "kind",
        "status",
        "multiplier",
        "installed_on",
        "effective_from",
        "reading_count",
        "actual_count",
        "estimated_count",
        "estimated_bp",
        "first_reading_at",
        "last_reading_at",
        "predecessor_at",
        "successor_at",
        "hours_since_last_reading",
        "stale",
        "cadence_source",
        "expected_interval_seconds",
        "expected_interval_hours",
        "expected_readings",
        "missing_readings",
        "completeness_bp",
        "actual_median_interval_seconds",
        "actual_median_interval_hours",
        "longest_gap",
        "overdue_intervals",
        "reset_count",
        "rollback_count",
        "events",
        "flags",
    }


def test_daily_meter_complete_and_healthy(seeded: Runner) -> None:
    meter(seeded)
    history(seeded)
    daily(seeded, [f"2026-01-0{day}" for day in range(1, 8)], start_kwh=500)
    status, report, _ = quality(seeded)
    assert status == 0
    assert report["healthy"] is True
    found = entry(report)
    assert found["site"] == "SITE-01"
    assert found["asset"] == "PV-01"
    assert found["kind"] == "generation"
    assert found["status"] == "active"
    assert found["reading_count"] == 7
    assert found["actual_count"] == 7
    assert found["estimated_count"] == 0
    assert found["estimated_bp"] == 0
    assert found["first_reading_at"] == "2026-01-01T00:00:00Z"
    assert found["last_reading_at"] == "2026-01-07T00:00:00Z"
    assert found["predecessor_at"] == "2025-12-31T00:00:00Z"
    assert found["successor_at"] is None
    assert found["hours_since_last_reading"] == 24.0
    assert found["stale"] is False
    assert found["cadence_source"] == "inferred"
    assert found["expected_interval_seconds"] == 86_400
    assert found["expected_interval_hours"] == 24.0
    assert found["expected_readings"] == 7
    assert found["missing_readings"] == 0
    assert found["completeness_bp"] == 10_000
    assert found["actual_median_interval_hours"] == 24.0
    # Every span is one interval; ties go to the earliest, and a span
    # of exactly one interval is not overdue.
    assert found["longest_gap"] == {
        "kind": "internal",
        "starts_at": "2026-01-01T00:00:00Z",
        "ends_at": "2026-01-02T00:00:00Z",
        "seconds": 86_400,
        "hours": 24.0,
    }
    assert found["overdue_intervals"] == 0
    assert found["events"] == []
    assert found["flags"] == []
    rollup = report["rollup"]
    assert rollup["reading_count"] == 7
    assert rollup["expected_readings"] == 7
    assert rollup["completeness_bp"] == 10_000
    assert rollup["meters_with_expected_cadence"] == 1
    assert rollup["longest_gap"]["meter"] == "M-GEN-01"
    assert rollup["longest_gap"]["hours"] == 24.0


def test_gaps_and_incompleteness_reported_not_failed(seeded: Runner) -> None:
    meter(seeded)
    history(seeded)
    daily(seeded, ["2026-01-01", "2026-01-02", "2026-01-05"], start_kwh=500)
    status, report, _ = quality(seeded)
    assert status == 0  # gaps alone do not fail the report
    found = entry(report)
    assert found["reading_count"] == 3
    assert found["expected_readings"] == 7
    assert found["missing_readings"] == 4
    assert found["completeness_bp"] == 4286  # 3/7, half-up
    assert found["actual_median_interval_hours"] == 48.0  # gaps 24h, 72h
    assert found["longest_gap"]["kind"] == "internal"
    assert found["longest_gap"]["starts_at"] == "2026-01-02T00:00:00Z"
    assert found["longest_gap"]["ends_at"] == "2026-01-05T00:00:00Z"
    assert found["longest_gap"]["hours"] == 72.0
    # Internal 72h and trailing 72h both exceed the 24h cadence.
    assert found["overdue_intervals"] == 2
    assert found["flags"] == ["incomplete", "overdue_gap"]
    assert report["healthy"] is True


def test_stale_meter_never_read_fails(seeded: Runner) -> None:
    meter(seeded, "M-EXP-01", "export")
    status, report, _ = quality(seeded)
    assert status == 1
    assert report["healthy"] is False
    found = entry(report, "M-EXP-01")
    assert found["asset"] is None
    assert found["stale"] is True
    assert found["reading_count"] == 0
    assert found["estimated_bp"] is None
    assert found["first_reading_at"] is None
    assert found["last_reading_at"] is None
    assert found["predecessor_at"] is None
    assert found["successor_at"] is None
    assert found["hours_since_last_reading"] is None
    assert found["cadence_source"] == "none"
    assert found["expected_readings"] is None
    assert found["completeness_bp"] is None
    assert found["actual_median_interval_seconds"] is None
    assert found["overdue_intervals"] is None
    assert found["longest_gap"] == {
        "kind": "full_window",
        "starts_at": "2026-01-01T00:00:00Z",
        "ends_at": "2026-01-08T00:00:00Z",
        "seconds": 604_800,
        "hours": 168.0,
    }
    assert found["flags"] == ["stale"]
    assert report["rollup"]["stale_meters"] == ["M-EXP-01"]
    assert report["rollup"]["stale_count"] == 1


def test_stale_with_predecessor_and_successor(seeded: Runner) -> None:
    meter(seeded)
    reading(seeded, "2025-12-20T12:00:00Z", "100")
    reading(seeded, "2026-01-20T00:00:00Z", "200")
    status, report, _ = quality(seeded)
    assert status == 1  # readings outside the window do not rescue it
    found = entry(report)
    assert found["stale"] is True
    assert found["predecessor_at"] == "2025-12-20T12:00:00Z"
    assert found["successor_at"] == "2026-01-20T00:00:00Z"
    # Dec 20 12:00 to Jan 8 00:00 is 18.5 days.
    assert found["hours_since_last_reading"] == 444.0


def test_window_boundaries_half_open(seeded: Runner) -> None:
    meter(seeded)
    reading(seeded, "2025-12-31T23:59:59Z", "100")  # predecessor
    reading(seeded, "2026-01-01T00:00:00Z", "200")  # at --from: in
    reading(seeded, "2026-01-07T23:59:59Z", "300")  # last second: in
    reading(seeded, "2026-01-08T00:00:00Z", "400")  # at --to: successor
    status, report, _ = quality(seeded)
    assert status == 0
    found = entry(report)
    assert found["reading_count"] == 2
    assert found["first_reading_at"] == "2026-01-01T00:00:00Z"
    assert found["last_reading_at"] == "2026-01-07T23:59:59Z"
    assert found["predecessor_at"] == "2025-12-31T23:59:59Z"
    assert found["successor_at"] == "2026-01-08T00:00:00Z"
    assert found["hours_since_last_reading"] == 0.0


def test_flagged_reset_reported_not_failed(seeded: Runner) -> None:
    meter(seeded)
    history(seeded)
    reading(seeded, "2026-01-02T00:00:00Z", "500")
    reading(
        seeded,
        "2026-01-03T00:00:00Z",
        "10",
        "M-GEN-01",
        "--reset",
        "--note",
        "meter replaced",
    )
    reading(seeded, "2026-01-04T00:00:00Z", "110")
    status, report, _ = quality(seeded)
    assert status == 0  # a documented reset is legitimate
    found = entry(report)
    assert found["reset_count"] == 1
    assert found["rollback_count"] == 0
    assert found["events"] == [
        {
            "kind": "reset",
            "at": "2026-01-03T00:00:00Z",
            "previous_at": "2026-01-02T00:00:00Z",
            "previous_cumulative_wh": 500_000,
            "cumulative_wh": 10_000,
            "drop_wh": 490_000,
            "note": "meter replaced",
        }
    ]
    assert "reset" in found["flags"]
    assert "rollback" not in found["flags"]
    assert report["rollup"]["reset_count"] == 1
    assert report["rollup"]["meters_with_resets"] == 1
    assert report["healthy"] is True


def test_reset_to_higher_counter_has_no_drop(seeded: Runner) -> None:
    meter(seeded)
    reading(seeded, "2026-01-02T00:00:00Z", "100")
    reading(
        seeded,
        "2026-01-03T00:00:00Z",
        "900",
        "M-GEN-01",
        "--reset",
        "--note",
        "rollover past dial",
    )
    status, report, _ = quality(seeded)
    assert status == 0
    event = entry(report)["events"][0]
    assert event["kind"] == "reset"
    assert event["drop_wh"] == 0


def test_reset_as_first_ever_reading(seeded: Runner) -> None:
    meter(seeded)
    reading(
        seeded,
        "2026-01-02T00:00:00Z",
        "10",
        "M-GEN-01",
        "--reset",
        "--note",
        "commissioned counter",
    )
    status, report, _ = quality(seeded)
    assert status == 0
    event = entry(report)["events"][0]
    assert event["previous_at"] is None
    assert event["previous_cumulative_wh"] is None
    assert event["drop_wh"] is None


def test_rollback_detected_and_fails(seeded: Runner, db_path: Path) -> None:
    meter(seeded)
    daily(seeded, ["2026-01-01", "2026-01-02", "2026-01-03"], start_kwh=500)
    move_counter(db_path, "M-GEN-01", "2026-01-03T00:00:00Z", 550_000)
    status, report, _ = quality(seeded)
    assert status == 1
    assert report["healthy"] is False
    found = entry(report)
    assert found["rollback_count"] == 1
    assert found["reset_count"] == 0
    assert found["events"] == [
        {
            "kind": "rollback",
            "at": "2026-01-03T00:00:00Z",
            "previous_at": "2026-01-02T00:00:00Z",
            "previous_cumulative_wh": 600_000,
            "cumulative_wh": 550_000,
            "drop_wh": 50_000,
            "note": "",
        }
    ]
    assert found["flags"][0] == "rollback"
    assert report["rollup"]["rollback_count"] == 1
    assert report["rollup"]["meters_with_rollbacks"] == 1


def test_rollback_against_pre_window_predecessor(seeded: Runner, db_path: Path) -> None:
    meter(seeded)
    reading(seeded, "2025-12-31T00:00:00Z", "500")
    reading(seeded, "2026-01-02T00:00:00Z", "600")
    move_counter(db_path, "M-GEN-01", "2026-01-02T00:00:00Z", 400_000)
    status, report, _ = quality(seeded)
    assert status == 1
    event = entry(report)["events"][0]
    assert event["kind"] == "rollback"
    assert event["previous_at"] == "2025-12-31T00:00:00Z"
    assert event["drop_wh"] == 100_000


def test_equal_counter_is_not_a_rollback(seeded: Runner) -> None:
    meter(seeded)
    daily(seeded, ["2026-01-01", "2026-01-02"], start_kwh=500)
    # Flat counter (no generation) is a zero delta, not a rollback.
    reading(seeded, "2026-01-03T00:00:00Z", "600")
    status, report, _ = quality(seeded)
    assert status == 0
    assert entry(report)["events"] == []


def test_rollback_before_window_not_reported(seeded: Runner, db_path: Path) -> None:
    meter(seeded)
    daily(seeded, ["2025-12-29", "2025-12-30", "2025-12-31"], start_kwh=500)
    move_counter(db_path, "M-GEN-01", "2025-12-31T00:00:00Z", 550_000)
    reading(seeded, "2026-01-02T00:00:00Z", "800")
    status, report, _ = quality(seeded)
    assert status == 0  # the rollback fell before the window
    assert entry(report)["rollback_count"] == 0
    assert entry(report)["events"] == []


def test_multiple_events_all_reported(seeded: Runner, db_path: Path) -> None:
    meter(seeded)
    daily(seeded, [f"2026-01-0{day}" for day in range(1, 7)], start_kwh=500)
    move_counter(db_path, "M-GEN-01", "2026-01-03T00:00:00Z", 550_000)
    move_counter(db_path, "M-GEN-01", "2026-01-05T00:00:00Z", 700_000)
    status, report, _ = quality(seeded)
    assert status == 1
    found = entry(report)
    # Jan 3 drops below Jan 2; Jan 5 (700) drops below Jan 4 (800).
    assert [event["at"] for event in found["events"]] == [
        "2026-01-03T00:00:00Z",
        "2026-01-05T00:00:00Z",
    ]
    assert found["rollback_count"] == 2
    assert report["rollup"]["meters_with_rollbacks"] == 1


def test_estimated_readings_counted_not_failed(seeded: Runner) -> None:
    meter(seeded)
    history(seeded)
    daily(seeded, ["2026-01-01", "2026-01-02"], start_kwh=500)
    reading(seeded, "2026-01-03T00:00:00Z", "700", "M-GEN-01", "--quality", "estimated")
    reading(seeded, "2026-01-04T00:00:00Z", "800", "M-GEN-01", "--quality", "estimated")
    status, report, _ = quality(seeded)
    assert status == 0
    found = entry(report)
    assert found["reading_count"] == 4
    assert found["actual_count"] == 2
    assert found["estimated_count"] == 2
    assert found["estimated_bp"] == 5000
    assert "estimated" in found["flags"]
    assert report["rollup"]["estimated_count"] == 2
    assert report["rollup"]["actual_count"] == 2


def test_declared_cadence_overrides_inference(seeded: Runner) -> None:
    meter(seeded)
    history(seeded)  # would infer 24h
    daily(seeded, ["2026-01-01", "2026-01-03", "2026-01-05", "2026-01-07"], start_kwh=500)
    status, report, _ = quality(seeded, "--expected-interval-hours", "48")
    assert status == 0
    assert report["expected_interval_hours"] == 48
    found = entry(report)
    assert found["cadence_source"] == "declared"
    assert found["expected_interval_seconds"] == 48 * 3600
    assert found["expected_interval_hours"] == 48.0
    assert found["expected_readings"] == 3  # floor(168h / 48h)
    assert found["missing_readings"] == 0
    assert found["completeness_bp"] == 10_000  # capped, 4 actual over 3 expected
    assert found["overdue_intervals"] == 0


def test_declared_cadence_without_history(seeded: Runner) -> None:
    meter(seeded)
    daily(seeded, ["2026-01-01", "2026-01-02"], start_kwh=500)
    status, report, _ = quality(seeded, "--expected-interval-hours", "24")
    assert status == 0
    found = entry(report)
    assert found["cadence_source"] == "declared"
    assert found["expected_readings"] == 7
    assert found["completeness_bp"] == 2857  # 2/7
    assert found["missing_readings"] == 5


def test_declared_cadence_applies_to_stale_meter(seeded: Runner) -> None:
    meter(seeded, "M-EXP-01", "export")
    status, report, _ = quality(seeded, "--expected-interval-hours", "24")
    assert status == 1
    found = entry(report, "M-EXP-01")
    assert found["expected_readings"] == 7
    assert found["missing_readings"] == 7
    assert found["completeness_bp"] == 0
    assert found["overdue_intervals"] == 1  # the full-window span
    assert found["flags"] == ["stale", "incomplete", "overdue_gap"]


@pytest.mark.parametrize("history_days", [[], ["2025-12-31"], ["2025-12-30", "2025-12-31"]])
def test_insufficient_history_cadence_unknown(seeded: Runner, history_days: list[str]) -> None:
    meter(seeded)
    daily(seeded, history_days, start_kwh=100)
    reading(seeded, "2026-01-03T00:00:00Z", "500")
    status, report, _ = quality(seeded)
    assert status == 0
    found = entry(report)
    assert found["cadence_source"] == "none"
    assert found["expected_interval_seconds"] is None
    assert found["expected_readings"] is None
    assert found["missing_readings"] is None
    assert found["completeness_bp"] is None
    assert found["overdue_intervals"] is None
    assert "incomplete" not in found["flags"]


def test_two_history_gaps_are_enough_to_infer(seeded: Runner) -> None:
    meter(seeded)
    daily(seeded, ["2025-12-29", "2025-12-30", "2025-12-31"], start_kwh=100)
    reading(seeded, "2026-01-03T00:00:00Z", "500")
    status, report, _ = quality(seeded)
    assert status == 0
    found = entry(report)
    assert found["cadence_source"] == "inferred"
    assert found["expected_interval_hours"] == 24.0


def test_inferred_median_even_gaps_half_up(seeded: Runner) -> None:
    meter(seeded)
    # History gaps of 10h and 15h: median is their mean, 12.5h.
    reading(seeded, "2025-12-30T00:00:00Z", "100")
    reading(seeded, "2025-12-30T10:00:00Z", "200")
    reading(seeded, "2025-12-31T01:00:00Z", "300")
    reading(seeded, "2026-01-03T00:00:00Z", "500")
    status, report, _ = quality(seeded)
    assert status == 0
    found = entry(report)
    assert found["expected_interval_seconds"] == 45_000
    assert found["expected_interval_hours"] == 12.5
    assert found["expected_readings"] == 13  # floor(604800 / 45000)


def test_inferred_median_ignores_outlier_gap(seeded: Runner) -> None:
    meter(seeded)
    # Daily history with one ten-day outage: median stays daily.
    daily(seeded, ["2025-12-01", "2025-12-02", "2025-12-12", "2025-12-13", "2025-12-14"])
    reading(seeded, "2026-01-03T00:00:00Z", "900")
    status, report, _ = quality(seeded)
    assert status == 0
    assert entry(report)["expected_interval_hours"] == 24.0


def test_history_capped_at_most_recent_readings(seeded: Runner, db_path: Path) -> None:
    meter(seeded)
    # Bulk seed: 100 hourly readings in November, then 32 daily ones
    # ending Dec 31. Inference must use only the recent daily history.
    rows = []
    cumulative = 0
    for hour in range(100):
        day, hour_of_day = 1 + hour // 24, hour % 24
        cumulative += 1000
        rows.append((f"2025-11-{day:02d}T{hour_of_day:02d}:00:00Z", cumulative))
    for offset in range(32):
        month, day = (11, 30) if offset == 0 else (12, offset)
        cumulative += 100_000
        rows.append((f"2025-{month:02d}-{day:02d}T00:00:00Z", cumulative))
    with sqlite3.connect(db_path) as conn:
        meter_id = conn.execute("SELECT id FROM meters WHERE code = 'M-GEN-01'").fetchone()[0]
        conn.executemany(
            "INSERT INTO readings(meter_id, at, cumulative_wh, quality, is_reset, note,"
            " created_at) VALUES (?, ?, ?, 'actual', 0, '', '2026-01-01T00:00:00Z')",
            [(meter_id, at, wh) for at, wh in rows],
        )
    reading(seeded, "2026-01-03T00:00:00Z", str(cumulative // 1000 + 100))
    status, report, _ = quality(seeded)
    assert status == 0
    found = entry(report)
    assert found["cadence_source"] == "inferred"
    assert found["expected_interval_hours"] == 24.0
    assert found["predecessor_at"] == "2025-12-31T00:00:00Z"


def test_site_filter_scopes_report(seeded: Runner) -> None:
    meter(seeded)
    daily(seeded, ["2026-01-02"], start_kwh=500)
    assert (
        seeded(
            "site",
            "add",
            "SITE-02",
            "--name",
            "South",
            "--kind",
            "solar",
            "--grid-limit-kw",
            "500",
        )[0]
        == 0
    )
    assert seeded("meter", "add", "M-EXP-02", "--site", "SITE-02", "--kind", "export")[0] == 0

    status, report, _ = quality(seeded)
    assert status == 1  # SITE-02's meter is stale fleet-wide
    assert report["rollup"]["meter_count"] == 2
    assert report["rollup"]["site_count"] == 2
    assert [group["site"] for group in report["by_site"]] == ["SITE-01", "SITE-02"]

    status, report, _ = quality(seeded, "--site", "SITE-01")
    assert status == 0
    assert report["site_filter"] == "SITE-01"
    assert [item["meter"] for item in report["meters"]] == ["M-GEN-01"]
    assert report["rollup"]["site_count"] == 1

    status, report, _ = quality(seeded, "--site", "SITE-02")
    assert status == 1
    assert report["rollup"]["stale_meters"] == ["M-EXP-02"]


def test_unknown_site_filter_is_not_found(seeded: Runner) -> None:
    status, payload, _ = seeded("meter", "quality", "--from", FROM, "--to", TO, "--site", "SITE-99")
    assert status == 1
    assert payload["error"] == "site_not_found"  # type: ignore[index]


def test_retired_meter_excluded_unless_asked(seeded: Runner) -> None:
    meter(seeded)
    daily(seeded, ["2026-01-02"], start_kwh=500)
    meter(seeded, "M-EXP-01", "export")
    assert seeded("meter", "retire", "M-EXP-01")[0] == 0

    status, report, _ = quality(seeded)
    assert status == 0  # the retired meter's silence is out of scope
    assert [item["meter"] for item in report["meters"]] == ["M-GEN-01"]
    assert report["rollup"]["retired_count"] == 0

    status, report, _ = quality(seeded, "--include-retired")
    assert status == 1
    assert report["include_retired"] is True
    assert report["rollup"]["retired_count"] == 1
    assert entry(report, "M-EXP-01")["status"] == "retired"
    assert entry(report, "M-EXP-01")["stale"] is True


def test_retired_meter_with_readings_can_be_healthy(seeded: Runner) -> None:
    meter(seeded, "M-EXP-01", "export")
    reading(seeded, "2026-01-02T00:00:00Z", "100", "M-EXP-01")
    assert seeded("meter", "retire", "M-EXP-01")[0] == 0
    status, report, _ = quality(seeded, "--include-retired")
    assert status == 0
    assert entry(report, "M-EXP-01")["reading_count"] == 1
    assert report["healthy"] is True


def test_installed_mid_window_clips_expectation(seeded: Runner) -> None:
    meter(seeded, "M-EXP-01", "export", "--installed-on", "2026-01-05")
    daily(seeded, ["2026-01-05", "2026-01-06", "2026-01-07"], code="M-EXP-01")
    status, report, _ = quality(seeded, "--expected-interval-hours", "24")
    assert status == 0
    found = entry(report, "M-EXP-01")
    assert found["installed_on"] == "2026-01-05"
    assert found["effective_from"] == "2026-01-05T00:00:00Z"
    assert found["expected_readings"] == 3  # Jan 5..8, not the full week
    assert found["completeness_bp"] == 10_000
    assert found["longest_gap"]["hours"] == 24.0


def test_installed_after_window_excluded_not_stale(seeded: Runner) -> None:
    meter(seeded)
    daily(seeded, ["2026-01-02"], start_kwh=500)
    meter(seeded, "M-EXP-01", "export", "--installed-on", "2026-02-01")
    status, report, _ = quality(seeded)
    assert status == 0
    assert [item["meter"] for item in report["meters"]] == ["M-GEN-01"]
    assert report["rollup"]["excluded_not_yet_installed"] == 1
    assert report["rollup"]["meter_count"] == 1


def test_installed_on_last_window_day_included(seeded: Runner) -> None:
    meter(seeded, "M-EXP-01", "export", "--installed-on", "2026-01-07")
    status, report, _ = quality(seeded, "--expected-interval-hours", "24")
    assert status == 1  # installed during the window, never read: stale
    found = entry(report, "M-EXP-01")
    assert found["effective_from"] == "2026-01-07T00:00:00Z"
    assert found["expected_readings"] == 1
    assert found["longest_gap"]["kind"] == "full_window"
    assert found["longest_gap"]["hours"] == 24.0


def test_installed_on_window_end_day_excluded(seeded: Runner) -> None:
    # --to is exclusive: installed on Jan 8 means not yet in the window.
    meter(seeded, "M-EXP-01", "export", "--installed-on", "2026-01-08")
    status, report, _ = quality(seeded)
    assert status == 0
    assert report["meters"] == []
    assert report["rollup"]["excluded_not_yet_installed"] == 1


@pytest.mark.parametrize(
    ("extra", "error"),
    [
        (("--from", TO, "--to", TO), "bad_period"),
        (("--from", TO, "--to", FROM), "bad_period"),
        (("--from", "2026-13-01", "--to", TO), "bad_date"),
        (("--from", "01-01-2026", "--to", TO), "bad_timestamp"),
        (("--from", "2026-01-01T00:00:00", "--to", TO), "naive_timestamp"),
        (("--from", FROM, "--to", TO, "--site", "bad site!"), "bad_code"),
        (("--from", FROM, "--to", TO, "--expected-interval-hours", "0"), "non_positive_value"),
        (("--from", FROM, "--to", TO, "--expected-interval-hours", "-24"), "non_positive_value"),
    ],
)
def test_bad_inputs_are_validation_errors(
    seeded: Runner, extra: tuple[str, ...], error: str
) -> None:
    status, payload, _ = seeded("meter", "quality", *extra)
    assert status == 2
    assert payload["error"] == error  # type: ignore[index]


def test_missing_window_is_an_argparse_error(seeded: Runner) -> None:
    with pytest.raises(SystemExit):
        seeded("meter", "quality")
    with pytest.raises(SystemExit):
        seeded("meter", "quality", "--from", FROM)


def test_timestamp_bounds_with_offset(seeded: Runner) -> None:
    meter(seeded)
    reading(seeded, "2026-01-01T02:00:00Z", "100")
    # 02:00+02:00 is midnight UTC; the reading at 02:00Z is inside.
    status, report, _ = quality(
        seeded, start="2026-01-01T02:00:00+02:00", end="2026-01-02T02:00:00+02:00"
    )
    assert status == 0
    assert report["from"] == "2026-01-01T00:00:00Z"
    assert report["to"] == "2026-01-02T00:00:00Z"
    assert report["window_hours"] == 24.0
    assert entry(report)["reading_count"] == 1


def test_sub_day_window_expected_floors_to_zero(seeded: Runner) -> None:
    meter(seeded)
    reading(seeded, "2026-01-01T06:00:00Z", "100")
    status, report, _ = quality(
        seeded,
        "--expected-interval-hours",
        "24",
        start="2026-01-01T00:00:00Z",
        end="2026-01-01T12:00:00Z",
    )
    assert status == 0
    found = entry(report)
    assert found["expected_readings"] == 0  # no whole day fits
    assert found["missing_readings"] == 0
    assert found["completeness_bp"] is None  # undefined, not 100%
    assert report["rollup"]["completeness_bp"] is None


def test_single_reading_cadence_and_gaps(seeded: Runner) -> None:
    meter(seeded)
    reading(seeded, "2026-01-03T12:00:00Z", "100")
    status, report, _ = quality(seeded)
    assert status == 0
    found = entry(report)
    assert found["reading_count"] == 1
    assert found["actual_median_interval_seconds"] is None
    assert found["estimated_bp"] == 0
    # Leading 2.5 days beats trailing 4.5 days? No: trailing is longer.
    assert found["longest_gap"]["kind"] == "trailing"
    assert found["longest_gap"]["hours"] == 108.0
    assert found["hours_since_last_reading"] == 108.0


@pytest.mark.parametrize(
    ("readings", "kind", "hours"),
    [
        (["2026-01-06", "2026-01-07"], "leading", 120.0),
        (["2026-01-01", "2026-01-07"], "internal", 144.0),
        (["2026-01-01", "2026-01-02"], "trailing", 144.0),
        ([], "full_window", 168.0),
    ],
)
def test_longest_gap_kinds(seeded: Runner, readings: list[str], kind: str, hours: float) -> None:
    meter(seeded)
    daily(seeded, readings, start_kwh=500)
    status, report, _ = quality(seeded)
    assert status == (1 if not readings else 0)
    gap = entry(report)["longest_gap"]
    assert gap["kind"] == kind
    assert gap["hours"] == hours
    assert gap["seconds"] == int(hours * 3600)


def test_actual_median_ignores_long_gap(seeded: Runner) -> None:
    meter(seeded)
    # Gaps of 24h, 24h, 96h: median stays 24h.
    daily(seeded, ["2026-01-01", "2026-01-02", "2026-01-03", "2026-01-07"], start_kwh=500)
    status, report, _ = quality(seeded)
    assert status == 0
    found = entry(report)
    assert found["actual_median_interval_hours"] == 24.0
    assert found["actual_median_interval_seconds"] == 86_400


def test_fractional_hours_since_last_reading(seeded: Runner) -> None:
    meter(seeded)
    reading(seeded, "2026-01-07T12:30:00Z", "100")
    status, report, _ = quality(seeded)
    assert status == 0
    assert entry(report)["hours_since_last_reading"] == 11.5


def test_rollup_across_meters_and_sites(seeded: Runner) -> None:
    meter(seeded)  # M-GEN-01 generation, SITE-01
    history(seeded)
    daily(seeded, ["2026-01-01", "2026-01-02", "2026-01-05"], start_kwh=500)
    meter(seeded, "M-EXP-01", "export")
    reading(seeded, "2026-01-03T00:00:00Z", "50", "M-EXP-01", "--quality", "estimated")
    meter(seeded, "M-IMP-01", "import")  # stale
    assert (
        seeded(
            "site",
            "add",
            "SITE-02",
            "--name",
            "South",
            "--kind",
            "solar",
            "--grid-limit-kw",
            "500",
        )[0]
        == 0
    )
    assert seeded("meter", "add", "M-EXP-02", "--site", "SITE-02", "--kind", "export")[0] == 0
    reading(seeded, "2026-01-04T00:00:00Z", "10", "M-EXP-02")

    status, report, _ = quality(seeded)
    assert status == 1
    # Meters are ordered by code, not insertion order.
    assert [item["meter"] for item in report["meters"]] == [
        "M-EXP-01",
        "M-EXP-02",
        "M-GEN-01",
        "M-IMP-01",
    ]
    rollup = report["rollup"]
    assert rollup["meter_count"] == 4
    assert rollup["active_count"] == 4
    assert rollup["site_count"] == 2
    assert rollup["reading_count"] == 5
    assert rollup["actual_count"] == 4
    assert rollup["estimated_count"] == 1
    assert rollup["stale_meters"] == ["M-IMP-01"]
    assert rollup["meters_with_expected_cadence"] == 1
    assert rollup["expected_readings"] == 7
    assert rollup["completeness_bp"] == 4286
    assert rollup["longest_gap"]["meter"] == "M-IMP-01"
    assert rollup["longest_gap"]["hours"] == 168.0

    by_site = {group["site"]: group for group in report["by_site"]}
    assert by_site["SITE-01"]["meters"] == 3
    assert by_site["SITE-01"]["readings"] == 4
    assert by_site["SITE-01"]["stale_meters"] == ["M-IMP-01"]
    assert by_site["SITE-01"]["expected_readings"] == 7
    assert by_site["SITE-02"]["meters"] == 1
    assert by_site["SITE-02"]["expected_readings"] is None
    assert by_site["SITE-02"]["completeness_bp"] is None


def test_meters_do_not_leak_into_each_other(seeded: Runner, db_path: Path) -> None:
    meter(seeded)
    meter(seeded, "M-EXP-01", "export")
    daily(seeded, ["2026-01-01", "2026-01-02"], start_kwh=500)
    reading(seeded, "2026-01-02T00:00:00Z", "50", "M-EXP-01")
    move_counter(db_path, "M-GEN-01", "2026-01-02T00:00:00Z", 450_000)
    status, report, _ = quality(seeded)
    assert status == 1
    assert entry(report)["rollback_count"] == 1
    other = entry(report, "M-EXP-01")
    assert other["rollback_count"] == 0
    assert other["events"] == []
    assert other["reading_count"] == 1


def test_multiplier_and_asset_reported(seeded: Runner) -> None:
    assert (
        seeded(
            "meter",
            "add",
            "M-CHG-01",
            "--site",
            "SITE-01",
            "--kind",
            "charge",
            "--asset",
            "BAT-01",
            "--multiplier",
            "10",
        )[0]
        == 0
    )
    reading(seeded, "2026-01-02T00:00:00Z", "100", "M-CHG-01")
    status, report, _ = quality(seeded)
    assert status == 0
    found = entry(report, "M-CHG-01")
    assert found["multiplier"] == 10
    assert found["asset"] == "BAT-01"
    assert found["kind"] == "charge"


def test_leap_february_window(seeded: Runner) -> None:
    meter(seeded)
    reading(seeded, "2024-02-29T12:00:00Z", "100")
    status, report, _ = quality(seeded, start="2024-02-28", end="2024-03-01")
    assert status == 0
    assert report["window_hours"] == 48.0  # Feb 28 and leap Feb 29
    assert entry(report)["reading_count"] == 1


def test_one_day_window(seeded: Runner) -> None:
    meter(seeded)
    history(seeded)
    reading(seeded, "2026-01-01T06:00:00Z", "500")
    status, report, _ = quality(seeded, start="2026-01-01", end="2026-01-02")
    assert status == 0
    found = entry(report)
    assert found["expected_readings"] == 1
    assert found["completeness_bp"] == 10_000
    assert found["longest_gap"]["kind"] == "trailing"
    assert found["longest_gap"]["hours"] == 18.0


def test_text_output_unhealthy(seeded: Runner, db_path: Path) -> None:
    meter(seeded)
    history(seeded)
    daily(seeded, ["2026-01-01", "2026-01-02"], start_kwh=500)
    move_counter(db_path, "M-GEN-01", "2026-01-02T00:00:00Z", 450_000)
    meter(seeded, "M-EXP-01", "export")
    status, _payload, text = seeded("meter", "quality", "--from", FROM, "--to", TO, as_json=False)
    assert status == 1
    assert "meter quality 2026-01-01T00:00:00Z..2026-01-08T00:00:00Z" in text
    assert "2 meters, 2 readings, 1 stale, 1 rollbacks, 0 resets, NOT healthy" in text
    assert "M-GEN-01 SITE-01 generation (active): 2/7 readings" in text
    assert "rollback: M-GEN-01 at 2026-01-02T00:00:00Z 500000 -> 450000 Wh" in text
    assert "M-EXP-01 SITE-01 export (active): 0 readings (cadence unknown)" in text
    assert "stale: M-EXP-01 last reading None" in text


def test_text_output_healthy(seeded: Runner) -> None:
    meter(seeded)
    history(seeded)
    daily(seeded, [f"2026-01-0{day}" for day in range(1, 8)], start_kwh=500)
    status, _payload, text = seeded("meter", "quality", "--from", FROM, "--to", TO, as_json=False)
    assert status == 0
    assert "1 meters, 7 readings, 0 stale, 0 rollbacks, 0 resets, healthy" in text
    assert "7/7 readings (10000 bp, inferred cadence)" in text
    assert "longest gap 24.0h (internal)" in text
    assert "stale:" not in text
    assert "rollback:" not in text


def test_report_is_read_only_and_repeatable(seeded: Runner) -> None:
    meter(seeded)
    history(seeded)
    daily(seeded, ["2026-01-01", "2026-01-02"], start_kwh=500)
    first_status, first, _ = quality(seeded)
    second_status, second, _ = quality(seeded)
    assert first_status == second_status == 0
    assert first == second
    assert seeded("meter", "list")[1]["count"] == 1  # type: ignore[index]
    assert seeded("reading", "list", "M-GEN-01")[1]["count"] == 6  # type: ignore[index]
    assert "meter quality" not in MUTATING


def test_leaf_is_documented_read() -> None:
    from pathlib import Path as _Path

    from solvara.cli import build_parser, leaf_commands

    assert "meter quality" in leaf_commands(build_parser())
    assert "meter quality" not in MUTATING
    docs = _Path("docs/commands.md").read_text()
    assert "`meter quality --from DATE --to DATE" in docs


@pytest.mark.parametrize(
    ("interval", "expected", "completeness"),
    [("1", 168, 119), ("6", 28, 714), ("24", 7, 2857), ("84", 2, 10_000), ("200", 0, None)],
)
def test_declared_interval_matrix(
    seeded: Runner, interval: str, expected: int, completeness: int | None
) -> None:
    meter(seeded)
    daily(seeded, ["2026-01-01", "2026-01-02"], start_kwh=500)
    status, report, _ = quality(seeded, "--expected-interval-hours", interval)
    assert status == 0
    found = entry(report)
    assert found["expected_readings"] == expected
    assert found["completeness_bp"] == completeness


@pytest.mark.parametrize(
    ("gap_days", "expected_hours"),
    [(1, 24.0), (2, 48.0), (7, 168.0)],
)
def test_inferred_cadence_matrix(seeded: Runner, gap_days: int, expected_hours: float) -> None:
    meter(seeded)
    # Three history readings spaced gap_days apart, ending Dec 31.
    for index in range(3):
        day = 31 - gap_days * (2 - index)
        reading(seeded, f"2025-12-{day:02d}T00:00:00Z", str(100 + 100 * index))
    reading(seeded, "2026-01-03T00:00:00Z", "500")
    status, report, _ = quality(seeded)
    assert status == 0
    assert entry(report)["expected_interval_hours"] == expected_hours


def test_completeness_caps_per_meter_not_fleet_net(seeded: Runner) -> None:
    # One meter reads twice as often as expected, the other barely:
    # the busy meter must not mask the quiet one's shortfall.
    meter(seeded)
    meter(seeded, "M-EXP-01", "export")
    for day in range(1, 8):
        reading(seeded, f"2026-01-0{day}T00:00:00Z", str(100 * day))
        reading(seeded, f"2026-01-0{day}T12:00:00Z", str(100 * day + 50))
    daily(seeded, ["2026-01-01", "2026-01-02", "2026-01-03"], code="M-EXP-01")
    status, report, _ = quality(seeded, "--expected-interval-hours", "24")
    assert status == 0
    assert entry(report)["reading_count"] == 14
    assert entry(report)["completeness_bp"] == 10_000
    assert entry(report, "M-EXP-01")["completeness_bp"] == 4286
    # Capped per meter: (7 + 3) / 14, not (14 + 3) / 14.
    assert report["rollup"]["expected_readings"] == 14
    assert report["rollup"]["completeness_bp"] == 7143
    assert report["by_site"][0]["completeness_bp"] == 7143


def test_hourly_meter_inferred_cadence(seeded: Runner) -> None:
    meter(seeded)
    for hour in range(4):
        reading(seeded, f"2025-12-31T{20 + hour:02d}:00:00Z", str(100 + hour))
    for hour in range(24):
        reading(seeded, f"2026-01-01T{hour:02d}:00:00Z", str(200 + hour))
    status, report, _ = quality(seeded, start="2026-01-01", end="2026-01-02")
    assert status == 0
    found = entry(report)
    assert found["cadence_source"] == "inferred"
    assert found["expected_interval_hours"] == 1.0
    assert found["expected_readings"] == 24
    assert found["completeness_bp"] == 10_000
    assert found["actual_median_interval_hours"] == 1.0
    assert found["longest_gap"]["hours"] == 1.0
    assert found["overdue_intervals"] == 0


def test_flag_combination_order(seeded: Runner, db_path: Path) -> None:
    meter(seeded)
    history(seeded)
    reading(seeded, "2026-01-01T00:00:00Z", "500", "M-GEN-01", "--quality", "estimated")
    reading(
        seeded,
        "2026-01-02T00:00:00Z",
        "10",
        "M-GEN-01",
        "--reset",
        "--note",
        "replaced",
    )
    reading(seeded, "2026-01-03T00:00:00Z", "110")
    move_counter(db_path, "M-GEN-01", "2026-01-03T00:00:00Z", 5_000)
    status, report, _ = quality(seeded)
    assert status == 1  # the rollback, not the reset or estimate
    found = entry(report)
    assert found["reset_count"] == 1
    assert found["rollback_count"] == 1
    assert [event["kind"] for event in found["events"]] == ["reset", "rollback"]
    assert found["flags"] == [
        "rollback",
        "reset",
        "estimated",
        "incomplete",
        "overdue_gap",
    ]


def test_reset_outside_window_not_an_event(seeded: Runner) -> None:
    meter(seeded)
    reading(seeded, "2025-12-30T00:00:00Z", "500")
    reading(
        seeded,
        "2025-12-31T00:00:00Z",
        "10",
        "M-GEN-01",
        "--reset",
        "--note",
        "replaced before window",
    )
    reading(seeded, "2026-01-02T00:00:00Z", "110")
    reading(
        seeded,
        "2026-01-09T00:00:00Z",
        "5",
        "M-GEN-01",
        "--reset",
        "--note",
        "replaced after window",
    )
    status, report, _ = quality(seeded)
    assert status == 0
    found = entry(report)
    assert found["reset_count"] == 0
    assert found["events"] == []
    assert found["predecessor_at"] == "2025-12-31T00:00:00Z"
    assert found["successor_at"] == "2026-01-09T00:00:00Z"


def test_estimated_history_still_infers_cadence(seeded: Runner) -> None:
    meter(seeded)
    for index, day in enumerate(("2025-12-29", "2025-12-30", "2025-12-31")):
        reading(
            seeded,
            f"{day}T00:00:00Z",
            str(100 + 100 * index),
            "M-GEN-01",
            "--quality",
            "estimated",
        )
    reading(seeded, "2026-01-02T00:00:00Z", "500")
    status, report, _ = quality(seeded)
    assert status == 0
    found = entry(report)
    assert found["cadence_source"] == "inferred"
    assert found["expected_interval_hours"] == 24.0
    # Estimated history does not leak into the window's quality split.
    assert found["estimated_count"] == 0
    assert found["actual_count"] == 1


def test_charge_and_discharge_kinds_reported(seeded: Runner) -> None:
    for code, kind in (("M-CHG-01", "charge"), ("M-DIS-01", "discharge")):
        assert (
            seeded(
                "meter",
                "add",
                code,
                "--site",
                "SITE-01",
                "--kind",
                kind,
                "--asset",
                "BAT-01",
            )[0]
            == 0
        )
        reading(seeded, "2026-01-02T00:00:00Z", "100", code)
    status, report, _ = quality(seeded)
    assert status == 0
    assert [item["kind"] for item in report["meters"]] == ["charge", "discharge"]
    assert all(item["reading_count"] == 1 for item in report["meters"])


def test_window_before_any_reading(seeded: Runner) -> None:
    meter(seeded)
    daily(seeded, ["2026-02-01", "2026-02-02"], start_kwh=500)
    status, report, _ = quality(seeded)
    assert status == 1
    found = entry(report)
    assert found["stale"] is True
    assert found["predecessor_at"] is None
    assert found["successor_at"] == "2026-02-01T00:00:00Z"
    assert found["hours_since_last_reading"] is None


def test_declared_cadence_with_installed_clipping_and_stale(seeded: Runner) -> None:
    meter(seeded, "M-EXP-01", "export", "--installed-on", "2026-01-06")
    status, report, _ = quality(seeded, "--expected-interval-hours", "12")
    assert status == 1
    found = entry(report, "M-EXP-01")
    assert found["effective_from"] == "2026-01-06T00:00:00Z"
    assert found["expected_readings"] == 4  # two days at 12h cadence
    assert found["missing_readings"] == 4
    assert found["longest_gap"]["hours"] == 48.0
    assert found["flags"] == ["stale", "incomplete", "overdue_gap"]


def test_longest_gap_tie_goes_to_earliest(seeded: Runner) -> None:
    meter(seeded)
    # Leading and trailing spans are both 3.5 days.
    reading(seeded, "2026-01-04T12:00:00Z", "100")
    status, report, _ = quality(seeded)
    assert status == 0
    gap = entry(report)["longest_gap"]
    assert gap["kind"] == "leading"
    assert gap["starts_at"] == "2026-01-01T00:00:00Z"
    assert gap["ends_at"] == "2026-01-04T12:00:00Z"
    assert gap["hours"] == 84.0
