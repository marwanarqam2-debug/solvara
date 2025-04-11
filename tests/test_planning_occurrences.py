"""Plan occurrence depth: due-date arithmetic, generation, skipping.

Month intervals anchor on the plan start day so a monthly plan
starting on the 31st never drifts (Jan 31, Feb 28, Mar 31), the
plan end and the horizon both cap the series inclusively, and the
366-occurrence ceiling is exact. Generation materialises work
orders idempotently; skipping cancels the work order so compliance
still sees the cancellation, and only open occurrences can skip.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from solvara import planning_occurrences
from solvara.errors import ConflictError, NotFoundError, ValidationError
from solvara.store import Row, Store
from tests.conftest import Runner, ok


def _row(**over: object) -> Row:
    row: Row = {
        "code": "PM-01",
        "starts_on": "2026-01-31",
        "ends_on": None,
        "interval_months": 1,
        "interval_days": None,
    }
    row.update(over)
    return row


def test_due_dates_month_anchor_never_drifts() -> None:
    monthly = planning_occurrences.due_dates(_row(), date(2026, 4, 30))
    assert monthly == [
        date(2026, 1, 31),
        date(2026, 2, 28),  # clamped, but March returns to the 31st
        date(2026, 3, 31),
        date(2026, 4, 30),
    ]
    # One day short of the April due date drops exactly that date.
    assert planning_occurrences.due_dates(_row(), date(2026, 4, 29)) == monthly[:3]
    # Leap years clamp to Feb 29 and still re-anchor in March.
    leap = planning_occurrences.due_dates(_row(starts_on="2024-01-31"), date(2024, 3, 31))
    assert leap == [date(2024, 1, 31), date(2024, 2, 29), date(2024, 3, 31)]
    quarterly = planning_occurrences.due_dates(_row(interval_months=3), date(2026, 12, 31))
    assert quarterly == [
        date(2026, 1, 31),
        date(2026, 4, 30),
        date(2026, 7, 31),
        date(2026, 10, 31),
    ]


def test_due_dates_day_interval_end_cap_and_empty() -> None:
    weekly = _row(
        starts_on="2026-01-05",
        ends_on="2026-01-26",
        interval_months=None,
        interval_days=7,
    )
    # The plan end caps the series even under a far horizon, and the
    # end date itself is an occurrence.
    assert planning_occurrences.due_dates(weekly, date(2026, 12, 31)) == [
        date(2026, 1, 5),
        date(2026, 1, 12),
        date(2026, 1, 19),
        date(2026, 1, 26),
    ]
    # A horizon before the start, or an end before the start, is empty.
    assert planning_occurrences.due_dates(weekly, date(2026, 1, 4)) == []
    assert planning_occurrences.due_dates(_row(ends_on="2026-01-01"), date(2026, 12, 31)) == []
    # Horizon exactly on the start yields the single first occurrence.
    assert planning_occurrences.due_dates(_row(), date(2026, 1, 31)) == [date(2026, 1, 31)]


def test_due_dates_occurrence_ceiling_is_exact() -> None:
    daily = _row(starts_on="2026-01-01", interval_months=None, interval_days=1)
    # 2026 is not a leap year: Jan 1 2026 through Jan 1 2027 is 366.
    assert len(planning_occurrences.due_dates(daily, date(2027, 1, 1))) == 366
    with pytest.raises(ValidationError) as too_many:
        planning_occurrences.due_dates(daily, date(2027, 1, 2))
    assert too_many.value.code == "horizon_too_large"
    assert "PM-01" in too_many.value.message


def _plan(run: Runner, code: str = "PM-01", extra: str = "") -> None:
    ok(
        run,
        f"plan add {code} --asset PV-01 --title QuarterlyInspection"
        " --starts-on 2026-01-31 --interval-months 3 --lead-days 14"
        f" --estimated-hours 4.5 --assigned-to tech.a {extra}".strip(),
    )


def test_generate_idempotent_lead_time_and_work_fields(seeded: Runner, db_path: Path) -> None:
    _plan(seeded, extra="--priority high --requires-permit")
    with Store(db_path) as store:
        # A horizon before the first due date creates nothing.
        empty = planning_occurrences.generate_occurrences(
            store, "ops.lead", "PM-01", horizon_end="2026-01-30"
        )
        assert empty["created"] == [] and empty["existing_count"] == 0
        made = planning_occurrences.generate_occurrences(
            store, "ops.lead", "PM-01", horizon_end="2026-07-31"
        )
        again = planning_occurrences.generate_occurrences(
            store, "ops.lead", "PM-01", horizon_end="2026-12-31"
        )
    assert made["created"] == ["PM-01-260131", "PM-01-260430", "PM-01-260731"]
    assert made["created_count"] == 3 and made["existing_count"] == 0
    # Extending the horizon adds only the missing occurrence.
    assert again["created"] == ["PM-01-261031"] and again["existing_count"] == 3
    work = ok(seeded, "work show PM-01-260430")["work_order"]
    assert work["kind"] == "preventive" and work["priority"] == "high"
    assert work["requires_permit"] is True and work["assigned_to"] == "tech.a"
    # Lead days pull the scheduled start before the due date.
    assert work["scheduled_start"] == "2026-04-16T00:00:00Z"
    assert work["scheduled_end"] == "2026-04-30T00:00:00Z"
    audit = ok(seeded, "audit --entity maintenance_plan --code PM-01")["audit"]
    generates = [e for e in audit if e["action"] == "plan.generate"]
    assert len(generates) == 2  # the empty generation wrote no audit


def test_generate_refusals_paused_unknown_and_clash(seeded: Runner, db_path: Path) -> None:
    _plan(seeded)
    ok(seeded, "plan status PM-01 paused")
    with Store(db_path) as store:
        with pytest.raises(ConflictError) as paused:
            planning_occurrences.generate_occurrences(
                store, "ops.lead", "PM-01", horizon_end="2026-12-31"
            )
        assert paused.value.code == "plan_not_active"
        with pytest.raises(NotFoundError) as missing:
            planning_occurrences.generate_occurrences(
                store, "ops.lead", "PM-99", horizon_end="2026-12-31"
            )
        assert missing.value.code == "maintenance_plan_not_found"
        with pytest.raises(ValidationError) as bad_day:
            planning_occurrences.generate_occurrences(
                store, "ops.lead", "PM-01", horizon_end="31-12-2026"
            )
        assert bad_day.value.code == "bad_date"
    ok(seeded, "plan status PM-01 active")
    # A squatter work order on a generated code blocks generation and
    # the whole transaction rolls back: no occurrence is recorded.
    ok(seeded, "work add PM-01-260430 --asset PV-01 --title Squatter")
    with Store(db_path) as store:
        with pytest.raises(ConflictError) as clash:
            planning_occurrences.generate_occurrences(
                store, "ops.lead", "PM-01", horizon_end="2026-12-31"
            )
        assert clash.value.code == "code_clash"
    shown = ok(seeded, "plan show PM-01")["plan"]
    assert shown["occurrences"] == 0


def test_skip_open_only_and_unknown_occurrence(seeded: Runner, db_path: Path) -> None:
    _plan(seeded)
    with Store(db_path) as store:
        planning_occurrences.generate_occurrences(
            store, "ops.lead", "PM-01", horizon_end="2026-12-31"
        )
        skipped = planning_occurrences.skip_occurrence(store, "ops.lead", "PM-01-260131")
        assert skipped == {
            "plan": "PM-01",
            "work_order": "PM-01-260131",
            "due_on": "2026-01-31",
            "status": "cancelled",
        }
        with pytest.raises(ConflictError) as again:
            planning_occurrences.skip_occurrence(store, "ops.lead", "PM-01-260131")
        assert again.value.code == "bad_transition"
        with pytest.raises(ValidationError) as unknown:
            planning_occurrences.skip_occurrence(store, "ops.lead", "WO-99")
        assert unknown.value.code == "not_an_occurrence"
    # Work already started must finish through the work lifecycle.
    ok(seeded, "work status PM-01-260430 in_progress")
    with Store(db_path) as store:
        with pytest.raises(ConflictError) as started:
            planning_occurrences.skip_occurrence(store, "ops.lead", "PM-01-260430")
        assert started.value.code == "bad_transition"
        assert "in_progress" in started.value.message
    audit = ok(seeded, "audit --entity maintenance_plan --code PM-01")["audit"]
    assert [e["action"] for e in audit].count("plan.skip") == 1
