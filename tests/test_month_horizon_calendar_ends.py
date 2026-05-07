"""Month-granularity horizons and period windows at both calendar ends.

BESS drill, wind-recycling life/warranty and land survey-recency
horizons added months with ``add_months`` directly, so an as-of day
in year 1 or near 9999-12-31 raised ``out_of_range`` instead of
classifying by a capped bound; they now share
``validity.horizon_months``. Contract billing windows truncate at
``date.max`` instead of overflowing on the window after the last
one, the lease rent schedule pro-rates a final period ending at
``date.max`` by its true full-period span even when the full end
falls in year 10000, and planning occurrence generation terminates
exactly at the ceiling for day and month intervals alike -- no
spurious occurrence capped onto 9999-12-31.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest

from solvara import bessfire_reports, contracts, land_reports, leases, windrec_reports
from solvara.planning_occurrences import due_dates
from solvara.store import Store
from solvara.timeutil import add_months_days
from solvara.validity import horizon_months

MAX_DAY = "9999-12-31"


@pytest.fixture(scope="module")
def empty_store(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Store]:
    path: Path = tmp_path_factory.mktemp("month-horizon") / "empty.db"
    with Store(path) as store:
        store.migrate()
        yield store


@pytest.mark.parametrize(
    ("day", "months", "expected"),
    [
        (date(2026, 1, 31), 1, date(2026, 2, 28)),
        (date(2026, 1, 31), -1, date(2025, 12, 31)),
        (date(9999, 6, 1), 60, date.max),
        (date(9999, 12, 1), 0, date(9999, 12, 1)),
        (date.max, 12, date.max),
        (date(1, 6, 1), -12, date.min),
        (date.min, -1, date.min),
        (date(2026, 1, 1), 10**9, date.max),
        (date(2026, 1, 1), -(10**9), date.min),
    ],
)
def test_horizon_months_table(day: date, months: int, expected: date) -> None:
    assert horizon_months(day, months) == expected


@pytest.mark.parametrize(
    ("day", "months", "expected"),
    [
        (date(2028, 1, 31), 1, 29),
        (date(9999, 1, 31), 1, 28),
        (date(9999, 12, 1), 1, 31),
        (date(9999, 12, 31), 12, 366),
        (date(2026, 3, 1), 1, 31),
        (date(2026, 3, 1), -1, -28),
    ],
)
def test_add_months_days_exact_past_ceiling(day: date, months: int, expected: int) -> None:
    assert add_months_days(day, months) == expected


def test_empty_month_horizon_reports_at_both_ends(empty_store: Store) -> None:
    assert (
        bessfire_reports.enclosure_report(empty_store, as_of="0001-01-01")["enclosure_count"] == 0
    )
    assert bessfire_reports.enclosure_report(empty_store, as_of=MAX_DAY)["enclosure_count"] == 0
    assert windrec_reports.life_report(empty_store, as_of="9999-06-01")["horizon_on"] == MAX_DAY
    assert windrec_reports.warranty_report(empty_store, as_of=MAX_DAY)["warranty_count"] == 0
    recency = land_reports.survey_recency(empty_store, as_of=MAX_DAY, months=10**9)
    assert recency["parcel_count"] == 0


def test_period_windows_truncate_at_ceiling() -> None:
    assert contracts.period_windows(date(9999, 11, 15), date.max, "monthly") == [
        (date(9999, 11, 15), date(9999, 12, 15)),
        (date(9999, 12, 15), date.max),
    ]
    assert contracts.period_windows(date(9999, 12, 31), date.max, "annual") == []


def test_rent_schedule_final_period_ending_at_ceiling() -> None:
    row = {
        "starts_on": "9999-11-15",
        "ends_on": MAX_DAY,
        "annual_rent_cents": 1_200_000,
        "rent_escalation_bp": 0,
        "payment_frequency": "monthly",
    }
    schedule = leases.rent_schedule(row)  # type: ignore[arg-type]
    # Full November period, then 16 of the 31 days of the December
    # period whose full end (10000-01-15) is unrepresentable.
    assert [item["amount_cents"] for item in schedule] == [100_000, 51_613]
    assert schedule[-1]["period_end"] == MAX_DAY


def _plan(**over: object) -> dict:  # type: ignore[type-arg]
    plan: dict = {  # type: ignore[type-arg]
        "code": "PLAN-01",
        "starts_on": "9999-12-01",
        "ends_on": None,
        "interval_months": None,
        "interval_days": 10,
    }
    plan.update(over)
    return plan


def test_planning_day_interval_terminates_at_ceiling() -> None:
    assert due_dates(_plan(), date.max) == [  # type: ignore[arg-type]
        date(9999, 12, 1),
        date(9999, 12, 11),
        date(9999, 12, 21),
        date.max,
    ]


def test_planning_month_interval_no_spurious_capped_occurrence() -> None:
    plan = _plan(starts_on="9999-10-31", interval_months=1, interval_days=None)
    assert due_dates(plan, date.max) == [  # type: ignore[arg-type]
        date(9999, 10, 31),
        date(9999, 11, 30),
        date.max,
    ]


def test_planning_huge_day_interval_yields_start_only() -> None:
    plan = _plan(starts_on="2026-01-01", interval_days=10**12)
    assert due_dates(plan, date.max) == [date(2026, 1, 1)]  # type: ignore[arg-type]
