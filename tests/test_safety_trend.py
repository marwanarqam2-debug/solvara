"""Safety incident trend report: direction, ageing, honest rates.

Everything goes through the CLI entry point. The one exception is
completed shifts, which no CLI transition records, so they are
placed with direct database writes -- exactly the rows a read-only
audit must still measure honestly.
"""

from __future__ import annotations

import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path

import pytest

from solvara.cli_mutating import MUTATING
from tests.conftest import Runner

KINDS = ("injury", "near_miss", "equipment", "environmental", "security")
SEVERITIES = ("minor", "major", "critical")
STATUSES = ("reported", "investigating", "actions_pending", "closed")
ACTION_STATUSES = ("open", "done", "verified", "cancelled")
WINDOW = ("2026-01-01", "2026-03-31")


def trend(
    run: Runner,
    window: tuple[str, str] = WINDOW,
    *extra: str,
    as_json: bool = True,
) -> tuple[int, dict, str]:  # type: ignore[type-arg]
    status, payload, text = run(
        "incident", "trend", "--from", window[0], "--to", window[1], *extra, as_json=as_json
    )
    report = payload["trend"] if isinstance(payload, dict) and "trend" in payload else {}
    return status, report, text


def add_site(run: Runner, code: str = "SITE-02") -> None:
    status, payload, _ = run(
        "site", "add", code, "--name", code, "--kind", "solar", "--grid-limit-kw", "500"
    )
    assert status == 0, payload


def incident(
    run: Runner,
    code: str,
    *,
    site: str = "SITE-01",
    kind: str = "near_miss",
    severity: str = "minor",
    occurred: str = "2026-02-10T09:00:00Z",
    actor: str = "ops.lead",
) -> None:
    status, payload, _ = run(
        "incident",
        "report",
        code,
        "--site",
        site,
        "--kind",
        kind,
        "--severity",
        severity,
        "--occurred-at",
        occurred,
        "--description",
        f"Event {code}",
        actor=actor,
    )
    assert status == 0, payload


def action(
    run: Runner,
    code: str,
    incident_code: str,
    *,
    due: str = "2026-04-15",
    owner: str = "tech.a",
) -> None:
    status, payload, _ = run(
        "action",
        "add",
        code,
        "--incident",
        incident_code,
        "--title",
        f"Fix {code}",
        "--owner",
        owner,
        "--due-on",
        due,
    )
    assert status == 0, payload


def crew(run: Runner, code: str = "CR-01") -> None:
    status, payload, _ = run(
        "crew",
        "add",
        code,
        "--name",
        f"Crew {code}",
        "--role",
        "operator",
        "--home-site",
        "SITE-01",
    )
    assert status == 0, payload


def insert_shift(
    db_path: Path,
    code: str,
    starts: str,
    ends: str,
    *,
    crew_code: str = "CR-01",
    site: str = "SITE-01",
    status: str = "completed",
) -> None:
    with sqlite3.connect(db_path) as conn:
        crew_id = conn.execute(
            "SELECT id FROM crew_members WHERE code = ?", (crew_code,)
        ).fetchone()[0]
        site_id = conn.execute("SELECT id FROM sites WHERE code = ?", (site,)).fetchone()[0]
        conn.execute(
            "INSERT INTO shifts (code, crew_id, site_id, duty, starts_at, ends_at,"
            " status, created_at) VALUES (?, ?, ?, 'operations', ?, ?, ?,"
            " '2026-01-01T00:00:00Z')",
            (code, crew_id, site_id, starts, ends, status),
        )


def month_row(report: dict, month: str) -> dict:  # type: ignore[type-arg]
    return next(row for row in report["by_month"] if row["month"] == month)


def site_row(report: dict, site: str) -> dict:  # type: ignore[type-arg]
    return next(row for row in report["by_site"] if row["site"] == site)


def close_incident(run: Runner, code: str) -> None:
    """Drive a minor incident to closed through the real lifecycle."""
    for argv in (
        ("incident", "investigate", code),
        ("incident", "root-cause", code, "--root-cause", "Cause"),
        ("incident", "close", code),
    ):
        status, payload, _ = run(*argv, actor="safety.lead")
        assert status == 0, payload


# -- window shape -----------------------------------------------------


def test_empty_window_is_zero_filled(seeded: Runner) -> None:
    status, report, _ = trend(seeded)
    assert status == 0
    assert report["from"] == "2026-01-01"
    assert report["to"] == "2026-03-31"
    assert report["site"] is None
    assert report["window_days"] == 90
    assert report["total"] == 0
    assert report["near_miss"] == 0
    assert report["injury"] == 0
    assert report["open"] == 0
    assert report["closed"] == 0
    assert report["by_kind"] == {kind: 0 for kind in KINDS}
    assert report["by_severity"] == {severity: 0 for severity in SEVERITIES}
    assert report["by_status"] == {status_: 0 for status_ in STATUSES}
    assert [row["month"] for row in report["by_month"]] == [
        "2026-01",
        "2026-02",
        "2026-03",
    ]
    assert all(row["total"] == 0 for row in report["by_month"])
    assert report["by_site"] == []
    assert report["worked_seconds"] == 0
    assert report["worked_hours"] == "0.00"
    assert report["rate_per_100k_hours"] is None
    assert report["injury_rate_per_100k_hours"] is None
    assert report["near_miss_rate_per_100k_hours"] is None
    assert report["cohort_actions"] == {
        "total": 0,
        "by_status": {status_: 0 for status_ in ACTION_STATUSES},
        "settled": 0,
        "settled_bp": None,
    }
    ageing = report["open_action_ageing"]
    assert ageing["as_of"] == "2026-03-31"
    assert ageing["open"] == 0
    assert ageing["overdue"] == 0
    assert ageing["buckets"] == {
        "current": 0,
        "1_7": 0,
        "8_30": 0,
        "31_90": 0,
        "over_90": 0,
    }
    assert ageing["mean_days_overdue"] is None
    assert ageing["max_days_overdue"] is None
    assert ageing["overdue_actions"] == []
    assert report["overdue_action_count"] == 0
    assert report["has_overdue_actions"] is False


def test_site_filter_on_quiet_site_still_reports_the_site(seeded: Runner) -> None:
    add_site(seeded)
    incident(seeded, "INC-01")
    status, report, _ = trend(seeded, WINDOW, "--site", "SITE-02")
    assert status == 0
    assert report["site"] == "SITE-02"
    assert report["total"] == 0
    assert [row["site"] for row in report["by_site"]] == ["SITE-02"]
    assert site_row(report, "SITE-02")["total"] == 0
    assert site_row(report, "SITE-02")["rate_per_100k_hours"] is None


def test_unknown_site_is_not_found_not_silent_zero(seeded: Runner) -> None:
    status, payload, _ = seeded(
        "incident", "trend", "--from", WINDOW[0], "--to", WINDOW[1], "--site", "SITE-99"
    )
    assert status == 1
    assert payload["error"] == "site_not_found"  # type: ignore[index]


@pytest.mark.parametrize(
    ("window", "code"),
    [
        (("2026-03-31", "2026-01-01"), "bad_period"),
        (("2026-02-30", "2026-03-01"), "bad_date"),
        (("2026-01-01", "not-a-date"), "bad_date"),
        (("2026/01/01", "2026-03-01"), "bad_date"),
        (("", "2026-03-01"), "bad_date"),
    ],
)
def test_bad_windows_are_validation_errors(
    seeded: Runner, window: tuple[str, str], code: str
) -> None:
    status, payload, _ = seeded("incident", "trend", "--from", window[0], "--to", window[1])
    assert status == 2
    assert payload["error"] == code  # type: ignore[index]


def test_window_width_cap(seeded: Runner) -> None:
    first = date(2026, 1, 1)
    widest = (first + timedelta(days=3659)).isoformat()
    status, report, _ = trend(seeded, (first.isoformat(), widest))
    assert status == 0
    assert report["window_days"] == 3660
    assert len(report["by_month"]) == 121
    too_wide = (first + timedelta(days=3660)).isoformat()
    status, payload, _ = seeded("incident", "trend", "--from", first.isoformat(), "--to", too_wide)
    assert status == 2
    assert payload["error"] == "days_out_of_range"  # type: ignore[index]


def test_single_day_window(seeded: Runner) -> None:
    incident(seeded, "INC-01", occurred="2026-02-10T23:59:59Z")
    incident(seeded, "INC-02", occurred="2026-02-11T00:00:00Z")
    status, report, _ = trend(seeded, ("2026-02-10", "2026-02-10"))
    assert status == 0
    assert report["window_days"] == 1
    assert report["total"] == 1
    assert [row["month"] for row in report["by_month"]] == ["2026-02"]


@pytest.mark.parametrize(
    ("window", "months"),
    [
        (("2025-12-15", "2026-02-02"), ["2025-12", "2026-01", "2026-02"]),
        (("2024-02-01", "2024-02-29"), ["2024-02"]),
        (("2026-01-31", "2026-02-01"), ["2026-01", "2026-02"]),
        (
            ("2026-06-01", "2027-05-31"),
            [f"2026-{m:02d}" for m in range(6, 13)] + [f"2027-{m:02d}" for m in range(1, 6)],
        ),
    ],
)
def test_months_span_year_and_leap_boundaries(
    seeded: Runner, window: tuple[str, str], months: list[str]
) -> None:
    status, report, _ = trend(seeded, window)
    assert status == 0
    assert [row["month"] for row in report["by_month"]] == months


