"""Crew utilisation report: rostered vs worked, overtime, travel, idle.

Everything goes through the CLI entry point.  The exceptions are
seeding states ``shift add`` cannot produce -- completed shifts (no
CLI transition records them), overlaps and over-long intervals
(import/restore/direct-edit rows) -- which are placed with direct
database writes, exactly the rows a read-only audit must still
measure honestly.
"""

from __future__ import annotations

import random
import sqlite3
from datetime import date, timedelta
from itertools import pairwise
from pathlib import Path

import pytest

from solvara.cli_mutating import MUTATING
from tests.conftest import Runner

WEEK = ("2026-03-02", "2026-03-08")  # seven days: 40h default capacity
HOUR = 3600


def util(
    run: Runner,
    window: tuple[str, str] = WEEK,
    *extra: str,
    as_json: bool = True,
) -> tuple[int, dict, str]:  # type: ignore[type-arg]
    status, payload, text = run(
        "crew", "utilisation", "--from", window[0], "--to", window[1], *extra, as_json=as_json
    )
    report = (
        payload["utilisation"] if isinstance(payload, dict) and "utilisation" in payload else {}
    )
    return status, report, text


def member(report: dict, code: str = "CR-01") -> dict:  # type: ignore[type-arg]
    return next(item for item in report["crew"] if item["crew"] == code)


def site_row(report: dict, code: str = "SITE-01") -> dict:  # type: ignore[type-arg]
    return next(item for item in report["sites"] if item["site"] == code)


def duty_row(report: dict, duty: str = "operations") -> dict:  # type: ignore[type-arg]
    return next(item for item in report["duties"] if item["duty"] == duty)


def add_site(run: Runner, code: str = "SITE-02") -> None:
    status, payload, _ = run(
        "site", "add", code, "--name", code, "--kind", "solar", "--grid-limit-kw", "500"
    )
    assert status == 0, payload


def crew(
    run: Runner,
    code: str = "CR-01",
    home: str | None = "SITE-01",
    role: str = "operator",
) -> None:
    argv = ["crew", "add", code, "--name", f"Crew {code}", "--role", role]
    if home is not None:
        argv += ["--home-site", home]
    status, payload, _ = run(*argv)
    assert status == 0, payload


def shift(
    run: Runner,
    code: str,
    starts: str,
    ends: str,
    crew_code: str = "CR-01",
    site: str = "SITE-01",
    duty: str = "operations",
) -> None:
    status, payload, _ = run(
        "shift",
        "add",
        code,
        "--crew",
        crew_code,
        "--site",
        site,
        "--duty",
        duty,
        "--starts-at",
        starts,
        "--ends-at",
        ends,
    )
    assert status == 0, payload


def set_status(db_path: Path, code: str, status: str) -> None:
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE shifts SET status = ? WHERE code = ?", (status, code))


def insert_shift(
    db_path: Path,
    code: str,
    starts: str,
    ends: str,
    crew_code: str = "CR-01",
    site: str = "SITE-01",
    status: str = "scheduled",
    duty: str = "operations",
) -> None:
    with sqlite3.connect(db_path) as conn:
        crew_id = conn.execute(
            "SELECT id FROM crew_members WHERE code = ?", (crew_code,)
        ).fetchone()[0]
        site_id = conn.execute("SELECT id FROM sites WHERE code = ?", (site,)).fetchone()[0]
        conn.execute(
            "INSERT INTO shifts (code, crew_id, site_id, duty, starts_at, ends_at,"
            " status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, '2026-01-01T00:00:00Z')",
            (code, crew_id, site_id, duty, starts, ends, status),
        )


def weekday_shifts(
    run: Runner,
    db_path: Path,
    crew_code: str = "CR-01",
    site: str = "SITE-01",
    days: int = 5,
    hours: int = 8,
    completed: int = 0,
    prefix: str = "SH",
) -> None:
    """``days`` shifts from Monday 2026-03-02, 08:00 start."""
    for index in range(days):
        day = date(2026, 3, 2) + timedelta(days=index)
        code = f"{prefix}-{crew_code}-{index}"
        shift(
            run,
            code,
            f"{day.isoformat()}T08:00:00Z",
            f"{day.isoformat()}T{8 + hours:02d}:00:00Z",
            crew_code=crew_code,
            site=site,
        )
        if index < completed:
            set_status(db_path, code, "completed")


def test_empty_fleet_is_within_band(run: Runner) -> None:
    status, report, _ = util(run)
    assert status == 0
    assert report["from"] == WEEK[0]
    assert report["to"] == WEEK[1]
    assert report["window_days"] == 7
    assert report["site"] is None
    assert report["crew_filter"] is None
    assert report["include_inactive"] is False
    assert report["standard_hours_per_week"] == 40.0
    assert report["standard_day_hours"] == 8.0
    assert report["capacity_seconds_per_crew"] == 40 * HOUR
    assert report["capacity_hours_per_crew"] == 40.0
    assert report["band"] == {"min_pct": 50.0, "max_pct": 110.0}
    assert report["crew"] == []
    assert report["sites"] == []
    assert report["duties"] == []
    assert report["within_band"] is True
    rollup = report["rollup"]
    assert rollup["crew_count"] == 0
    assert rollup["utilisation_pct"] is None
    assert rollup["fulfilment_pct"] is None
    assert rollup["travel_share_pct"] is None
    assert rollup["busiest_crew"] is None
    assert rollup["outside_band_crew"] == []
    assert rollup["within_band"] is True


def test_rules_are_stated_in_payload(run: Runner) -> None:
    _, report, _ = util(run)
    rules = report["rules"]
    assert "scheduled+completed" in rules["rostered"]
    assert "completed" in rules["worked"]
    assert "away from home site" in rules["travel"]
    assert "standard day" in rules["overtime"]
    assert "11h" in rules["idle"]