def test_window_at_calendar_end(seeded: Runner) -> None:
    incident(seeded, "INC-END", occurred="9999-12-31T23:59:59Z")
    status, report, _ = trend(seeded, ("9999-12-01", "9999-12-31"))
    assert status == 0
    assert report["total"] == 1
    assert [row["month"] for row in report["by_month"]] == ["9999-12"]


def test_occurred_boundaries_are_inclusive_days(seeded: Runner) -> None:
    incident(seeded, "INC-BEFORE", occurred="2025-12-31T23:59:59Z")
    incident(seeded, "INC-FIRST", occurred="2026-01-01T00:00:00Z")
    incident(seeded, "INC-LAST", occurred="2026-03-31T23:59:59Z")
    incident(seeded, "INC-AFTER", occurred="2026-04-01T00:00:00Z")
    status, report, _ = trend(seeded)
    assert status == 0
    assert report["total"] == 2
    assert month_row(report, "2026-01")["total"] == 1
    assert month_row(report, "2026-02")["total"] == 0
    assert month_row(report, "2026-03")["total"] == 1


# -- tallies ----------------------------------------------------------


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("severity", SEVERITIES)
def test_every_kind_severity_pair_tallies(seeded: Runner, kind: str, severity: str) -> None:
    incident(seeded, "INC-01", kind=kind, severity=severity)
    status, report, _ = trend(seeded)
    assert status == 0
    assert report["total"] == 1
    assert report["by_kind"][kind] == 1
    assert sum(report["by_kind"].values()) == 1
    assert report["by_severity"][severity] == 1
    assert report["near_miss"] == (1 if kind == "near_miss" else 0)
    assert report["injury"] == (1 if kind == "injury" else 0)
    assert month_row(report, "2026-02")["by_kind"][kind] == 1
    assert site_row(report, "SITE-01")["by_severity"][severity] == 1


def test_status_tallies_follow_the_lifecycle(seeded: Runner) -> None:
    incident(seeded, "INC-REP")
    incident(seeded, "INC-INV")
    incident(seeded, "INC-PEND")
    incident(seeded, "INC-DONE")
    assert seeded("incident", "investigate", "INC-INV")[0] == 0
    assert seeded("incident", "investigate", "INC-PEND")[0] == 0
    assert seeded("incident", "root-cause", "INC-PEND", "--root-cause", "Cause")[0] == 0
    close_incident(seeded, "INC-DONE")
    status, report, _ = trend(seeded)
    assert status == 0
    assert report["by_status"] == {
        "reported": 1,
        "investigating": 1,
        "actions_pending": 1,
        "closed": 1,
    }
    assert report["open"] == 3
    assert report["closed"] == 1


def test_month_and_site_slices_sum_to_totals(seeded: Runner) -> None:
    add_site(seeded)
    incident(seeded, "INC-01", occurred="2026-01-05T09:00:00Z", kind="injury", severity="major")
    incident(seeded, "INC-02", occurred="2026-01-20T09:00:00Z")
    incident(
        seeded,
        "INC-03",
        site="SITE-02",
        occurred="2026-03-02T09:00:00Z",
        kind="environmental",
        severity="critical",
    )
    incident(seeded, "INC-04", site="SITE-02", occurred="2026-03-03T09:00:00Z", kind="injury")
    close_incident(seeded, "INC-02")
    status, report, _ = trend(seeded)
    assert status == 0
    assert report["total"] == 4
    assert report["near_miss"] == 1
    assert report["injury"] == 2
    assert sum(row["total"] for row in report["by_month"]) == 4
    assert sum(row["total"] for row in report["by_site"]) == 4
    assert [row["site"] for row in report["by_site"]] == ["SITE-01", "SITE-02"]
    assert month_row(report, "2026-01")["closed"] == 1
    assert month_row(report, "2026-02")["total"] == 0
    assert month_row(report, "2026-03")["by_severity"]["critical"] == 1
    assert site_row(report, "SITE-02")["injury"] == 1
    assert site_row(report, "SITE-01")["open"] == 1
    for field in ("by_kind", "by_severity", "by_status"):
        for choice, count in report[field].items():
            assert sum(row[field][choice] for row in report["by_month"]) == count
            assert sum(row[field][choice] for row in report["by_site"]) == count


def test_site_filter_scopes_every_slice(seeded: Runner) -> None:
    add_site(seeded)
    incident(seeded, "INC-01", kind="injury")
    incident(seeded, "INC-02", site="SITE-02")
    incident(seeded, "INC-03", site="SITE-02", kind="security", severity="critical")
    status, report, _ = trend(seeded, WINDOW, "--site", "SITE-02")
    assert status == 0
    assert report["total"] == 2
    assert report["injury"] == 0
    assert report["by_severity"]["critical"] == 1
    assert [row["site"] for row in report["by_site"]] == ["SITE-02"]
    assert month_row(report, "2026-02")["total"] == 2


# -- worked hours and rates -------------------------------------------