def test_full_standard_week_is_exactly_100_percent(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    weekday_shifts(seeded, db_path, completed=5)
    status, report, _ = util(seeded)
    assert status == 0
    item = member(report)
    assert item["crew"] == "CR-01"
    assert item["name"] == "Crew CR-01"
    assert item["role"] == "operator"
    assert item["status"] == "active"
    assert item["home_site"] == "SITE-01"
    assert item["shifts"] == 5
    assert item["completed_shifts"] == 5
    assert item["scheduled_shifts"] == 0
    assert item["cancelled_shifts"] == 0
    assert item["rostered_seconds"] == 40 * HOUR
    assert item["rostered_hours"] == 40.0
    assert item["worked_seconds"] == 40 * HOUR
    assert item["pending_seconds"] == 0
    assert item["unworked_seconds"] == 0
    assert item["capacity_seconds"] == 40 * HOUR
    assert item["utilisation_pct"] == 100.0
    assert item["worked_utilisation_pct"] == 100.0
    assert item["fulfilment_pct"] == 100.0
    assert item["band"] == "within"
    assert item["within_band"] is True
    assert item["overtime_seconds"] == 0
    assert item["travel_seconds"] == 0
    assert item["travel_share_pct"] == 0.0
    assert item["home_seconds"] == 40 * HOUR
    assert item["site_switches"] == 0
    assert item["sites"] == ["SITE-01"]
    assert item["duties"] == ["operations"]
    assert item["rostered_days"] == 5
    assert item["idle_days"] == 2
    assert item["longest_rostered_streak_days"] == 5
    assert item["longest_idle_streak_days"] == 2
    assert item["flags"] == []
    assert report["within_band"] is True


def test_rostered_vs_worked_split(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    weekday_shifts(seeded, db_path, completed=3)
    status, report, _ = util(seeded)
    assert status == 0  # rostered 40h is in band even though 16h unworked
    item = member(report)
    assert item["rostered_hours"] == 40.0
    assert item["worked_hours"] == 24.0
    assert item["pending_hours"] == 16.0
    assert item["unworked_seconds"] == 16 * HOUR
    assert item["fulfilment_pct"] == 60.0
    assert item["worked_utilisation_pct"] == 60.0
    assert item["utilisation_pct"] == 100.0
    assert "low_fulfilment" in item["flags"]
    rollup = report["rollup"]
    assert rollup["worked_hours"] == 24.0
    assert rollup["pending_seconds"] == 16 * HOUR
    assert rollup["fulfilment_pct"] == 60.0
    assert rollup["completed_shifts"] == 3


def test_no_shifts_is_below_band_and_exits_one(seeded: Runner) -> None:
    crew(seeded)
    status, report, _ = util(seeded)
    assert status == 1
    item = member(report)
    assert item["shifts"] == 0
    assert item["rostered_seconds"] == 0
    assert item["utilisation_pct"] == 0.0
    assert item["fulfilment_pct"] is None
    assert item["travel_share_pct"] is None
    assert item["cancellation_share_pct"] is None
    assert item["band"] == "below"
    assert item["within_band"] is False
    assert item["rostered_days"] == 0
    assert item["idle_days"] == 7
    assert item["longest_idle_streak_days"] == 7
    assert item["gap_count"] == 0
    assert item["idle_gaps"] == []
    assert "below_band" in item["flags"]
    assert "no_shifts" in item["flags"]
    assert report["within_band"] is False
    assert report["rollup"]["below_band_crew"] == ["CR-01"]
    assert report["rollup"]["members_with_no_shifts"] == 1
    assert report["rollup"]["busiest_crew"] is None


def test_zero_minimum_band_admits_idle_crew(seeded: Runner) -> None:
    crew(seeded)
    status, report, _ = util(seeded, WEEK, "--min-utilisation-pct", "0")
    assert status == 0
    assert member(report)["band"] == "within"
    assert "below_band" not in member(report)["flags"]


def test_exactly_at_minimum_is_within(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    weekday_shifts(seeded, db_path, days=2, hours=10)  # 20h = 50% of 40h
    status, report, _ = util(seeded)
    assert status == 0
    item = member(report)
    assert item["utilisation_pct"] == 50.0
    assert item["band"] == "within"


def test_just_below_minimum_exits_one(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    weekday_shifts(seeded, db_path, days=2, hours=9)  # 18h = 45%
    status, report, _ = util(seeded)
    assert status == 1
    assert member(report)["utilisation_pct"] == 45.0
    assert member(report)["band"] == "below"


def test_exactly_at_maximum_is_within(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    weekday_shifts(seeded, db_path, days=4, hours=11)  # 44h = 110%
    status, report, _ = util(seeded)
    assert status == 0
    item = member(report)
    assert item["utilisation_pct"] == 110.0
    assert item["band"] == "within"
    assert item["over_capacity_seconds"] == 4 * HOUR


def test_above_maximum_exits_one(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    weekday_shifts(seeded, db_path, days=5, hours=10)  # 50h = 125%
    status, report, _ = util(seeded)
    assert status == 1
    item = member(report)
    assert item["utilisation_pct"] == 125.0
    assert item["band"] == "above"
    assert "above_band" in item["flags"]
    assert report["rollup"]["above_band_crew"] == ["CR-01"]
    assert report["rollup"]["members_above_band"] == 1


def test_custom_band_changes_verdict(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    weekday_shifts(seeded, db_path, days=5, hours=10)
    status, report, _ = util(
        seeded, WEEK, "--min-utilisation-pct", "100", "--max-utilisation-pct", "130"
    )
    assert status == 0
    assert report["band"] == {"min_pct": 100.0, "max_pct": 130.0}
    assert member(report)["band"] == "within"
    status, report, _ = util(seeded, WEEK, "--max-utilisation-pct", "124.99")
    assert status == 1
    assert member(report)["band"] == "above"


def test_fractional_band_boundary_is_exact(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    weekday_shifts(seeded, db_path, days=2, hours=10)  # exactly 50%
    status, _, _ = util(seeded, WEEK, "--min-utilisation-pct", "50.01")
    assert status == 1
    status, _, _ = util(seeded, WEEK, "--min-utilisation-pct", "49.99")
    assert status == 0


def test_overtime_is_beyond_standard_day(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    weekday_shifts(seeded, db_path, days=5, hours=10, completed=2)
    _, report, _ = util(seeded)
    item = member(report)
    assert item["overtime_seconds"] == 10 * HOUR  # 2h beyond 8h, five days
    assert item["overtime_hours"] == 10.0
    assert item["worked_overtime_seconds"] == 4 * HOUR
    assert item["long_shifts"] == 5
    assert "overtime" in item["flags"]
    assert report["rollup"]["overtime_hours"] == 10.0
    assert report["rollup"]["worked_overtime_seconds"] == 4 * HOUR
    assert report["rollup"]["members_with_overtime"] == 1
    assert site_row(report)["shift_overtime_seconds"] == 10 * HOUR


def test_short_days_have_no_overtime_even_when_week_is_full(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    weekday_shifts(seeded, db_path, days=5, hours=8)
    _, report, _ = util(seeded)
    assert member(report)["overtime_seconds"] == 0
    assert member(report)["long_shifts"] == 0


def test_split_day_overtime_counts_day_total(seeded: Runner, db_path: Path) -> None:
    # Two imported shifts on one day: 6h + 6h = 12h, so 4h overtime
    # although neither shift alone exceeds the standard day.
    crew(seeded)
    insert_shift(db_path, "SH-A", "2026-03-02T00:00:00Z", "2026-03-02T06:00:00Z")
    insert_shift(db_path, "SH-B", "2026-03-02T12:00:00Z", "2026-03-02T18:00:00Z")
    _, report, _ = util(seeded, WEEK, "--min-utilisation-pct", "0")
    item = member(report)
    assert item["rostered_hours"] == 12.0
    assert item["overtime_seconds"] == 4 * HOUR
    assert item["long_shifts"] == 0
    assert site_row(report)["shift_overtime_seconds"] == 0


def test_shift_crossing_midnight_splits_overtime_by_day(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    # 20:00-08:00: 4h on Monday, 8h on Tuesday, no day exceeds 8h.
    shift(seeded, "SH-N", "2026-03-02T20:00:00Z", "2026-03-03T08:00:00Z")
    _, report, _ = util(seeded, WEEK, "--min-utilisation-pct", "0")
    item = member(report)
    assert item["rostered_hours"] == 12.0
    assert item["overtime_seconds"] == 0
    assert item["rostered_days"] == 2
    assert item["long_shifts"] == 1  # the shift itself is longer than a standard day


def test_travel_is_away_from_home_site(seeded: Runner, db_path: Path) -> None:
    add_site(seeded)
    crew(seeded)
    weekday_shifts(seeded, db_path, days=3, prefix="HOME")
    for index in range(2):
        day = date(2026, 3, 5) + timedelta(days=index)
        shift(
            seeded,
            f"AWAY-{index}",
            f"{day.isoformat()}T08:00:00Z",
            f"{day.isoformat()}T16:00:00Z",
            site="SITE-02",
        )
    set_status(db_path, "AWAY-0", "completed")
    status, report, _ = util(seeded)
    assert status == 0
    item = member(report)
    assert item["travel_seconds"] == 16 * HOUR
    assert item["travel_hours"] == 16.0
    assert item["travel_share_pct"] == 40.0
    assert item["home_seconds"] == 24 * HOUR
    assert item["unknown_home_seconds"] == 0
    assert item["worked_travel_seconds"] == 8 * HOUR
    assert item["site_switches"] == 1
    assert item["sites"] == ["SITE-01", "SITE-02"]
    assert "high_travel" not in item["flags"]
    assert report["rollup"]["travel_share_pct"] == 40.0
    assert report["rollup"]["site_switches"] == 1
    assert site_row(report, "SITE-02")["travel_share_pct"] == 100.0
    assert site_row(report, "SITE-01")["travel_share_pct"] == 0.0


def test_high_travel_flag_at_half(seeded: Runner, db_path: Path) -> None:
    add_site(seeded)
    crew(seeded)
    weekday_shifts(seeded, db_path, days=2, prefix="HOME")
    for index in range(2):
        day = date(2026, 3, 4) + timedelta(days=index)
        shift(
            seeded,
            f"AWAY-{index}",
            f"{day.isoformat()}T08:00:00Z",
            f"{day.isoformat()}T16:00:00Z",
            site="SITE-02",
        )
    _, report, _ = util(seeded)
    assert member(report)["travel_share_pct"] == 50.0
    assert "high_travel" in member(report)["flags"]


def test_site_switches_count_each_change(seeded: Runner) -> None:
    add_site(seeded)
    crew(seeded)
    plan = ["SITE-01", "SITE-02", "SITE-02", "SITE-01", "SITE-02"]
    for index, site in enumerate(plan):
        day = date(2026, 3, 2) + timedelta(days=index)
        shift(
            seeded,
            f"SH-{index}",
            f"{day.isoformat()}T08:00:00Z",
            f"{day.isoformat()}T16:00:00Z",
            site=site,
        )
    _, report, _ = util(seeded)
    assert member(report)["site_switches"] == 3
    assert member(report)["travel_hours"] == 24.0


def test_unknown_home_site_is_not_travel(seeded: Runner, db_path: Path) -> None:
    crew(seeded, home=None)
    weekday_shifts(seeded, db_path)
    _, report, _ = util(seeded)
    item = member(report)
    assert item["home_site"] is None
    assert item["travel_seconds"] == 0
    assert item["travel_share_pct"] == 0.0
    assert item["home_seconds"] == 0
    assert item["unknown_home_seconds"] == 40 * HOUR
    assert "unknown_home_site" in item["flags"]
    assert site_row(report)["travel_seconds"] == 0


def test_idle_gaps_net_of_minimum_rest(seeded: Runner) -> None:
    crew(seeded)
    shift(seeded, "SH-1", "2026-03-02T08:00:00Z", "2026-03-02T16:00:00Z")
    shift(seeded, "SH-2", "2026-03-04T08:00:00Z", "2026-03-04T16:00:00Z")
    shift(seeded, "SH-3", "2026-03-05T08:00:00Z", "2026-03-05T16:00:00Z")
    _, report, _ = util(seeded, WEEK, "--min-utilisation-pct", "0")
    item = member(report)
    assert item["gap_count"] == 2
    first, second = item["idle_gaps"]
    assert first["after_shift"] == "SH-1"
    assert first["before_shift"] == "SH-2"
    assert first["from"] == "2026-03-02T16:00:00Z"
    assert first["to"] == "2026-03-04T08:00:00Z"
    assert first["gap_seconds"] == 40 * HOUR
    assert first["gap_hours"] == 40.0
    assert first["idle_seconds"] == 29 * HOUR  # 40h gap less 11h rest
    assert second["gap_hours"] == 16.0
    assert second["idle_hours"] == 5.0
    assert item["idle_gap_seconds"] == 34 * HOUR
    assert item["idle_gap_hours"] == 34.0
    assert item["longest_gap_hours"] == 40.0
    assert item["gaps_over_24h"] == 1
    assert item["gaps_over_72h"] == 0
    assert report["rollup"]["idle_gap_hours"] == 34.0


def test_long_idle_gap_flag(seeded: Runner) -> None:
    crew(seeded)
    shift(seeded, "SH-1", "2026-03-02T08:00:00Z", "2026-03-02T16:00:00Z")
    shift(seeded, "SH-2", "2026-03-06T08:00:00Z", "2026-03-06T16:00:00Z")
    _, report, _ = util(seeded, WEEK, "--min-utilisation-pct", "0")
    item = member(report)
    assert item["longest_gap_hours"] == 88.0
    assert item["gaps_over_72h"] == 1
    assert "long_idle_gap" in item["flags"]
    assert item["longest_idle_streak_days"] == 3
    assert item["idle_days"] == 5


def test_back_to_back_rest_gap_has_no_idle(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    insert_shift(db_path, "SH-1", "2026-03-02T08:00:00Z", "2026-03-02T16:00:00Z")
    insert_shift(db_path, "SH-2", "2026-03-03T03:00:00Z", "2026-03-03T11:00:00Z")
    _, report, _ = util(seeded, WEEK, "--min-utilisation-pct", "0")
    gap = member(report)["idle_gaps"][0]
    assert gap["gap_hours"] == 11.0
    assert gap["idle_seconds"] == 0


def test_cancelled_shifts_are_lost_roster(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    weekday_shifts(seeded, db_path, days=5, completed=4)
    assert seeded("shift", "cancel", "SH-CR-01-4")[0] == 0
    status, report, _ = util(seeded)
    assert status == 0  # 32h rostered is 80%, still in band
    item = member(report)
    assert item["shifts"] == 4
    assert item["cancelled_shifts"] == 1
    assert item["rostered_hours"] == 32.0
    assert item["worked_hours"] == 32.0
    assert item["cancelled_hours"] == 8.0
    assert item["cancellation_share_pct"] == 20.0
    assert item["utilisation_pct"] == 80.0
    assert item["fulfilment_pct"] == 100.0
    assert "cancellations" in item["flags"]
    assert report["rollup"]["cancelled_shifts"] == 1
    assert report["rollup"]["cancelled_seconds"] == 8 * HOUR
    assert site_row(report)["cancelled_shifts"] == 1
    assert site_row(report)["cancellation_share_pct"] == 20.0


def test_all_cancelled_is_below_band(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    weekday_shifts(seeded, db_path, days=2)
    for index in range(2):
        set_status(db_path, f"SH-CR-01-{index}", "cancelled")
    status, report, _ = util(seeded)
    assert status == 1
    item = member(report)
    assert item["rostered_seconds"] == 0
    assert item["cancellation_share_pct"] == 100.0
    assert site_row(report)["rostered_seconds"] == 0
    assert site_row(report)["fulfilment_pct"] is None


def test_window_clips_shifts_at_both_ends(seeded: Runner) -> None:
    crew(seeded)
    # Starts before the window, ends inside it: 4h count.
    shift(seeded, "SH-IN", "2026-03-01T20:00:00Z", "2026-03-02T04:00:00Z")
    # Starts inside, ends after: the last day counts in full to midnight.
    shift(seeded, "SH-OUT", "2026-03-08T20:00:00Z", "2026-03-09T04:00:00Z")
    _, report, _ = util(seeded, WEEK, "--min-utilisation-pct", "0")
    item = member(report)
    assert item["shifts"] == 2
    assert item["rostered_hours"] == 8.0
    assert item["rostered_days"] == 2


def test_shifts_outside_window_are_ignored(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    weekday_shifts(seeded, db_path, days=5)
    shift(seeded, "SH-BEFORE", "2026-02-20T08:00:00Z", "2026-02-20T16:00:00Z")
    shift(seeded, "SH-AFTER", "2026-03-20T08:00:00Z", "2026-03-20T16:00:00Z")
    _, report, _ = util(seeded)
    assert member(report)["shifts"] == 5
    assert member(report)["rostered_hours"] == 40.0


def test_single_day_window_prorates_capacity(seeded: Runner) -> None:
    crew(seeded)
    shift(seeded, "SH-1", "2026-03-02T08:00:00Z", "2026-03-02T16:00:00Z")
    status, report, _ = util(seeded, ("2026-03-02", "2026-03-02"))
    assert report["window_days"] == 1
    assert report["capacity_seconds_per_crew"] == round(40 * HOUR / 7)
    item = member(report)
    assert item["utilisation_pct"] == 140.0
    assert item["band"] == "above"
    assert status == 1


def test_fortnight_capacity_doubles(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    weekday_shifts(seeded, db_path, days=5)
    for index in range(5):
        day = date(2026, 3, 9) + timedelta(days=index)
        shift(
            seeded,
            f"SH-W2-{index}",
            f"{day.isoformat()}T08:00:00Z",
            f"{day.isoformat()}T16:00:00Z",
        )
    status, report, _ = util(seeded, ("2026-03-02", "2026-03-15"))
    assert status == 0
    assert report["window_days"] == 14
    assert report["capacity_hours_per_crew"] == 80.0
    assert member(report)["utilisation_pct"] == 100.0
    assert member(report)["idle_days"] == 4


def test_standard_hours_change_capacity_and_day(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    weekday_shifts(seeded, db_path, days=5, hours=8)
    status, report, _ = util(seeded, WEEK, "--standard-hours-per-week", "37.5")
    assert report["standard_hours_per_week"] == 37.5
    assert report["standard_day_hours"] == 7.5
    assert report["capacity_hours_per_crew"] == 37.5
    item = member(report)
    assert item["utilisation_pct"] == 106.67
    assert item["overtime_seconds"] == round(2.5 * HOUR)  # 0.5h a day
    assert status == 0


def test_standard_hours_sixty_is_allowed(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    weekday_shifts(seeded, db_path, days=5, hours=12)
    status, report, _ = util(seeded, WEEK, "--standard-hours-per-week", "60")
    assert status == 0
    assert report["standard_day_hours"] == 12.0
    assert member(report)["overtime_seconds"] == 0
    assert member(report)["utilisation_pct"] == 100.0


def test_site_filter_counts_only_that_site(seeded: Runner, db_path: Path) -> None:
    add_site(seeded)
    crew(seeded)
    weekday_shifts(seeded, db_path, days=3, prefix="HOME")
    for index in range(2):
        day = date(2026, 3, 5) + timedelta(days=index)
        shift(
            seeded,
            f"AWAY-{index}",
            f"{day.isoformat()}T08:00:00Z",
            f"{day.isoformat()}T16:00:00Z",
            site="SITE-02",
        )
    status, report, _ = util(seeded, WEEK, "--site", "SITE-02")
    assert report["site"] == "SITE-02"
    item = member(report)
    assert item["shifts"] == 2
    assert item["rostered_hours"] == 16.0
    assert item["utilisation_pct"] == 40.0  # share of whole capacity at SITE-02
    assert item["band"] == "below"
    assert status == 1
    assert [row["site"] for row in report["sites"]] == ["SITE-02"]
    assert report["rollup"]["site_count"] == 1


def test_site_filter_universe_is_home_plus_rostered(seeded: Runner, db_path: Path) -> None:
    add_site(seeded)
    crew(seeded, "CR-HOME", home="SITE-02")  # homed there, no shifts: assessed
    crew(seeded, "CR-VISIT", home="SITE-01")  # rostered there: assessed
    crew(seeded, "CR-ELSE", home="SITE-01")  # neither: not assessed
    weekday_shifts(seeded, db_path, crew_code="CR-VISIT", site="SITE-02", days=5)
    weekday_shifts(seeded, db_path, crew_code="CR-ELSE", site="SITE-01", days=5)
    status, report, _ = util(seeded, WEEK, "--site", "SITE-02")
    assert [item["crew"] for item in report["crew"]] == ["CR-HOME", "CR-VISIT"]
    assert member(report, "CR-HOME")["band"] == "below"
    assert member(report, "CR-VISIT")["utilisation_pct"] == 100.0
    assert status == 1  # the idle home member is outside the band
    assert report["rollup"]["crew_count"] == 2


def test_site_filter_with_named_crew_always_assesses_them(seeded: Runner, db_path: Path) -> None:
    add_site(seeded)
    crew(seeded, "CR-01", home="SITE-01")
    weekday_shifts(seeded, db_path, days=5)
    status, report, _ = util(seeded, WEEK, "--site", "SITE-02", "--crew", "CR-01")
    assert [item["crew"] for item in report["crew"]] == ["CR-01"]
    assert member(report)["shifts"] == 0
    assert status == 1


def test_crew_filter_assesses_one_member(seeded: Runner, db_path: Path) -> None:
    crew(seeded, "CR-01")
    crew(seeded, "CR-02")
    weekday_shifts(seeded, db_path, crew_code="CR-01", days=5)
    status, report, _ = util(seeded, WEEK, "--crew", "CR-01")
    assert status == 0  # idle CR-02 is not assessed
    assert report["crew_filter"] == "CR-01"
    assert [item["crew"] for item in report["crew"]] == ["CR-01"]
    status, report, _ = util(seeded, WEEK, "--crew", "CR-02")
    assert status == 1
    assert member(report, "CR-02")["band"] == "below"


def test_inactive_excluded_by_default(seeded: Runner, db_path: Path) -> None:
    crew(seeded, "CR-01")
    crew(seeded, "CR-02")
    weekday_shifts(seeded, db_path, crew_code="CR-01", days=5)
    weekday_shifts(seeded, db_path, crew_code="CR-02", days=5)
    assert seeded("crew", "status", "CR-02", "inactive")[0] == 0
    status, report, _ = util(seeded)
    assert status == 0
    assert [item["crew"] for item in report["crew"]] == ["CR-01"]
    assert report["rollup"]["inactive_count"] == 0
    assert site_row(report)["crew_count"] == 1
    assert site_row(report)["rostered_hours"] == 40.0


def test_include_inactive_assesses_them(seeded: Runner, db_path: Path) -> None:
    crew(seeded, "CR-01")
    crew(seeded, "CR-02")
    weekday_shifts(seeded, db_path, crew_code="CR-01", days=5)
    assert seeded("crew", "status", "CR-02", "inactive")[0] == 0
    status, report, _ = util(seeded, WEEK, "--include-inactive")
    assert status == 1  # inactive CR-02 has no shifts
    assert report["include_inactive"] is True
    assert member(report, "CR-02")["status"] == "inactive"
    assert report["rollup"]["active_count"] == 1
    assert report["rollup"]["inactive_count"] == 1


def test_named_inactive_member_is_assessed(seeded: Runner, db_path: Path) -> None:
    crew(seeded, "CR-02")
    weekday_shifts(seeded, db_path, crew_code="CR-02", days=5)
    assert seeded("crew", "status", "CR-02", "inactive")[0] == 0
    status, report, _ = util(seeded, WEEK, "--crew", "CR-02")
    assert status == 0
    assert member(report, "CR-02")["status"] == "inactive"
    assert member(report, "CR-02")["utilisation_pct"] == 100.0


def test_unknown_crew_is_not_found(seeded: Runner) -> None:
    status, payload, _ = seeded(
        "crew", "utilisation", "--from", WEEK[0], "--to", WEEK[1], "--crew", "CR-99"
    )
    assert status == 1
    assert payload["error"] == "crew_not_found"  # type: ignore[index]


def test_unknown_site_is_not_found(seeded: Runner) -> None:
    status, payload, _ = seeded(
        "crew", "utilisation", "--from", WEEK[0], "--to", WEEK[1], "--site", "SITE-99"
    )
    assert status == 1
    assert payload["error"] == "site_not_found"  # type: ignore[index]


@pytest.mark.parametrize(
    "extra,error",
    [
        (("--crew", "bad code!"), "bad_code"),
        (("--site", "bad code!"), "bad_code"),
        (("--standard-hours-per-week", "0"), "bad_standard_hours"),
        (("--standard-hours-per-week", "-5"), "bad_standard_hours"),
        (("--standard-hours-per-week", "60.01"), "bad_standard_hours"),
        (("--standard-hours-per-week", "nan"), "bad_utilisation"),
        (("--standard-hours-per-week", "inf"), "bad_utilisation"),
        (("--min-utilisation-pct", "-1"), "bad_utilisation_band"),
        (("--min-utilisation-pct", "90", "--max-utilisation-pct", "80"), "bad_utilisation_band"),
        (("--max-utilisation-pct", "1000.01"), "bad_utilisation_band"),
        (("--min-utilisation-pct", "nan"), "bad_utilisation"),
        (("--max-utilisation-pct", "inf"), "bad_utilisation"),
    ],
)
def test_bad_parameters_are_validation_errors(
    seeded: Runner, extra: tuple[str, ...], error: str
) -> None:
    status, payload, _ = seeded("crew", "utilisation", "--from", WEEK[0], "--to", WEEK[1], *extra)
    assert status == 2
    assert payload["error"] == error  # type: ignore[index]


@pytest.mark.parametrize(
    "window,error",
    [
        (("2026-03-08", "2026-03-02"), "bad_period"),
        (("2026-13-02", "2026-03-08"), "bad_date"),
        (("2026-03-02", "not-a-date"), "bad_date"),
        (("2026-03-02T00:00:00Z", "2026-03-08"), "bad_date"),
    ],
)
def test_bad_windows_are_validation_errors(
    seeded: Runner, window: tuple[str, str], error: str
) -> None:
    status, payload, _ = seeded("crew", "utilisation", "--from", window[0], "--to", window[1])
    assert status == 2
    assert payload["error"] == error  # type: ignore[index]


def test_same_day_window_is_allowed(seeded: Runner) -> None:
    status, report, _ = util(seeded, ("2026-03-02", "2026-03-02"))
    assert status == 0
    assert report["window_days"] == 1


def test_leap_day_window(seeded: Runner) -> None:
    crew(seeded)
    shift(seeded, "SH-LEAP", "2028-02-29T08:00:00Z", "2028-02-29T16:00:00Z")
    _, report, _ = util(seeded, ("2028-02-28", "2028-03-01"), "--min-utilisation-pct", "0")
    assert report["window_days"] == 3
    assert member(report)["rostered_hours"] == 8.0
    assert member(report)["rostered_days"] == 1


def test_year_boundary_window(seeded: Runner) -> None:
    crew(seeded)
    shift(seeded, "SH-NY", "2026-12-31T20:00:00Z", "2027-01-01T04:00:00Z")
    _, report, _ = util(seeded, ("2026-12-31", "2027-01-01"), "--min-utilisation-pct", "0")
    assert report["window_days"] == 2
    assert member(report)["rostered_hours"] == 8.0
    assert member(report)["rostered_days"] == 2


def test_window_ending_at_date_max(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    insert_shift(db_path, "SH-LAST", "9999-12-31T08:00:00Z", "9999-12-31T16:00:00Z")
    status, report, _ = util(
        seeded,
        ("9999-12-31", "9999-12-31"),
        "--min-utilisation-pct",
        "0",
        "--max-utilisation-pct",
        "1000",
    )
    assert status == 0
    assert member(report)["rostered_hours"] == 8.0


def test_window_starting_at_date_min(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    insert_shift(db_path, "SH-FIRST", "0001-01-01T08:00:00Z", "0001-01-01T16:00:00Z")
    status, report, _ = util(
        seeded,
        ("0001-01-01", "0001-01-01"),
        "--min-utilisation-pct",
        "0",
        "--max-utilisation-pct",
        "1000",
    )
    assert status == 0
    assert member(report)["rostered_hours"] == 8.0


def test_overlapping_shifts_are_merged_for_crew(seeded: Runner, db_path: Path) -> None:
    # Imported overlap: 08-16 and 12-20 roster 12 person-hours, not 16.
    crew(seeded)
    insert_shift(db_path, "SH-A", "2026-03-02T08:00:00Z", "2026-03-02T16:00:00Z")
    insert_shift(db_path, "SH-B", "2026-03-02T12:00:00Z", "2026-03-02T20:00:00Z")
    _, report, _ = util(seeded, WEEK, "--min-utilisation-pct", "0")
    item = member(report)
    assert item["rostered_hours"] == 12.0
    assert item["raw_rostered_seconds"] == 16 * HOUR
    assert item["overlap_seconds"] == 4 * HOUR
    assert item["overtime_seconds"] == 4 * HOUR
    assert "overlapping_shifts" in item["flags"]
    assert report["rollup"]["rostered_hours"] == 12.0
    assert report["rollup"]["raw_rostered_seconds"] == 16 * HOUR
    assert report["rollup"]["overlap_seconds"] == 4 * HOUR
    # Site hours stay raw: the site really had both shifts.
    assert site_row(report)["rostered_hours"] == 16.0


def test_overlap_across_sites_travel_stays_raw(seeded: Runner, db_path: Path) -> None:
    add_site(seeded)
    crew(seeded)
    insert_shift(db_path, "SH-A", "2026-03-02T08:00:00Z", "2026-03-02T16:00:00Z")
    insert_shift(
        db_path,
        "SH-B",
        "2026-03-02T08:00:00Z",
        "2026-03-02T16:00:00Z",
        site="SITE-02",
    )
    _, report, _ = util(seeded, WEEK, "--min-utilisation-pct", "0")
    item = member(report)
    assert item["rostered_hours"] == 8.0  # one person, merged
    assert item["travel_hours"] == 8.0  # away shift counted raw
    assert item["travel_share_pct"] == 50.0  # of raw rostered
    assert item["site_switches"] == 1
    assert site_row(report, "SITE-01")["share_of_rostered_pct"] == 50.0
    assert site_row(report, "SITE-02")["share_of_rostered_pct"] == 50.0


def test_completed_overlap_merges_worked(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    insert_shift(
        db_path,
        "SH-A",
        "2026-03-02T08:00:00Z",
        "2026-03-02T16:00:00Z",
        status="completed",
    )
    insert_shift(
        db_path,
        "SH-B",
        "2026-03-02T12:00:00Z",
        "2026-03-02T20:00:00Z",
        status="completed",
    )
    _, report, _ = util(seeded, WEEK, "--min-utilisation-pct", "0")
    item = member(report)
    assert item["worked_hours"] == 12.0
    assert item["fulfilment_pct"] == 100.0
    assert item["worked_overtime_seconds"] == 4 * HOUR


def test_long_imported_interval_overtime_and_days(seeded: Runner, db_path: Path) -> None:
    # A 10-day imported interval: every day is 24h, so 16h overtime
    # a day, counted arithmetically rather than by looping days.
    crew(seeded)
    insert_shift(db_path, "SH-LONG", "2026-03-02T00:00:00Z", "2026-03-12T00:00:00Z")
    _, report, _ = util(
        seeded,
        ("2026-03-02", "2026-03-11"),
        "--min-utilisation-pct",
        "0",
        "--max-utilisation-pct",
        "1000",
    )
    item = member(report)
    assert item["rostered_hours"] == 240.0
    assert item["overtime_seconds"] == 160 * HOUR
    assert item["rostered_days"] == 10
    assert item["longest_rostered_streak_days"] == 10
    assert item["idle_days"] == 0


def test_multi_crew_rollup(seeded: Runner, db_path: Path) -> None:
    crew(seeded, "CR-01")
    crew(seeded, "CR-02")
    crew(seeded, "CR-03")
    weekday_shifts(seeded, db_path, crew_code="CR-01", days=5, completed=5)
    weekday_shifts(seeded, db_path, crew_code="CR-02", days=2)  # 16h, below
    weekday_shifts(seeded, db_path, crew_code="CR-03", days=5, hours=12)  # above
    status, report, _ = util(seeded)
    assert status == 1
    assert [item["crew"] for item in report["crew"]] == ["CR-01", "CR-02", "CR-03"]
    rollup = report["rollup"]
    assert rollup["crew_count"] == 3
    assert rollup["rostered_hours"] == 116.0
    assert rollup["worked_hours"] == 40.0
    assert rollup["capacity_hours"] == 120.0
    assert rollup["utilisation_pct"] == 96.67
    assert rollup["members_within_band"] == 1
    assert rollup["members_below_band"] == 1
    assert rollup["members_above_band"] == 1
    assert rollup["below_band_crew"] == ["CR-02"]
    assert rollup["above_band_crew"] == ["CR-03"]
    assert rollup["outside_band_crew"] == ["CR-02", "CR-03"]
    assert rollup["busiest_crew"] == {"crew": "CR-03", "rostered_hours": 60.0}
    assert rollup["shift_count"] == 12
    assert site_row(report)["crew_count"] == 3


def test_site_rollup_shares_and_fulfilment(seeded: Runner, db_path: Path) -> None:
    add_site(seeded)
    crew(seeded, "CR-01", home="SITE-01")
    crew(seeded, "CR-02", home="SITE-02")
    weekday_shifts(seeded, db_path, crew_code="CR-01", days=3, completed=3, prefix="A")
    weekday_shifts(
        seeded,
        db_path,
        crew_code="CR-02",
        site="SITE-02",
        days=2,
        completed=1,
        prefix="B",
    )
    _, report, _ = util(seeded, WEEK, "--min-utilisation-pct", "0")
    first, second = site_row(report, "SITE-01"), site_row(report, "SITE-02")
    assert first["rostered_hours"] == 24.0
    assert first["worked_hours"] == 24.0
    assert first["fulfilment_pct"] == 100.0
    assert first["share_of_rostered_pct"] == 60.0
    assert second["rostered_hours"] == 16.0
    assert second["worked_hours"] == 8.0
    assert second["fulfilment_pct"] == 50.0
    assert second["share_of_rostered_pct"] == 40.0
    assert second["completed_shifts"] == 1
    assert report["rollup"]["site_count"] == 2


def test_duty_rollup(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    # Electrical duty needs a certificate valid on the shift date.
    status, payload, _ = seeded(
        "cert",
        "add",
        "CERT-01",
        "--crew",
        "CR-01",
        "--kind",
        "electrical",
        "--issued-on",
        "2026-01-01",
        "--expires-on",
        "2027-01-01",
    )
    assert status == 0, payload
    weekday_shifts(seeded, db_path, days=3, prefix="OPS")
    for index in range(2):
        day = date(2026, 3, 5) + timedelta(days=index)
        shift(
            seeded,
            f"ELEC-{index}",
            f"{day.isoformat()}T08:00:00Z",
            f"{day.isoformat()}T18:00:00Z",
            duty="electrical",
        )
    set_status(db_path, "ELEC-0", "completed")
    _, report, _ = util(seeded)
    assert [row["duty"] for row in report["duties"]] == ["electrical", "operations"]
    electrical = duty_row(report, "electrical")
    assert electrical["shifts"] == 2
    assert electrical["rostered_hours"] == 20.0
    assert electrical["worked_hours"] == 10.0
    assert electrical["shift_overtime_seconds"] == 4 * HOUR
    assert electrical["share_of_rostered_pct"] == 45.45
    operations = duty_row(report)
    assert operations["rostered_hours"] == 24.0
    assert member(report)["duties"] == ["electrical", "operations"]
    assert member(report)["overtime_seconds"] == 4 * HOUR


def test_text_output(seeded: Runner, db_path: Path) -> None:
    crew(seeded, "CR-01")
    crew(seeded, "CR-02")
    weekday_shifts(seeded, db_path, crew_code="CR-01", days=5, completed=5)
    status, _, text = util(seeded, WEEK, as_json=False)
    assert status == 1
    assert "crew utilisation 2026-03-02..2026-03-08" in text
    assert "OUTSIDE band" in text
    assert "CR-01" in text
    assert "100.0% (within)" in text
    assert "CR-02" in text
    assert "below_band" in text
    assert "site SITE-01:" in text
    assert "outside band: CR-02" in text


def test_text_output_within_band(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    weekday_shifts(seeded, db_path, days=5, completed=5)
    status, _, text = util(seeded, WEEK, as_json=False)
    assert status == 0
    assert "within band" in text
    assert "outside band:" not in text


def test_report_is_read_only(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    weekday_shifts(seeded, db_path, days=5, completed=2)
    first = util(seeded)
    second = util(seeded)
    assert first == second
    status, payload, _ = seeded("shift", "list", "--crew", "CR-01")
    assert status == 0
    assert payload["count"] == 5  # type: ignore[index]
    with sqlite3.connect(db_path) as conn:
        shifts = conn.execute("SELECT COUNT(*) FROM shifts").fetchone()[0]
        audits = conn.execute(
            "SELECT COUNT(*) FROM audit_log WHERE action LIKE '%utilisation%'"
        ).fetchone()[0]
    assert shifts == 5
    assert audits == 0


def test_utilisation_is_not_a_mutating_command() -> None:
    assert ("crew", "utilisation") not in MUTATING
    assert ("crew", "compliance") not in MUTATING


def test_percentages_round_to_two_places(seeded: Runner) -> None:
    crew(seeded)
    shift(seeded, "SH-1", "2026-03-02T08:00:00Z", "2026-03-02T09:00:00Z")
    _, report, _ = util(seeded, WEEK, "--min-utilisation-pct", "0")
    item = member(report)
    assert item["utilisation_pct"] == 2.5
    assert item["rostered_hours"] == 1.0
    shift(seeded, "SH-2", "2026-03-03T08:00:00Z", "2026-03-03T08:20:00Z")
    _, report, _ = util(seeded, WEEK, "--min-utilisation-pct", "0")
    assert member(report)["rostered_hours"] == 1.33
    assert member(report)["utilisation_pct"] == 3.33


def test_sub_hour_shifts_count_seconds(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    insert_shift(db_path, "SH-1", "2026-03-02T08:00:00Z", "2026-03-02T08:00:30Z")
    _, report, _ = util(seeded, WEEK, "--min-utilisation-pct", "0")
    item = member(report)
    assert item["rostered_seconds"] == 30
    assert item["rostered_hours"] == 0.01


@pytest.mark.parametrize("hours", [0, 4, 8, 12, 16, 19, 20, 24, 32, 40, 44, 45, 48, 60])
def test_generated_hours_sweep_band(seeded: Runner, db_path: Path, hours: int) -> None:
    """One imported interval of ``hours`` in the week: utilisation is
    hours/40 and the band verdict and exit code follow exactly."""
    crew(seeded)
    if hours:
        end_day = date(2026, 3, 2) + timedelta(days=hours // 24)
        insert_shift(
            db_path,
            "SH-SWEEP",
            "2026-03-02T00:00:00Z",
            f"{end_day.isoformat()}T{hours % 24:02d}:00:00Z",
        )
    status, report, _ = util(seeded)
    item = member(report)
    expected_pct = round(hours * 100 / 40, 2)
    assert item["rostered_hours"] == float(hours)
    assert item["utilisation_pct"] == expected_pct
    expected_band = "below" if expected_pct < 50 else "above" if expected_pct > 110 else "within"
    assert item["band"] == expected_band
    assert item["within_band"] is (expected_band == "within")
    assert status == (0 if expected_band == "within" else 1)
    assert report["within_band"] is (expected_band == "within")


@pytest.mark.parametrize("days", [1, 2, 3, 5, 7, 10, 14, 28, 30, 90, 365])
def test_generated_window_length_capacity(seeded: Runner, days: int) -> None:
    crew(seeded)
    last = date(2026, 1, 1) + timedelta(days=days - 1)
    _, report, _ = util(
        seeded,
        ("2026-01-01", last.isoformat()),
        "--min-utilisation-pct",
        "0",
    )
    assert report["window_days"] == days
    assert report["capacity_seconds_per_crew"] == round(40 * HOUR * days / 7)
    assert member(report)["idle_days"] == days
    assert member(report)["longest_idle_streak_days"] == days


@pytest.mark.parametrize("standard", [10.0, 20.0, 32.0, 37.5, 40.0, 45.0, 60.0])
def test_generated_standard_week_sweep(seeded: Runner, db_path: Path, standard: float) -> None:
    crew(seeded)
    weekday_shifts(seeded, db_path, days=5, hours=8)  # 40h rostered
    _, report, _ = util(
        seeded,
        WEEK,
        "--standard-hours-per-week",
        str(standard),
        "--min-utilisation-pct",
        "0",
        "--max-utilisation-pct",
        "1000",
    )
    assert report["capacity_hours_per_crew"] == standard
    assert report["standard_day_hours"] == round(standard / 5, 2)
    assert member(report)["utilisation_pct"] == round(40 * 100 / standard, 2)
    expected_overtime = round(5 * max(0.0, 8 - standard / 5) * HOUR)
    assert member(report)["overtime_seconds"] == expected_overtime


@pytest.mark.parametrize(
    "min_pct,max_pct",
    [(0.0, 1000.0), (50.0, 110.0), (100.0, 100.0), (99.99, 100.01), (100.01, 200.0)],
)
def test_generated_band_sweep(
    seeded: Runner, db_path: Path, min_pct: float, max_pct: float
) -> None:
    crew(seeded)
    weekday_shifts(seeded, db_path, days=5, hours=8)  # exactly 100%
    status, report, _ = util(
        seeded,
        WEEK,
        "--min-utilisation-pct",
        str(min_pct),
        "--max-utilisation-pct",
        str(max_pct),
    )
    within = min_pct <= 100.0 <= max_pct
    assert member(report)["within_band"] is within
    assert status == (0 if within else 1)


@pytest.mark.parametrize("seed", range(12))
def test_generated_fleet_scenarios(seeded: Runner, db_path: Path, seed: int) -> None:
    """Seeded fleets: each member gets non-overlapping shifts on
    distinct days at a home or away site, in mixed states.  Expected
    figures are recomputed here from the generated plan, independent
    of the report's own arithmetic."""
    rng = random.Random(20260302 + seed)
    add_site(seeded)
    homes = {}
    expected: dict[str, dict[str, int]] = {}
    for index in range(rng.randint(1, 4)):
        code = f"CR-{index:02d}"
        home = rng.choice(["SITE-01", "SITE-02", None])
        homes[code] = home
        crew(seeded, code, home=home)
        totals = {
            "rostered": 0,
            "worked": 0,
            "cancelled": 0,
            "travel": 0,
            "shifts": 0,
            "completed": 0,
            "cancelled_shifts": 0,
            "overtime": 0,
        }
        days = rng.sample(range(7), rng.randint(0, 6))
        for day_index in sorted(days):
            hours = rng.choice([4, 6, 8, 8, 10, 12])
            site = rng.choice(["SITE-01", "SITE-02"])
            state = rng.choice(["scheduled", "completed", "completed", "cancelled"])
            day = date(2026, 3, 2) + timedelta(days=day_index)
            insert_shift(
                db_path,
                f"SH-{seed}-{index}-{day_index}",
                f"{day.isoformat()}T06:00:00Z",
                f"{day.isoformat()}T{6 + hours:02d}:00:00Z",
                crew_code=code,
                site=site,
                status=state,
            )
            if state == "cancelled":
                totals["cancelled"] += hours * HOUR
                totals["cancelled_shifts"] += 1
                continue
            totals["rostered"] += hours * HOUR
            totals["shifts"] += 1
            totals["overtime"] += max(0, hours - 8) * HOUR
            if state == "completed":
                totals["worked"] += hours * HOUR
                totals["completed"] += 1
            if home is not None and site != home:
                totals["travel"] += hours * HOUR
        expected[code] = totals
    status, report, _ = util(seeded)
    assert [item["crew"] for item in report["crew"]] == sorted(expected)
    outside = []
    for code, totals in expected.items():
        item = member(report, code)
        assert item["rostered_seconds"] == totals["rostered"], code
        assert item["worked_seconds"] == totals["worked"], code
        assert item["cancelled_seconds"] == totals["cancelled"], code
        assert item["travel_seconds"] == totals["travel"], code
        assert item["shifts"] == totals["shifts"], code
        assert item["completed_shifts"] == totals["completed"], code
        assert item["cancelled_shifts"] == totals["cancelled_shifts"], code
        assert item["overtime_seconds"] == totals["overtime"], code
        assert item["overlap_seconds"] == 0, code
        pct = round(totals["rostered"] * 100 / (40 * HOUR), 2)
        assert item["utilisation_pct"] == pct, code
        band = "below" if pct < 50 else "above" if pct > 110 else "within"
        assert item["band"] == band, code
        if band != "within":
            outside.append(code)
        if totals["rostered"]:
            assert item["fulfilment_pct"] == round(
                totals["worked"] * 100 / totals["rostered"], 2
            ), code
            assert item["travel_share_pct"] == round(
                totals["travel"] * 100 / totals["rostered"], 2
            ), code
    rollup = report["rollup"]
    assert rollup["rostered_seconds"] == sum(t["rostered"] for t in expected.values())
    assert rollup["worked_seconds"] == sum(t["worked"] for t in expected.values())
    assert rollup["travel_seconds"] == sum(t["travel"] for t in expected.values())
    assert rollup["overtime_seconds"] == sum(t["overtime"] for t in expected.values())
    assert rollup["capacity_seconds"] == 40 * HOUR * len(expected)
    assert rollup["outside_band_crew"] == sorted(outside)
    assert status == (1 if outside else 0)
    # Site rollup is raw, and with no overlaps it reconciles exactly.
    assert sum(row["rostered_seconds"] for row in report["sites"]) == rollup["rostered_seconds"]
    assert sum(row["worked_seconds"] for row in report["sites"]) == rollup["worked_seconds"]
    assert sum(row["rostered_seconds"] for row in report["duties"]) == rollup["rostered_seconds"]


@pytest.mark.parametrize("seed", range(6))
def test_generated_site_filter_scenarios(seeded: Runner, db_path: Path, seed: int) -> None:
    """Seeded site-filtered reports reconcile with the unfiltered
    report's site row, and assessed crew are home-or-rostered."""
    rng = random.Random(777 + seed)
    add_site(seeded)
    for index in range(3):
        code = f"CR-{index:02d}"
        crew(seeded, code, home=rng.choice(["SITE-01", "SITE-02"]))
        for day_index in rng.sample(range(7), rng.randint(0, 5)):
            day = date(2026, 3, 2) + timedelta(days=day_index)
            insert_shift(
                db_path,
                f"SH-{seed}-{index}-{day_index}",
                f"{day.isoformat()}T08:00:00Z",
                f"{day.isoformat()}T16:00:00Z",
                crew_code=code,
                site=rng.choice(["SITE-01", "SITE-02"]),
                status=rng.choice(["scheduled", "completed"]),
            )
    _, full, _ = util(seeded, WEEK, "--min-utilisation-pct", "0")
    for site in ("SITE-01", "SITE-02"):
        _, filtered, _ = util(seeded, WEEK, "--site", site, "--min-utilisation-pct", "0")
        expected_rostered = sum(
            row["rostered_seconds"] for row in full["sites"] if row["site"] == site
        )
        assert filtered["rollup"]["rostered_seconds"] == expected_rostered
        for item in filtered["crew"]:
            assert item["home_site"] == site or site in item["sites"] or not item["shifts"]
        for item in full["crew"]:
            if item["home_site"] != site and site not in item["sites"]:
                assert item["crew"] not in [m["crew"] for m in filtered["crew"]]


def test_generated_gap_arithmetic(seeded: Runner, db_path: Path) -> None:
    """Shifts on generated day subsets: gaps, idle and streaks are
    recomputed from the day set."""
    rng = random.Random(42)
    crew(seeded)
    days = sorted(rng.sample(range(14), 6))
    for index, day_index in enumerate(days):
        day = date(2026, 3, 2) + timedelta(days=day_index)
        insert_shift(
            db_path,
            f"SH-G{index}",
            f"{day.isoformat()}T08:00:00Z",
            f"{day.isoformat()}T16:00:00Z",
        )
    _, report, _ = util(seeded, ("2026-03-02", "2026-03-15"), "--min-utilisation-pct", "0")
    item = member(report)
    assert item["rostered_days"] == len(days)
    assert item["idle_days"] == 14 - len(days)
    assert item["gap_count"] == len(days) - 1
    expected_gaps = [((b - a) * 24 - 8) * HOUR for a, b in pairwise(days)]
    assert [gap["gap_seconds"] for gap in item["idle_gaps"]] == expected_gaps
    assert item["idle_gap_seconds"] == sum(max(0, gap - 11 * HOUR) for gap in expected_gaps)
    assert item["longest_gap_seconds"] == max(expected_gaps)
    streak = longest = 1
    for a, b in pairwise(days):
        streak = streak + 1 if b == a + 1 else 1
        longest = max(longest, streak)
    assert item["longest_rostered_streak_days"] == longest


def test_consecutive_days_streak_and_weekend_idle(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    weekday_shifts(seeded, db_path, days=5)
    for index in range(5):
        day = date(2026, 3, 9) + timedelta(days=index)
        shift(
            seeded,
            f"SH-W2-{index}",
            f"{day.isoformat()}T08:00:00Z",
            f"{day.isoformat()}T16:00:00Z",
        )
    _, report, _ = util(seeded, ("2026-03-02", "2026-03-15"))
    item = member(report)
    assert item["longest_rostered_streak_days"] == 5
    assert item["longest_idle_streak_days"] == 2
    assert item["gaps_over_24h"] == 1  # the weekend gap only
    assert item["longest_gap_hours"] == 64.0


def test_shift_ending_at_midnight_counts_previous_day(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    insert_shift(db_path, "SH-M", "2026-03-02T16:00:00Z", "2026-03-03T00:00:00Z")
    _, report, _ = util(seeded, WEEK, "--min-utilisation-pct", "0")
    item = member(report)
    assert item["rostered_days"] == 1
    assert item["rostered_hours"] == 8.0
    assert item["overtime_seconds"] == 0


def test_shift_starting_at_window_midnight(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    insert_shift(db_path, "SH-M", "2026-03-02T00:00:00Z", "2026-03-02T08:00:00Z")
    insert_shift(db_path, "SH-E", "2026-03-09T00:00:00Z", "2026-03-09T08:00:00Z")
    _, report, _ = util(seeded, WEEK, "--min-utilisation-pct", "0")
    item = member(report)
    assert item["shifts"] == 1  # the 03-09 shift starts at window end
    assert item["rostered_hours"] == 8.0


def test_roles_are_carried_through(seeded: Runner, db_path: Path) -> None:
    for index, role in enumerate(["operator", "electrician", "technician", "supervisor"]):
        crew(seeded, f"CR-{index}", role=role)
        weekday_shifts(seeded, db_path, crew_code=f"CR-{index}", days=5)
    status, report, _ = util(seeded)
    assert status == 0
    assert [item["role"] for item in report["crew"]] == [
        "operator",
        "electrician",
        "technician",
        "supervisor",
    ]
    assert report["rollup"]["utilisation_pct"] == 100.0


def test_help_lists_utilisation(run: Runner) -> None:
    with pytest.raises(SystemExit):
        run("crew", "--help")


@pytest.mark.parametrize("completed", range(6))
def test_generated_fulfilment_sweep(seeded: Runner, db_path: Path, completed: int) -> None:
    crew(seeded)
    weekday_shifts(seeded, db_path, days=5, completed=completed)
    status, report, _ = util(seeded)
    item = member(report)
    assert status == 0  # rostered is in band regardless of completion
    assert item["worked_hours"] == completed * 8.0
    assert item["pending_hours"] == (5 - completed) * 8.0
    assert item["fulfilment_pct"] == completed * 20.0
    assert item["worked_utilisation_pct"] == completed * 20.0
    assert ("low_fulfilment" in item["flags"]) is (completed < 4)


@pytest.mark.parametrize("away_days", range(6))
def test_generated_travel_sweep(seeded: Runner, db_path: Path, away_days: int) -> None:
    add_site(seeded)
    crew(seeded)
    for index in range(5):
        day = date(2026, 3, 2) + timedelta(days=index)
        shift(
            seeded,
            f"SH-T{index}",
            f"{day.isoformat()}T08:00:00Z",
            f"{day.isoformat()}T16:00:00Z",
            site="SITE-02" if index < away_days else "SITE-01",
        )
    _, report, _ = util(seeded)
    item = member(report)
    assert item["travel_hours"] == away_days * 8.0
    assert item["home_seconds"] == (5 - away_days) * 8 * HOUR
    assert item["travel_share_pct"] == away_days * 20.0
    assert ("high_travel" in item["flags"]) is (away_days * 20 >= 50)
    assert item["site_switches"] == (1 if 0 < away_days < 5 else 0)
    assert report["rollup"]["travel_share_pct"] == away_days * 20.0


@pytest.mark.parametrize("cancelled", range(6))
def test_generated_cancellation_sweep(seeded: Runner, db_path: Path, cancelled: int) -> None:
    crew(seeded)
    weekday_shifts(seeded, db_path, days=5, completed=5 - cancelled)
    for index in range(5 - cancelled, 5):
        set_status(db_path, f"SH-CR-01-{index}", "cancelled")
    _, report, _ = util(seeded, WEEK, "--min-utilisation-pct", "0")
    item = member(report)
    assert item["cancelled_shifts"] == cancelled
    assert item["cancelled_hours"] == cancelled * 8.0
    assert item["rostered_hours"] == (5 - cancelled) * 8.0
    assert item["cancellation_share_pct"] == cancelled * 20.0
    assert item["fulfilment_pct"] == (100.0 if cancelled < 5 else None)
    assert ("cancellations" in item["flags"]) is bool(cancelled)


@pytest.mark.parametrize("hours", [1, 2, 4, 6, 8, 9, 10, 12])
def test_generated_daily_overtime_sweep(seeded: Runner, db_path: Path, hours: int) -> None:
    crew(seeded)
    weekday_shifts(seeded, db_path, days=5, hours=hours)
    _, report, _ = util(seeded, WEEK, "--min-utilisation-pct", "0", "--max-utilisation-pct", "1000")
    item = member(report)
    assert item["rostered_hours"] == hours * 5.0
    assert item["overtime_seconds"] == 5 * max(0, hours - 8) * HOUR
    assert item["long_shifts"] == (5 if hours > 8 else 0)
    assert item["over_capacity_seconds"] == max(0, hours * 5 - 40) * HOUR


@pytest.mark.parametrize(
    "duty,kind",
    [
        ("electrical", "electrical"),
        ("height_work", "working_at_height"),
        ("battery_work", "battery"),
    ],
)
def test_certified_duties_roll_up(seeded: Runner, db_path: Path, duty: str, kind: str) -> None:
    crew(seeded)
    status, payload, _ = seeded(
        "cert",
        "add",
        "CERT-01",
        "--crew",
        "CR-01",
        "--kind",
        kind,
        "--issued-on",
        "2026-01-01",
        "--expires-on",
        "2027-01-01",
    )
    assert status == 0, payload
    for index in range(5):
        day = date(2026, 3, 2) + timedelta(days=index)
        shift(
            seeded,
            f"SH-D{index}",
            f"{day.isoformat()}T08:00:00Z",
            f"{day.isoformat()}T16:00:00Z",
            duty=duty,
        )
    status, report, _ = util(seeded)
    assert status == 0
    assert duty_row(report, duty)["rostered_hours"] == 40.0
    assert member(report)["duties"] == [duty]


def test_all_flags_together(seeded: Runner, db_path: Path) -> None:
    # Away, long, partly cancelled, overlapping, sparse: every flag
    # that can co-occur with an above-band verdict.
    add_site(seeded)
    crew(seeded, home=None)
    insert_shift(
        db_path,
        "SH-1",
        "2026-03-02T00:00:00Z",
        "2026-03-04T00:00:00Z",
        site="SITE-02",
        status="completed",
    )
    insert_shift(
        db_path,
        "SH-2",
        "2026-03-03T00:00:00Z",
        "2026-03-05T00:00:00Z",
        site="SITE-02",
    )
    insert_shift(
        db_path,
        "SH-3",
        "2026-03-08T08:00:00Z",
        "2026-03-08T16:00:00Z",
        status="cancelled",
    )
    status, report, _ = util(seeded)
    assert status == 1
    item = member(report)
    assert item["band"] == "above"  # 72 merged hours against 40 capacity
    for flag in (
        "above_band",
        "overtime",
        "unknown_home_site",
        "cancellations",
        "overlapping_shifts",
        "low_fulfilment",
    ):
        assert flag in item["flags"], flag


def test_busiest_tie_picks_first_member(seeded: Runner, db_path: Path) -> None:
    crew(seeded, "CR-01")
    crew(seeded, "CR-02")
    weekday_shifts(seeded, db_path, crew_code="CR-01", days=5)
    weekday_shifts(seeded, db_path, crew_code="CR-02", days=5)
    _, report, _ = util(seeded)
    assert report["rollup"]["busiest_crew"] == {
        "crew": "CR-01",
        "rostered_hours": 40.0,
    }


def test_outside_band_lists_are_sorted(seeded: Runner, db_path: Path) -> None:
    for code in ("CR-09", "CR-01", "CR-05"):
        crew(seeded, code)
    weekday_shifts(seeded, db_path, crew_code="CR-05", days=5, hours=12)
    _, report, _ = util(seeded)
    assert report["rollup"]["below_band_crew"] == ["CR-01", "CR-09"]
    assert report["rollup"]["above_band_crew"] == ["CR-05"]
    assert report["rollup"]["outside_band_crew"] == ["CR-01", "CR-05", "CR-09"]


def test_capacity_scales_with_crew_count(seeded: Runner, db_path: Path) -> None:
    for index in range(4):
        crew(seeded, f"CR-{index}")
        weekday_shifts(seeded, db_path, crew_code=f"CR-{index}", days=5)
    _, report, _ = util(seeded)
    assert report["rollup"]["capacity_hours"] == 160.0
    assert report["rollup"]["rostered_hours"] == 160.0
    assert report["rollup"]["utilisation_pct"] == 100.0
    assert report["rollup"]["members_within_band"] == 4


def test_worked_travel_and_home_split(seeded: Runner, db_path: Path) -> None:
    add_site(seeded)
    crew(seeded)
    weekday_shifts(seeded, db_path, days=2, completed=2, prefix="HOME")
    for index in range(3):
        day = date(2026, 3, 4) + timedelta(days=index)
        code = f"AWAY-{index}"
        shift(
            seeded,
            code,
            f"{day.isoformat()}T08:00:00Z",
            f"{day.isoformat()}T16:00:00Z",
            site="SITE-02",
        )
        if index < 1:
            set_status(db_path, code, "completed")
    _, report, _ = util(seeded)
    item = member(report)
    assert item["worked_hours"] == 24.0
    assert item["worked_travel_seconds"] == 8 * HOUR
    assert site_row(report, "SITE-02")["worked_hours"] == 8.0
    assert site_row(report, "SITE-01")["worked_hours"] == 16.0