def test_rate_from_completed_shifts_only(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    incident(seeded, "INC-01", kind="injury")
    incident(seeded, "INC-02")
    # 40 completed hours in February; scheduled/cancelled never count.
    for index in range(5):
        day = 2 + index
        insert_shift(
            db_path,
            f"SH-DONE-{index}",
            f"2026-02-{day:02d}T08:00:00Z",
            f"2026-02-{day:02d}T16:00:00Z",
        )
    insert_shift(
        db_path, "SH-SCHED", "2026-02-09T08:00:00Z", "2026-02-09T16:00:00Z", status="scheduled"
    )
    insert_shift(
        db_path, "SH-CXL", "2026-02-10T08:00:00Z", "2026-02-10T16:00:00Z", status="cancelled"
    )
    status, report, _ = trend(seeded)
    assert status == 0
    assert report["worked_seconds"] == 40 * 3600
    assert report["worked_hours"] == "40.00"
    # 2 events / 40h = 5000 per 100k hours; each split is half that.
    assert report["rate_per_100k_hours"] == "5000.0000"
    assert report["injury_rate_per_100k_hours"] == "2500.0000"
    assert report["near_miss_rate_per_100k_hours"] == "2500.0000"
    february = month_row(report, "2026-02")
    assert february["worked_seconds"] == 40 * 3600
    assert february["rate_per_100k_hours"] == "5000.0000"
    january = month_row(report, "2026-01")
    assert january["worked_seconds"] == 0
    assert january["rate_per_100k_hours"] is None
    assert site_row(report, "SITE-01")["rate_per_100k_hours"] == "5000.0000"


def test_no_completed_hours_means_null_rate_not_zero(seeded: Runner) -> None:
    incident(seeded, "INC-01", kind="injury", severity="critical")
    status, report, _ = trend(seeded)
    assert status == 0
    assert report["total"] == 1
    assert report["rate_per_100k_hours"] is None
    assert month_row(report, "2026-02")["rate_per_100k_hours"] is None
    assert site_row(report, "SITE-01")["injury_rate_per_100k_hours"] is None


def test_zero_incidents_with_hours_is_a_real_zero_rate(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    insert_shift(db_path, "SH-01", "2026-02-02T08:00:00Z", "2026-02-02T16:00:00Z")
    status, report, _ = trend(seeded)
    assert status == 0
    assert report["total"] == 0
    assert report["rate_per_100k_hours"] == "0.0000"
    assert [row["site"] for row in report["by_site"]] == ["SITE-01"]
    assert site_row(report, "SITE-01")["worked_hours"] == "8.00"


def test_shifts_are_clipped_to_the_window(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    # Starts before the window, ends inside: only 2026-01-01 counts.
    insert_shift(db_path, "SH-EARLY", "2025-12-31T20:00:00Z", "2026-01-01T04:00:00Z")
    # Starts inside, ends after: only up to 2026-04-01T00:00 counts.
    insert_shift(db_path, "SH-LATE", "2026-03-31T20:00:00Z", "2026-04-01T04:00:00Z")
    # Entirely outside on both sides.
    insert_shift(db_path, "SH-OUT-1", "2025-12-01T08:00:00Z", "2025-12-01T16:00:00Z")
    insert_shift(db_path, "SH-OUT-2", "2026-05-01T08:00:00Z", "2026-05-01T16:00:00Z")
    status, report, _ = trend(seeded)
    assert status == 0
    assert report["worked_seconds"] == 8 * 3600
    assert month_row(report, "2026-01")["worked_seconds"] == 4 * 3600
    assert month_row(report, "2026-03")["worked_seconds"] == 4 * 3600


def test_overlapping_shifts_merge_per_person(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    crew(seeded, "CR-02")
    insert_shift(db_path, "SH-01", "2026-02-02T08:00:00Z", "2026-02-02T16:00:00Z")
    # Same person, overlapping: merged, not double-counted.
    insert_shift(db_path, "SH-02", "2026-02-02T12:00:00Z", "2026-02-02T20:00:00Z")
    # Touching shift extends the merged interval.
    insert_shift(db_path, "SH-03", "2026-02-02T20:00:00Z", "2026-02-02T22:00:00Z")
    # A second person at the same time is real extra exposure.
    insert_shift(
        db_path, "SH-04", "2026-02-02T08:00:00Z", "2026-02-02T16:00:00Z", crew_code="CR-02"
    )
    status, report, _ = trend(seeded)
    assert status == 0
    assert report["worked_seconds"] == (14 + 8) * 3600


def test_shift_across_month_boundary_splits(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    insert_shift(db_path, "SH-01", "2026-01-31T20:00:00Z", "2026-02-01T04:00:00Z")
    incident(seeded, "INC-JAN", occurred="2026-01-31T21:00:00Z")
    incident(seeded, "INC-FEB", occurred="2026-02-01T01:00:00Z")
    status, report, _ = trend(seeded)
    assert status == 0
    assert month_row(report, "2026-01")["worked_seconds"] == 4 * 3600
    assert month_row(report, "2026-02")["worked_seconds"] == 4 * 3600
    assert month_row(report, "2026-01")["rate_per_100k_hours"] == "25000.0000"
    assert month_row(report, "2026-02")["rate_per_100k_hours"] == "25000.0000"


def test_site_rates_use_site_hours(seeded: Runner, db_path: Path) -> None:
    add_site(seeded)
    crew(seeded)
    incident(seeded, "INC-01")
    incident(seeded, "INC-02", site="SITE-02")
    incident(seeded, "INC-03", site="SITE-02")
    insert_shift(db_path, "SH-01", "2026-02-02T08:00:00Z", "2026-02-02T18:00:00Z")
    insert_shift(db_path, "SH-02", "2026-02-03T08:00:00Z", "2026-02-03T18:00:00Z", site="SITE-02")
    status, report, _ = trend(seeded)
    assert status == 0
    assert report["worked_seconds"] == 20 * 3600
    assert site_row(report, "SITE-01")["rate_per_100k_hours"] == "10000.0000"
    assert site_row(report, "SITE-02")["rate_per_100k_hours"] == "20000.0000"
    status, filtered, _ = trend(seeded, WINDOW, "--site", "SITE-02")
    assert status == 0
    assert filtered["worked_seconds"] == 10 * 3600
    assert filtered["rate_per_100k_hours"] == "20000.0000"


@pytest.mark.parametrize(
    ("seconds", "hours"),
    [
        (0, "0.00"),
        (18, "0.01"),
        (17, "0.00"),
        (54, "0.02"),
        (3600, "1.00"),
        (5400, "1.50"),
        (3599, "1.00"),
        (90061, "25.02"),
    ],
)
def test_worked_hours_round_half_up_exactly(
    seeded: Runner, db_path: Path, seconds: int, hours: str
) -> None:
    crew(seeded)
    if seconds:
        end = date(2026, 2, 2)
        start_stamp = "2026-02-02T00:00:00Z"
        total = seconds
        end_stamp = (
            f"{end.isoformat()}T{total // 3600:02d}:{(total % 3600) // 60:02d}"
            f":{total % 60:02d}Z"
        )
        if seconds >= 86400:
            end_stamp = "2026-02-03T01:01:01Z"
        insert_shift(db_path, "SH-01", start_stamp, end_stamp)
    status, report, _ = trend(seeded)
    assert status == 0
    assert report["worked_seconds"] == seconds
    assert report["worked_hours"] == hours


@pytest.mark.parametrize(
    ("events", "shift_hours", "rate"),
    [
        (1, 3, "33333.3333"),
        (2, 3, "66666.6667"),
        (1, 7, "14285.7143"),
        (3, 7, "42857.1429"),
        (1, 160, "625.0000"),
        (7, 160, "4375.0000"),
    ],
)
def test_rate_rounds_half_up_at_four_places(
    seeded: Runner, db_path: Path, events: int, shift_hours: int, rate: str
) -> None:
    crew(seeded)
    for index in range(events):
        incident(seeded, f"INC-{index:02d}")
    remaining = shift_hours
    day = 1
    index = 0
    while remaining:
        chunk = min(remaining, 24)
        insert_shift(
            db_path,
            f"SH-{index:02d}",
            f"2026-02-{day:02d}T00:00:00Z",
            f"2026-02-{day + (1 if chunk == 24 else 0):02d}T{chunk % 24:02d}:00:00Z",
        )
        remaining -= chunk
        day += 1
        index += 1
    status, report, _ = trend(seeded)
    assert status == 0
    assert report["worked_seconds"] == shift_hours * 3600
    assert report["rate_per_100k_hours"] == rate


# -- cohort actions ---------------------------------------------------


def test_cohort_actions_tally_by_status(seeded: Runner) -> None:
    incident(seeded, "INC-01")
    action(seeded, "ACT-OPEN", "INC-01")
    action(seeded, "ACT-DONE", "INC-01")
    action(seeded, "ACT-VER", "INC-01")
    action(seeded, "ACT-CXL", "INC-01")
    assert seeded("action", "complete", "ACT-DONE", actor="tech.a")[0] == 0
    assert seeded("action", "complete", "ACT-VER", actor="tech.a")[0] == 0
    assert seeded("action", "verify", "ACT-VER", actor="safety.lead")[0] == 0
    assert seeded("action", "cancel", "ACT-CXL")[0] == 0
    status, report, _ = trend(seeded)
    assert status == 0
    assert report["cohort_actions"] == {
        "total": 4,
        "by_status": {"open": 1, "done": 1, "verified": 1, "cancelled": 1},
        "settled": 2,
        "settled_bp": 5000,
    }


@pytest.mark.parametrize(
    ("done", "total", "bp"),
    [
        (0, 3, 0),
        (1, 3, 3333),
        (2, 3, 6667),
        (3, 3, 10000),
        (1, 6, 1667),
        (5, 6, 8333),
        (1, 8, 1250),
    ],
)
def test_settled_share_rounds_half_up(seeded: Runner, done: int, total: int, bp: int) -> None:
    incident(seeded, "INC-01")
    for index in range(total):
        action(seeded, f"ACT-{index:02d}", "INC-01")
        if index < done:
            assert seeded("action", "complete", f"ACT-{index:02d}")[0] == 0
    status, report, _ = trend(seeded)
    assert status == 0
    assert report["cohort_actions"]["settled"] == done
    assert report["cohort_actions"]["settled_bp"] == bp


def test_cohort_excludes_actions_on_out_of_window_incidents(
    seeded: Runner,
) -> None:
    incident(seeded, "INC-OLD", occurred="2025-11-10T09:00:00Z")
    action(seeded, "ACT-OLD", "INC-OLD", due="2026-05-01")
    assert seeded("action", "complete", "ACT-OLD")[0] == 0
    incident(seeded, "INC-NEW")
    action(seeded, "ACT-NEW", "INC-NEW", due="2026-05-01")
    status, report, _ = trend(seeded)
    assert status == 0
    assert report["cohort_actions"]["total"] == 1
    assert report["cohort_actions"]["by_status"]["open"] == 1


def test_cohort_scopes_to_site_filter(seeded: Runner) -> None:
    add_site(seeded)
    incident(seeded, "INC-01")
    incident(seeded, "INC-02", site="SITE-02")
    action(seeded, "ACT-01", "INC-01", due="2026-05-01")
    action(seeded, "ACT-02", "INC-02", due="2026-05-01")
    action(seeded, "ACT-03", "INC-02", due="2026-05-01")
    status, report, _ = trend(seeded, WINDOW, "--site", "SITE-02")
    assert status == 0
    assert report["cohort_actions"]["total"] == 2
    assert report["open_action_ageing"]["open"] == 2


# -- open action ageing ------------------------------------------------


@pytest.mark.parametrize(
    ("due", "bucket", "overdue"),
    [
        ("2026-04-30", "current", False),
        ("2026-03-31", "current", False),  # due on `to` is not overdue
        ("2026-03-30", "1_7", True),
        ("2026-03-24", "1_7", True),
        ("2026-03-23", "8_30", True),
        ("2026-03-01", "8_30", True),
        ("2026-02-28", "31_90", True),
        ("2025-12-31", "31_90", True),
        ("2025-12-30", "over_90", True),
        ("2025-01-01", "over_90", True),
    ],
)
def test_ageing_bucket_boundaries(seeded: Runner, due: str, bucket: str, overdue: bool) -> None:
    incident(seeded, "INC-01", occurred="2025-12-01T09:00:00Z")
    action(seeded, "ACT-01", "INC-01", due=due)
    status, report, _ = trend(seeded)
    assert status == (1 if overdue else 0)
    ageing = report["open_action_ageing"]
    assert ageing["open"] == 1
    assert ageing["buckets"][bucket] == 1
    assert sum(ageing["buckets"].values()) == 1
    assert ageing["overdue"] == (1 if overdue else 0)
    assert report["has_overdue_actions"] is overdue
    assert report["overdue_action_count"] == (1 if overdue else 0)
    if overdue:
        expected_days = (date(2026, 3, 31) - date.fromisoformat(due)).days
        assert ageing["overdue_actions"][0]["days_overdue"] == expected_days
        assert ageing["max_days_overdue"] == expected_days
        assert ageing["mean_days_overdue"] == expected_days
    else:
        assert ageing["overdue_actions"] == []
        assert ageing["max_days_overdue"] is None


def test_ageing_covers_open_actions_from_before_the_window(
    seeded: Runner,
) -> None:
    incident(seeded, "INC-OLD", occurred="2025-06-10T09:00:00Z", severity="major")
    action(seeded, "ACT-OLD", "INC-OLD", due="2026-03-01", owner="tech.old")
    status, report, _ = trend(seeded)
    assert status == 1
    assert report["total"] == 0  # the incident itself is out of window
    assert report["cohort_actions"]["total"] == 0
    ageing = report["open_action_ageing"]
    assert ageing["open"] == 1
    assert ageing["overdue_actions"] == [
        {
            "code": "ACT-OLD",
            "incident": "INC-OLD",
            "site": "SITE-01",
            "severity": "major",
            "owner": "tech.old",
            "due_on": "2026-03-01",
            "days_overdue": 30,
        }
    ]


def test_settled_and_cancelled_actions_do_not_age(seeded: Runner) -> None:
    incident(seeded, "INC-01", occurred="2025-12-01T09:00:00Z")
    action(seeded, "ACT-DONE", "INC-01", due="2026-01-01")
    action(seeded, "ACT-CXL", "INC-01", due="2026-01-01")
    assert seeded("action", "complete", "ACT-DONE")[0] == 0
    assert seeded("action", "cancel", "ACT-CXL")[0] == 0
    status, report, _ = trend(seeded)
    assert status == 0
    assert report["open_action_ageing"]["open"] == 0
    assert report["has_overdue_actions"] is False


def test_overdue_list_orders_oldest_first_then_code(seeded: Runner) -> None:
    incident(seeded, "INC-01")
    action(seeded, "ACT-B", "INC-01", due="2026-03-01")
    action(seeded, "ACT-A", "INC-01", due="2026-03-01")
    action(seeded, "ACT-OLD", "INC-01", due="2026-01-15")
    action(seeded, "ACT-NEW", "INC-01", due="2026-03-30")
    action(seeded, "ACT-CURRENT", "INC-01", due="2026-04-01")
    status, report, _ = trend(seeded)
    assert status == 1
    ageing = report["open_action_ageing"]
    assert [row["code"] for row in ageing["overdue_actions"]] == [
        "ACT-OLD",
        "ACT-A",
        "ACT-B",
        "ACT-NEW",
    ]
    assert ageing["open"] == 5
    assert ageing["overdue"] == 4
    assert ageing["buckets"] == {
        "current": 1,
        "1_7": 1,
        "8_30": 2,
        "31_90": 1,
        "over_90": 0,
    }
    # (75 + 30 + 30 + 1) / 4 = 34 exactly.
    assert ageing["mean_days_overdue"] == 34
    assert ageing["max_days_overdue"] == 75


@pytest.mark.parametrize(
    ("dues", "mean"),
    [
        (["2026-03-30", "2026-03-29"], 2),  # (1+2)/2 = 1.5 -> 2 half-up
        (["2026-03-30", "2026-03-28"], 2),  # (1+3)/2 = 2
        (["2026-03-30", "2026-03-30", "2026-03-28"], 2),  # 5/3 -> 2
        (["2026-03-30", "2026-03-30", "2026-03-29"], 1),  # 4/3 -> 1
    ],
)
def test_mean_days_overdue_rounds_half_up(seeded: Runner, dues: list[str], mean: int) -> None:
    incident(seeded, "INC-01")
    for index, due in enumerate(dues):
        action(seeded, f"ACT-{index:02d}", "INC-01", due=due)
    status, report, _ = trend(seeded)
    assert status == 1
    assert report["open_action_ageing"]["mean_days_overdue"] == mean


def test_ageing_scopes_to_site_filter(seeded: Runner) -> None:
    add_site(seeded)
    incident(seeded, "INC-01")
    incident(seeded, "INC-02", site="SITE-02")
    action(seeded, "ACT-01", "INC-01", due="2026-01-01")
    action(seeded, "ACT-02", "INC-02", due="2026-05-01")
    # The overdue action is at SITE-01; SITE-02's report stays clean.
    status, report, _ = trend(seeded, WINDOW, "--site", "SITE-02")
    assert status == 0
    assert report["open_action_ageing"]["open"] == 1
    assert report["has_overdue_actions"] is False
    status, report, _ = trend(seeded, WINDOW, "--site", "SITE-01")
    assert status == 1
    assert report["overdue_action_count"] == 1


def test_ageing_as_of_is_the_window_end_not_today(seeded: Runner) -> None:
    incident(seeded, "INC-01", occurred="2026-01-10T09:00:00Z")
    action(seeded, "ACT-01", "INC-01", due="2026-02-15")
    # At the January window end the action is not yet due...
    status, report, _ = trend(seeded, ("2026-01-01", "2026-01-31"))
    assert status == 0
    assert report["open_action_ageing"]["buckets"]["current"] == 1
    # ...and a month later it is 13 days overdue.
    status, report, _ = trend(seeded, ("2026-01-01", "2026-02-28"))
    assert status == 1
    assert report["open_action_ageing"]["overdue_actions"][0]["days_overdue"] == 13


# -- presentation, purity, classification ------------------------------


def test_text_output_names_months_sites_and_overdue(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    incident(seeded, "INC-01", kind="injury")
    incident(seeded, "INC-02")
    action(seeded, "ACT-01", "INC-01", due="2026-03-01")
    insert_shift(db_path, "SH-01", "2026-02-02T08:00:00Z", "2026-02-02T16:00:00Z")
    status, _, text = trend(seeded, WINDOW, as_json=False)
    assert status == 1
    assert "safety trend 2026-01-01..2026-03-31 (all sites)" in text
    assert "2 incidents (1 near misses, 1 injuries)" in text
    assert "8.00 worked hours" in text
    assert "rate 25000.0000 per 100k hours" in text
    assert "2026-01: 0 incidents" in text
    assert "2026-02: 2 incidents (1 near misses)" in text
    assert "SITE-01: 2 incidents" in text
    assert "open actions 1, overdue 1 as of 2026-03-31" in text
    assert "overdue ACT-01 on INC-01 (SITE-01, owner tech.a)" in text
    assert "due 2026-03-01, 30d overdue" in text


def test_text_output_without_hours_says_na(seeded: Runner) -> None:
    incident(seeded, "INC-01")
    status, _, text = trend(seeded, WINDOW, "--site", "SITE-01", as_json=False)
    assert status == 0
    assert "(SITE-01)" in text
    assert "rate n/a per 100k hours" in text
    assert "overdue 0 as of 2026-03-31" in text


def test_report_is_read_only_and_repeatable(seeded: Runner, db_path: Path) -> None:
    incident(seeded, "INC-01")
    action(seeded, "ACT-01", "INC-01", due="2026-01-01")

    def counts() -> dict[str, int]:
        with sqlite3.connect(db_path) as conn:
            return {
                "safety_incidents": conn.execute(
                    "SELECT COUNT(*) FROM safety_incidents"
                ).fetchone()[0],
                "corrective_actions": conn.execute(
                    "SELECT COUNT(*) FROM corrective_actions"
                ).fetchone()[0],
                "audit_log": conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0],
            }

    before = counts()
    first = trend(seeded)
    second = trend(seeded)
    assert first[0] == second[0] == 1
    assert first[1] == second[1]
    after = counts()
    assert before == after
    status, payload, _ = seeded("incident", "list")
    assert status == 0
    assert [row["code"] for row in payload["incidents"]] == ["INC-01"]  # type: ignore[index]


def test_trend_leaf_is_classified_as_a_read(seeded: Runner) -> None:
    assert "incident trend" not in MUTATING
    # A viewer-grade actor can run it; it needs no writer.
    incident(seeded, "INC-01")
    status, payload, _ = seeded(
        "incident",
        "trend",
        "--from",
        WINDOW[0],
        "--to",
        WINDOW[1],
        actor="viewer.one",
    )
    assert status in (0, 1)
    assert "trend" in payload  # type: ignore[operator]


def test_missing_window_flags_are_argparse_errors(seeded: Runner) -> None:
    with pytest.raises(SystemExit):
        seeded("incident", "trend", "--from", "2026-01-01")
    with pytest.raises(SystemExit):
        seeded("incident", "trend")


# -- generated scenarios with an independent oracle --------------------


def _oracle_bucket(days_overdue: int) -> str:
    if days_overdue <= 0:
        return "current"
    if days_overdue <= 7:
        return "1_7"
    if days_overdue <= 30:
        return "8_30"
    if days_overdue <= 90:
        return "31_90"
    return "over_90"


@pytest.mark.parametrize("seed", [3, 17, 42, 101, 2026])
def test_generated_scenario_matches_oracle(seeded: Runner, db_path: Path, seed: int) -> None:
    rng = random.Random(seed)
    add_site(seeded)
    crew(seeded)
    crew(seeded, "CR-02")
    first, last = date(2026, 1, 1), date(2026, 6, 30)
    incidents: list[dict] = []  # type: ignore[type-arg]
    actions: list[dict] = []  # type: ignore[type-arg]
    for index in range(rng.randint(8, 20)):
        occurred_day = first + timedelta(days=rng.randint(-40, 220))
        record = {
            "code": f"INC-{index:02d}",
            "site": rng.choice(["SITE-01", "SITE-02"]),
            "kind": rng.choice(KINDS),
            "severity": rng.choice(SEVERITIES),
            "day": occurred_day,
        }
        incident(
            seeded,
            record["code"],
            site=record["site"],
            kind=record["kind"],
            severity=record["severity"],
            occurred=f"{occurred_day.isoformat()}T09:00:00Z",
        )
        incidents.append(record)
        for sub in range(rng.randint(0, 3)):
            due = last + timedelta(days=rng.randint(-150, 60))
            entry = {
                "code": f"ACT-{index:02d}-{sub}",
                "incident": record,
                "due": due,
                "status": rng.choice(ACTION_STATUSES),
            }
            action(seeded, entry["code"], record["code"], due=due.isoformat())
            if entry["status"] in ("done", "verified"):
                assert seeded("action", "complete", entry["code"], actor="tech.a")[0] == 0
            if entry["status"] == "verified":
                assert seeded("action", "verify", entry["code"], actor="safety.lead")[0] == 0
            if entry["status"] == "cancelled":
                assert seeded("action", "cancel", entry["code"])[0] == 0
            actions.append(entry)
    # Non-overlapping completed shifts, one crew per site, known hours.
    worked = {"SITE-01": 0, "SITE-02": 0}
    used_days: set[tuple[str, date]] = set()
    for index in range(rng.randint(4, 12)):
        site = rng.choice(["SITE-01", "SITE-02"])
        day = first + timedelta(days=rng.randint(0, 180))
        while (site, day) in used_days:
            day += timedelta(days=1)
        used_days.add((site, day))
        hours = rng.choice([4, 8, 12])
        insert_shift(
            db_path,
            f"SH-{index:02d}",
            f"{day.isoformat()}T00:00:00Z",
            f"{day.isoformat()}T{hours:02d}:00:00Z",
            crew_code="CR-01" if site == "SITE-01" else "CR-02",
            site=site,
        )
        worked[site] += hours * 3600

    status, report, _ = trend(seeded, (first.isoformat(), last.isoformat()))
    in_window = [r for r in incidents if first <= r["day"] <= last]
    assert report["total"] == len(in_window)
    for kind in KINDS:
        assert report["by_kind"][kind] == sum(1 for r in in_window if r["kind"] == kind)
    for severity in SEVERITIES:
        assert report["by_severity"][severity] == sum(
            1 for r in in_window if r["severity"] == severity
        )
    assert [row["month"] for row in report["by_month"]] == [
        f"2026-{month:02d}" for month in range(1, 7)
    ]
    for row in report["by_month"]:
        expected = [r for r in in_window if r["day"].isoformat()[:7] == row["month"]]
        assert row["total"] == len(expected)
        assert row["near_miss"] == sum(1 for r in expected if r["kind"] == "near_miss")
    for site, seconds in worked.items():
        row = site_row(report, site)
        assert row["worked_seconds"] == seconds
        assert row["total"] == sum(1 for r in in_window if r["site"] == site)
    assert report["worked_seconds"] == sum(worked.values())

    cohort = [a for a in actions if first <= a["incident"]["day"] <= last]
    assert report["cohort_actions"]["total"] == len(cohort)
    for action_status in ACTION_STATUSES:
        assert report["cohort_actions"]["by_status"][action_status] == sum(
            1 for a in cohort if a["status"] == action_status
        )
    open_actions = [a for a in actions if a["status"] == "open"]
    ageing = report["open_action_ageing"]
    assert ageing["open"] == len(open_actions)
    for bucket in ("current", "1_7", "8_30", "31_90", "over_90"):
        assert ageing["buckets"][bucket] == sum(
            1 for a in open_actions if _oracle_bucket((last - a["due"]).days) == bucket
        )
    expected_overdue = sorted(
        (a for a in open_actions if a["due"] < last),
        key=lambda a: (-(last - a["due"]).days, a["code"]),
    )
    assert [row["code"] for row in ageing["overdue_actions"]] == [
        a["code"] for a in expected_overdue
    ]
    assert status == (1 if expected_overdue else 0)
    assert report["has_overdue_actions"] is bool(expected_overdue)


@pytest.mark.parametrize("seed", [5, 23, 77])
def test_generated_site_filter_matches_oracle(seeded: Runner, seed: int) -> None:
    rng = random.Random(seed)
    add_site(seeded)
    first, last = date(2026, 2, 1), date(2026, 4, 30)
    records: list[dict] = []  # type: ignore[type-arg]
    for index in range(rng.randint(6, 14)):
        day = first + timedelta(days=rng.randint(-20, 110))
        record = {
            "code": f"INC-{index:02d}",
            "site": rng.choice(["SITE-01", "SITE-02"]),
            "kind": rng.choice(KINDS),
            "day": day,
        }
        incident(
            seeded,
            record["code"],
            site=record["site"],
            kind=record["kind"],
            occurred=f"{day.isoformat()}T09:00:00Z",
        )
        records.append(record)
    for site in ("SITE-01", "SITE-02"):
        status, report, _ = trend(seeded, (first.isoformat(), last.isoformat()), "--site", site)
        assert status == 0
        expected = [r for r in records if r["site"] == site and first <= r["day"] <= last]
        assert report["total"] == len(expected)
        assert report["near_miss"] == sum(1 for r in expected if r["kind"] == "near_miss")
        assert [row["site"] for row in report["by_site"]] == [site]
        assert sum(row["total"] for row in report["by_month"]) == len(expected)


# -- dense generated tables (one fixture, many windows) ----------------


def test_ageing_for_every_day_offset_to_120(seeded: Runner) -> None:
    incident(seeded, "INC-01", occurred="2025-11-01T09:00:00Z")
    last = date(2026, 3, 31)
    for offset in range(121):
        due = last - timedelta(days=offset)
        action(seeded, f"ACT-{offset:03d}", "INC-01", due=due.isoformat())
    status, report, _ = trend(seeded)
    assert status == 1
    ageing = report["open_action_ageing"]
    assert ageing["open"] == 121
    assert ageing["overdue"] == 120
    assert ageing["buckets"] == {
        "current": 1,  # offset 0: due on `to`
        "1_7": 7,
        "8_30": 23,
        "31_90": 60,
        "over_90": 30,
    }
    assert ageing["max_days_overdue"] == 120
    # Mean of 1..120 is 60.5, half-up to 61.
    assert ageing["mean_days_overdue"] == 61
    assert [row["days_overdue"] for row in ageing["overdue_actions"]] == list(range(120, 0, -1))
    assert ageing["overdue_actions"][0]["code"] == "ACT-120"
    assert ageing["overdue_actions"][-1]["code"] == "ACT-001"


def test_future_due_actions_are_all_current(seeded: Runner) -> None:
    incident(seeded, "INC-01")
    last = date(2026, 3, 31)
    for offset in range(30):
        due = last + timedelta(days=offset)
        action(seeded, f"ACT-{offset:02d}", "INC-01", due=due.isoformat())
    status, report, _ = trend(seeded)
    assert status == 0
    ageing = report["open_action_ageing"]
    assert ageing["open"] == 30
    assert ageing["buckets"]["current"] == 30
    assert ageing["overdue"] == 0


def test_generated_month_windows(seeded: Runner) -> None:
    cases = [
        (date(2024, 1, 15), 1),
        (date(2024, 2, 29), 1),
        (date(2024, 12, 31), 2),
        (date(2025, 6, 30), 6),
        (date(2025, 11, 1), 4),
        (date(2026, 1, 1), 12),
        (date(2026, 10, 31), 5),
        (date(2027, 3, 1), 13),
        (date(2028, 2, 1), 2),
        (date(2030, 12, 1), 3),
    ]
    for first, span_months in cases:
        year = first.year + (first.month - 1 + span_months - 1) // 12
        month = (first.month - 1 + span_months - 1) % 12 + 1
        last = max(date(year, month, 28), first)
        expected = []
        cursor_year, cursor_month = first.year, first.month
        while (cursor_year, cursor_month) <= (last.year, last.month):
            expected.append(f"{cursor_year:04d}-{cursor_month:02d}")
            cursor_year, cursor_month = (
                (cursor_year + 1, 1) if cursor_month == 12 else (cursor_year, cursor_month + 1)
            )
        status, report, _ = trend(seeded, (first.isoformat(), last.isoformat()))
        assert status == 0
        assert [row["month"] for row in report["by_month"]] == expected
        assert report["window_days"] == (last - first).days + 1
        assert all(row["total"] == 0 for row in report["by_month"])


def test_rate_table_by_isolated_months(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    # (events, worked hours, expected rate) -- one isolated month each.
    cases = [
        (1, 8, "12500.0000"),
        (2, 8, "25000.0000"),
        (1, 40, "2500.0000"),
        (3, 40, "7500.0000"),
        (1, 100, "1000.0000"),
        (5, 100, "5000.0000"),
        (1, 160, "625.0000"),
        (2, 160, "1250.0000"),
        (1, 200, "500.0000"),
        (4, 200, "2000.0000"),
        (1, 500, "200.0000"),
        (9, 500, "1800.0000"),
    ]
    for index, (events, hours, _rate) in enumerate(cases):
        year, month = 2026 + index // 12, index % 12 + 1
        for event in range(events):
            incident(
                seeded,
                f"INC-{index:02d}-{event}",
                occurred=f"{year}-{month:02d}-10T09:00:00Z",
            )
        remaining, day, sub = hours, 1, 0
        while remaining:
            chunk = min(remaining, 24)
            end_day = day + 1 if chunk == 24 else day
            insert_shift(
                db_path,
                f"SH-{index:02d}-{sub:02d}",
                f"{year}-{month:02d}-{day:02d}T00:00:00Z",
                f"{year}-{month:02d}-{end_day:02d}T{chunk % 24:02d}:00:00Z",
            )
            remaining -= chunk
            day += 1
            sub += 1
    for index, (events, hours, rate) in enumerate(cases):
        year, month = 2026 + index // 12, index % 12 + 1
        status, report, _ = trend(seeded, (f"{year}-{month:02d}-01", f"{year}-{month:02d}-28"))
        assert status == 0
        assert report["total"] == events
        assert report["worked_seconds"] == hours * 3600
        assert report["rate_per_100k_hours"] == rate
        assert report["near_miss_rate_per_100k_hours"] == rate
        assert report["injury_rate_per_100k_hours"] == "0.0000"


def test_clipping_table_by_isolated_months(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    # (shift start, shift end, seconds inside that month's window)
    cases = [
        ("2026-01-01T00:00:00Z", "2026-01-01T08:00:00Z", 8 * 3600),
        ("2026-01-31T16:00:00Z", "2026-02-01T08:00:00Z", 8 * 3600),
        ("2026-02-28T16:00:00Z", "2026-03-01T08:00:00Z", 8 * 3600),
        ("2026-04-15T08:00:00Z", "2026-04-15T08:30:00Z", 1800),
        ("2026-05-01T00:00:00Z", "2026-06-01T00:00:00Z", 31 * 86400),
        ("2026-06-30T23:00:00Z", "2026-07-01T01:00:00Z", 3600),
    ]
    for index, (starts, ends, _seconds) in enumerate(cases):
        insert_shift(db_path, f"SH-{index:02d}", starts, ends)
    windows = [
        ("2026-01-01", "2026-01-31"),
        ("2026-01-01", "2026-01-31"),
        ("2026-03-01", "2026-03-31"),
        ("2026-04-01", "2026-04-30"),
        ("2026-05-01", "2026-05-31"),
        ("2026-06-01", "2026-06-30"),
    ]
    # January holds cases 0 and 1's clipped parts together.
    status, report, _ = trend(seeded, windows[0])
    assert status == 0
    assert report["worked_seconds"] == 16 * 3600
    for window, (_starts, _ends, seconds) in zip(windows[2:], cases[2:], strict=True):
        status, report, _ = trend(seeded, window)
        assert status == 0
        assert report["worked_seconds"] == seconds


def test_full_kind_severity_matrix(seeded: Runner) -> None:
    for kind_index, kind in enumerate(KINDS):
        for severity_index, severity in enumerate(SEVERITIES):
            count = kind_index + severity_index + 1
            for sub in range(count):
                incident(
                    seeded,
                    f"INC-{kind_index}{severity_index}-{sub}",
                    kind=kind,
                    severity=severity,
                    occurred=f"2026-0{1 + sub % 3}-10T09:00:00Z",
                )
    status, report, _ = trend(seeded)
    assert status == 0
    expected_total = sum(
        kind_index + severity_index + 1
        for kind_index in range(len(KINDS))
        for severity_index in range(len(SEVERITIES))
    )
    assert report["total"] == expected_total
    for kind_index, kind in enumerate(KINDS):
        assert report["by_kind"][kind] == sum(
            kind_index + severity_index + 1 for severity_index in range(len(SEVERITIES))
        )
    for severity_index, severity in enumerate(SEVERITIES):
        assert report["by_severity"][severity] == sum(
            kind_index + severity_index + 1 for kind_index in range(len(KINDS))
        )
    assert report["near_miss"] == report["by_kind"]["near_miss"]
    assert report["injury"] == report["by_kind"]["injury"]


def test_status_matrix_counts(seeded: Runner) -> None:
    plan = {"reported": 4, "investigating": 3, "actions_pending": 2, "closed": 5}
    index = 0
    for wanted, count in plan.items():
        for _ in range(count):
            code = f"INC-{index:02d}"
            index += 1
            incident(seeded, code)
            if wanted == "reported":
                continue
            assert seeded("incident", "investigate", code)[0] == 0
            if wanted == "investigating":
                continue
            assert seeded("incident", "root-cause", code, "--root-cause", "Cause")[0] == 0
            if wanted == "closed":
                assert seeded("incident", "close", code)[0] == 0
    status, report, _ = trend(seeded)
    assert status == 0
    assert report["by_status"] == plan
    assert report["closed"] == 5
    assert report["open"] == 9
    assert report["total"] == 14


def test_multi_site_matrix(seeded: Runner, db_path: Path) -> None:
    sites = ["SITE-01", "SITE-02", "SITE-03", "SITE-04"]
    for site in sites[1:]:
        add_site(seeded, site)
    crew(seeded)
    expected: dict[str, dict[str, int]] = {}
    for site_index, site in enumerate(sites):
        counts = {kind: 0 for kind in KINDS}
        for kind_index, kind in enumerate(KINDS):
            for sub in range((site_index + kind_index) % 3):
                incident(
                    seeded,
                    f"INC-{site_index}{kind_index}-{sub}",
                    site=site,
                    kind=kind,
                    severity=SEVERITIES[(site_index + kind_index) % 3],
                )
                counts[kind] += 1
        expected[site] = counts
        insert_shift(
            db_path,
            f"SH-{site_index}",
            "2026-02-02T00:00:00Z",
            f"2026-02-02T{4 + site_index * 2:02d}:00:00Z",
            site=site,
        )
    status, report, _ = trend(seeded)
    assert status == 0
    assert [row["site"] for row in report["by_site"]] == sites
    for site_index, site in enumerate(sites):
        row = site_row(report, site)
        assert row["by_kind"] == expected[site]
        assert row["total"] == sum(expected[site].values())
        assert row["worked_seconds"] == (4 + site_index * 2) * 3600
        status, filtered, _ = trend(seeded, WINDOW, "--site", site)
        assert status == 0
        assert filtered["total"] == row["total"]
        assert filtered["by_kind"] == expected[site]
        assert filtered["worked_seconds"] == row["worked_seconds"]
    assert report["total"] == sum(sum(c.values()) for c in expected.values())


def test_overdue_ordering_generated(seeded: Runner) -> None:
    rng = random.Random(99)
    incident(seeded, "INC-01", occurred="2025-12-01T09:00:00Z")
    last = date(2026, 3, 31)
    entries = []
    for index in range(40):
        offset = rng.randint(1, 180)
        code = f"ACT-{index:02d}"
        due = last - timedelta(days=offset)
        action(seeded, code, "INC-01", due=due.isoformat())
        entries.append((code, offset))
    status, report, _ = trend(seeded)
    assert status == 1
    expected = sorted(entries, key=lambda entry: (-entry[1], entry[0]))
    ageing = report["open_action_ageing"]
    assert [(row["code"], row["days_overdue"]) for row in ageing["overdue_actions"]] == (expected)
    assert ageing["max_days_overdue"] == max(offset for _code, offset in entries)


def test_boundary_instants_table(seeded: Runner) -> None:
    stamps = [
        ("INC-A", "2026-01-31T23:59:59Z", "2026-01"),
        ("INC-B", "2026-02-01T00:00:00Z", "2026-02"),
        ("INC-C", "2026-02-28T23:59:59Z", "2026-02"),
        ("INC-D", "2026-03-01T00:00:00Z", "2026-03"),
        ("INC-E", "2024-02-29T12:00:00Z", "2024-02"),
    ]
    for code, stamp, _month in stamps:
        incident(seeded, code, occurred=stamp)
    status, report, _ = trend(seeded)
    assert status == 0
    assert month_row(report, "2026-01")["total"] == 1
    assert month_row(report, "2026-02")["total"] == 2
    assert month_row(report, "2026-03")["total"] == 1
    status, leap, _ = trend(seeded, ("2024-02-01", "2024-02-29"))
    assert status == 0
    assert leap["total"] == 1
    assert leap["window_days"] == 29


def test_cohort_status_combinations(seeded: Runner) -> None:
    combos = [
        {"open": 1, "done": 0, "verified": 0, "cancelled": 0},
        {"open": 0, "done": 2, "verified": 0, "cancelled": 0},
        {"open": 1, "done": 1, "verified": 1, "cancelled": 1},
        {"open": 3, "done": 0, "verified": 2, "cancelled": 0},
        {"open": 0, "done": 0, "verified": 0, "cancelled": 4},
        {"open": 2, "done": 3, "verified": 1, "cancelled": 2},
    ]
    for combo_index, combo in enumerate(combos):
        month = combo_index + 1
        code = f"INC-{combo_index:02d}"
        incident(seeded, code, occurred=f"2026-{month:02d}-10T09:00:00Z")
        sub = 0
        for action_status, count in combo.items():
            for _ in range(count):
                action_code = f"ACT-{combo_index:02d}-{sub:02d}"
                sub += 1
                action(seeded, action_code, code, due="2027-01-01")
                if action_status in ("done", "verified"):
                    assert seeded("action", "complete", action_code, actor="tech.a")[0] == 0
                if action_status == "verified":
                    assert seeded("action", "verify", action_code, actor="safety.lead")[0] == 0
                if action_status == "cancelled":
                    assert seeded("action", "cancel", action_code)[0] == 0
    for combo_index, combo in enumerate(combos):
        month = combo_index + 1
        status, report, _ = trend(seeded, (f"2026-{month:02d}-01", f"2026-{month:02d}-28"))
        assert status == 0
        cohort = report["cohort_actions"]
        assert cohort["by_status"] == combo
        assert cohort["total"] == sum(combo.values())
        settled = combo["done"] + combo["verified"]
        assert cohort["settled"] == settled
        expected_bp = (settled * 10000 * 2 + cohort["total"]) // (2 * cohort["total"])
        assert cohort["settled_bp"] == expected_bp


def test_text_lines_cover_every_month_and_site(seeded: Runner) -> None:
    add_site(seeded)
    incident(seeded, "INC-01", occurred="2026-01-10T09:00:00Z")
    incident(
        seeded,
        "INC-02",
        site="SITE-02",
        occurred="2026-03-10T09:00:00Z",
        kind="injury",
        severity="critical",
    )
    status, _, text = trend(seeded, WINDOW, as_json=False)
    assert status == 0
    for month in ("2026-01", "2026-02", "2026-03"):
        assert f"{month}:" in text
    for site in ("SITE-01", "SITE-02"):
        assert f"{site}:" in text
    assert "2026-02: 0 incidents (0 near misses), rate n/a" in text
    assert "open actions 0, overdue 0" in text


def test_trend_agrees_with_summary_and_overdue_commands(seeded: Runner) -> None:
    incident(seeded, "INC-01", kind="injury", severity="major")
    incident(seeded, "INC-02", severity="critical")
    action(seeded, "ACT-01", "INC-01", due="2026-03-01")
    action(seeded, "ACT-02", "INC-02", due="2026-05-01")
    status, summary_payload, _ = seeded("incident", "summary", "--site", "SITE-01")
    assert status == 0
    summary = summary_payload["summary"]  # type: ignore[index]
    status, overdue_payload, _ = seeded("action", "overdue", "--as-of", "2026-03-31")
    assert status == 0
    overdue = overdue_payload["overdue"]  # type: ignore[index]
    status, report, _ = trend(seeded, WINDOW, "--site", "SITE-01")
    assert status == 1
    assert report["open"] == summary["open_incidents"]
    for severity in SEVERITIES:
        assert (
            report["by_severity"][severity]
            == summary["by_severity"].get(severity, {"total": 0})["total"]
        )
    assert [row["code"] for row in report["open_action_ageing"]["overdue_actions"]] == [
        row["code"] for row in overdue["actions"]
    ]
    assert (
        report["open_action_ageing"]["overdue_actions"][0]["days_overdue"]
        == overdue["actions"][0]["days_overdue"]
    )


@pytest.mark.parametrize(
    ("due", "days_overdue", "bucket"),
    [
        ("2026-03-31", 0, "current"),
        ("2026-03-30", 1, "1_7"),
        ("2026-03-25", 6, "1_7"),
        ("2026-03-24", 7, "1_7"),
        ("2026-03-23", 8, "8_30"),
        ("2026-03-15", 16, "8_30"),
        ("2026-03-01", 30, "8_30"),
        ("2026-02-28", 31, "31_90"),
        ("2026-02-01", 58, "31_90"),
        ("2026-01-01", 89, "31_90"),
        ("2025-12-31", 90, "31_90"),
        ("2025-12-30", 91, "over_90"),
        ("2025-10-01", 181, "over_90"),
        ("2025-03-31", 365, "over_90"),
    ],
)
def test_ageing_exact_day_counts(seeded: Runner, due: str, days_overdue: int, bucket: str) -> None:
    incident(seeded, "INC-01", occurred="2025-03-01T09:00:00Z")
    action(seeded, "ACT-01", "INC-01", due=due)
    status, report, _ = trend(seeded)
    assert status == (1 if days_overdue else 0)
    ageing = report["open_action_ageing"]
    assert ageing["buckets"][bucket] == 1
    if days_overdue:
        assert ageing["overdue_actions"][0]["days_overdue"] == days_overdue


def test_worked_merge_table_by_isolated_months(seeded: Runner, db_path: Path) -> None:
    crew(seeded)
    crew(seeded, "CR-02")
    # Each month: (shifts [(crew, start hour, end hour)], merged seconds).
    cases = [
        ([("CR-01", 8, 16)], 8 * 3600),
        ([("CR-01", 8, 16), ("CR-01", 16, 20)], 12 * 3600),
        ([("CR-01", 8, 16), ("CR-01", 12, 20)], 12 * 3600),
        ([("CR-01", 8, 20), ("CR-01", 10, 12)], 12 * 3600),
        ([("CR-01", 8, 12), ("CR-01", 13, 17)], 8 * 3600),
        ([("CR-01", 8, 16), ("CR-02", 8, 16)], 16 * 3600),
        ([("CR-01", 8, 16), ("CR-02", 12, 20)], 16 * 3600),
        ([("CR-01", 0, 24)], 24 * 3600),
        ([("CR-01", 8, 9), ("CR-01", 9, 10), ("CR-01", 10, 11)], 3 * 3600),
        ([("CR-01", 8, 18), ("CR-01", 9, 10), ("CR-02", 9, 10)], 11 * 3600),
    ]
    for index, (shifts, _seconds) in enumerate(cases):
        month = index + 1
        for sub, (crew_code, start_hour, end_hour) in enumerate(shifts):
            end_day = 3 if end_hour == 24 else 2
            insert_shift(
                db_path,
                f"SH-{index:02d}-{sub}",
                f"2026-{month:02d}-02T{start_hour:02d}:00:00Z",
                f"2026-{month:02d}-{end_day:02d}T{end_hour % 24:02d}:00:00Z",
                crew_code=crew_code,
            )
    for index, (_shifts, seconds) in enumerate(cases):
        month = index + 1
        status, report, _ = trend(seeded, (f"2026-{month:02d}-01", f"2026-{month:02d}-28"))
        assert status == 0
        assert report["worked_seconds"] == seconds
        assert month_row(report, f"2026-{month:02d}")["worked_seconds"] == seconds


def test_incident_cube_month_site_severity(seeded: Runner) -> None:
    add_site(seeded)
    sites = ["SITE-01", "SITE-02"]
    expected_month: dict[str, int] = {}
    expected_site: dict[str, int] = {site: 0 for site in sites}
    expected_severity: dict[str, int] = {severity: 0 for severity in SEVERITIES}
    index = 0
    for month in (1, 2, 3):
        for site in sites:
            for severity in SEVERITIES:
                count = (month + sites.index(site) + SEVERITIES.index(severity)) % 3
                for _ in range(count):
                    incident(
                        seeded,
                        f"INC-{index:03d}",
                        site=site,
                        severity=severity,
                        kind=KINDS[index % len(KINDS)],
                        occurred=f"2026-{month:02d}-15T09:00:00Z",
                    )
                    index += 1
                label = f"2026-{month:02d}"
                expected_month[label] = expected_month.get(label, 0) + count
                expected_site[site] += count
                expected_severity[severity] += count
    status, report, _ = trend(seeded)
    assert status == 0
    assert report["total"] == index
    for label, count in expected_month.items():
        assert month_row(report, label)["total"] == count
    for site, count in expected_site.items():
        assert site_row(report, site)["total"] == count
    assert report["by_severity"] == expected_severity
    assert sum(report["by_kind"].values()) == index


@pytest.mark.parametrize(
    ("first", "last", "days"),
    [
        ("2026-01-01", "2026-01-01", 1),
        ("2026-01-01", "2026-01-31", 31),
        ("2026-02-01", "2026-02-28", 28),
        ("2024-02-01", "2024-02-29", 29),
        ("2026-01-01", "2026-12-31", 365),
        ("2024-01-01", "2024-12-31", 366),
        ("2026-03-01", "2027-02-28", 365),
        ("2025-12-31", "2026-01-01", 2),
        ("2026-06-15", "2026-06-15", 1),
        ("2026-06-15", "2026-07-14", 30),
    ],
)
def test_window_day_counts(seeded: Runner, first: str, last: str, days: int) -> None:
    status, report, _ = trend(seeded, (first, last))
    assert status == 0
    assert report["window_days"] == days
    assert report["from"] == first
    assert report["to"] == last
    assert report["open_action_ageing"]["as_of"] == last


def test_generated_windows_over_one_dataset(seeded: Runner) -> None:
    rng = random.Random(7)
    records = []
    base = date(2026, 1, 1)
    for index in range(30):
        day = base + timedelta(days=rng.randint(0, 364))
        kind = rng.choice(KINDS)
        incident(
            seeded,
            f"INC-{index:02d}",
            kind=kind,
            severity=rng.choice(SEVERITIES),
            occurred=f"{day.isoformat()}T09:00:00Z",
        )
        records.append((day, kind))
    for _trial in range(25):
        start_offset = rng.randint(0, 300)
        span = rng.randint(0, 64)
        first = base + timedelta(days=start_offset)
        last = first + timedelta(days=span)
        status, report, _ = trend(seeded, (first.isoformat(), last.isoformat()))
        assert status == 0
        expected = [kind for day, kind in records if first <= day <= last]
        assert report["total"] == len(expected)
        assert report["near_miss"] == expected.count("near_miss")
        assert report["injury"] == expected.count("injury")
        assert sum(row["total"] for row in report["by_month"]) == len(expected)
        assert report["window_days"] == span + 1


def test_generated_ageing_windows_over_one_dataset(seeded: Runner) -> None:
    rng = random.Random(11)
    incident(seeded, "INC-01", occurred="2025-06-01T09:00:00Z")
    base = date(2026, 1, 1)
    dues = []
    for index in range(30):
        due = base + timedelta(days=rng.randint(-60, 300))
        action(seeded, f"ACT-{index:02d}", "INC-01", due=due.isoformat())
        dues.append(due)
    for _trial in range(20):
        last = base + timedelta(days=rng.randint(0, 364))
        status, report, _ = trend(seeded, ("2026-01-01", last.isoformat()))
        ageing = report["open_action_ageing"]
        assert ageing["open"] == 30
        assert ageing["as_of"] == last.isoformat()
        expected_overdue = sorted(
            (due for due in dues if due < last),
            key=lambda due: (-(last - due).days, due),
        )
        assert ageing["overdue"] == len(expected_overdue)
        assert status == (1 if expected_overdue else 0)
        for bucket in ("current", "1_7", "8_30", "31_90", "over_90"):
            assert ageing["buckets"][bucket] == sum(
                1 for due in dues if _oracle_bucket((last - due).days) == bucket
            )
        if expected_overdue:
            assert ageing["max_days_overdue"] == (last - min(dues)).days


def test_owner_and_severity_ride_along_on_overdue_rows(seeded: Runner) -> None:
    add_site(seeded)
    incident(seeded, "INC-01", severity="critical", kind="injury")
    incident(seeded, "INC-02", site="SITE-02", severity="major")
    action(seeded, "ACT-01", "INC-01", due="2026-03-10", owner="alice")
    action(seeded, "ACT-02", "INC-02", due="2026-03-20", owner="bob")
    status, report, _ = trend(seeded)
    assert status == 1
    rows = report["open_action_ageing"]["overdue_actions"]
    assert rows[0]["owner"] == "alice"
    assert rows[0]["severity"] == "critical"
    assert rows[0]["site"] == "SITE-01"
    assert rows[1]["owner"] == "bob"
    assert rows[1]["severity"] == "major"
    assert rows[1]["site"] == "SITE-02"
    assert rows[1]["incident"] == "INC-02"


@pytest.mark.parametrize("kind", KINDS)
def test_kind_month_placement(seeded: Runner, kind: str) -> None:
    for month in (1, 2, 3):
        for sub in range(month):
            incident(
                seeded,
                f"INC-{month}-{sub}",
                kind=kind,
                occurred=f"2026-{month:02d}-10T09:00:00Z",
            )
    status, report, _ = trend(seeded)
    assert status == 0
    assert report["by_kind"][kind] == 6
    for month in (1, 2, 3):
        row = month_row(report, f"2026-{month:02d}")
        assert row["total"] == month
        assert row["by_kind"][kind] == month


@pytest.mark.parametrize("severity", SEVERITIES)
def test_severity_site_placement(seeded: Runner, severity: str) -> None:
    add_site(seeded)
    incident(seeded, "INC-01", severity=severity)
    incident(seeded, "INC-02", severity=severity)
    incident(seeded, "INC-03", site="SITE-02", severity=severity)
    status, report, _ = trend(seeded)
    assert status == 0
    assert report["by_severity"][severity] == 3
    assert site_row(report, "SITE-01")["by_severity"][severity] == 2
    assert site_row(report, "SITE-02")["by_severity"][severity] == 1


def test_near_miss_share_of_trend(seeded: Runner) -> None:
    for index in range(6):
        incident(seeded, f"INC-NM-{index}", kind="near_miss")
    for index in range(2):
        incident(seeded, f"INC-INJ-{index}", kind="injury")
    incident(seeded, "INC-EQ-0", kind="equipment")
    incident(seeded, "INC-ENV-0", kind="environmental")
    status, report, _ = trend(seeded)
    assert status == 0
    assert report["total"] == 10
    assert report["near_miss"] == 6
    assert report["injury"] == 2
    assert report["by_kind"] == {
        "injury": 2,
        "near_miss": 6,
        "equipment": 1,
        "environmental": 1,
        "security": 0,
    }


def test_actions_on_closed_incidents_still_age_if_open(seeded: Runner) -> None:
    # An incident cannot close with open actions, so seed the state a
    # restore could produce and check ageing still sees the action.
    incident(seeded, "INC-01", occurred="2025-12-01T09:00:00Z")
    action(seeded, "ACT-01", "INC-01", due="2026-02-01")
    status, report, _ = trend(seeded)
    assert status == 1
    assert report["open_action_ageing"]["overdue"] == 1
    assert report["cohort_actions"]["total"] == 0


def test_report_keys_are_stable(seeded: Runner) -> None:
    incident(seeded, "INC-01")
    status, report, _ = trend(seeded)
    assert status == 0
    assert set(report) == {
        "from",
        "to",
        "site",
        "window_days",
        "total",
        "near_miss",
        "injury",
        "by_kind",
        "by_severity",
        "by_status",
        "open",
        "closed",
        "worked_seconds",
        "worked_hours",
        "rate_per_100k_hours",
        "injury_rate_per_100k_hours",
        "near_miss_rate_per_100k_hours",
        "by_month",
        "by_site",
        "cohort_actions",
        "open_action_ageing",
        "overdue_action_count",
        "has_overdue_actions",
    }
    assert set(report["by_month"][0]) == {
        "month",
        "total",
        "near_miss",
        "injury",
        "by_kind",
        "by_severity",
        "by_status",
        "open",
        "closed",
        "worked_seconds",
        "worked_hours",
        "rate_per_100k_hours",
        "injury_rate_per_100k_hours",
        "near_miss_rate_per_100k_hours",
    }
    assert set(report["by_site"][0]) == {
        "site",
        "total",
        "near_miss",
        "injury",
        "by_kind",
        "by_severity",
        "by_status",
        "open",
        "closed",
        "worked_seconds",
        "worked_hours",
        "rate_per_100k_hours",
        "injury_rate_per_100k_hours",
        "near_miss_rate_per_100k_hours",
    }


def test_quiet_month_between_busy_months_reads_zero(seeded: Runner) -> None:
    incident(seeded, "INC-JAN", occurred="2026-01-15T09:00:00Z", kind="injury")
    incident(seeded, "INC-MAR", occurred="2026-03-15T09:00:00Z")
    incident(seeded, "INC-MAR-2", occurred="2026-03-16T09:00:00Z")
    status, report, text = trend(seeded, WINDOW, as_json=False)
    assert status == 0
    february = month_row(report, "2026-02") if report else None
    assert february is None or february["total"] == 0
    assert "2026-02: 0 incidents" in text
    status, report, _ = trend(seeded)
    assert status == 0
    assert [row["total"] for row in report["by_month"]] == [1, 0, 2]


def test_worsening_trend_is_visible_month_over_month(seeded: Runner) -> None:
    plan = {"2026-01": 1, "2026-02": 2, "2026-03": 4}
    index = 0
    for label, count in plan.items():
        for _ in range(count):
            incident(
                seeded,
                f"INC-{index:02d}",
                kind="injury" if index % 2 else "near_miss",
                severity=SEVERITIES[min(index, 2)],
                occurred=f"{label}-10T09:00:00Z",
            )
            index += 1
    status, report, _ = trend(seeded)
    assert status == 0
    assert [row["total"] for row in report["by_month"]] == [1, 2, 4]
    assert report["total"] == 7
    assert month_row(report, "2026-03")["by_severity"]["critical"] >= 1
