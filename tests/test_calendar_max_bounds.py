"""Calendar-maximum bounds: capped, never raw OverflowError.

Round 126 fixed the remaining overflow paths the earlier calendar
rounds left: a negative-age trailing day bound, the widen-by-a-
second inclusive metering end at the last representable second,
and the second-life grade rank's raw KeyError.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from solvara import metering, performance
from solvara.errors import ValidationError
from solvara.secondlife_packs import GRADES, grade_for_soh, grade_rank
from solvara.timeutil import exclusive_end_stamp, parse_instant
from solvara.validity import trailing_bound
from tests.conftest import Runner, add_generation_meter, ok

MAX_SECOND = datetime(9999, 12, 31, 23, 59, 59, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    ("day", "days", "expected"),
    [
        (date(2026, 12, 25), 30, "2026-11-25"),
        (date(2026, 12, 25), 0, "2026-12-25"),
        (date(2026, 12, 25), -7, "2027-01-01"),
        (date.max, 0, "9999-12-31"),
        (date.max, -1, "9999-12-31"),
        (date.max, -(10**9), "9999-12-31"),
        (date(2026, 1, 1), -(10**9), "9999-12-31"),
        (date.min, 1, ""),
        (date.min, 10**9, ""),
        (date(2026, 1, 1), 10**9, ""),
    ],
)
def test_trailing_bound_caps_both_calendar_ends(day: date, days: int, expected: str) -> None:
    assert trailing_bound(day, days) == expected


@pytest.mark.parametrize(
    ("moment", "expected"),
    [
        ("2026-06-01T12:00:00Z", "2026-06-01T12:00:01Z"),
        ("2026-06-01T23:59:59Z", "2026-06-02T00:00:00Z"),
        ("2026-12-31T23:59:59Z", "2027-01-01T00:00:00Z"),
        ("9999-12-31T23:59:58Z", "9999-12-31T23:59:59Z"),
        ("9999-12-31T23:59:59Z", "9999-12-31T24:00:00Z"),
    ],
)
def test_exclusive_end_stamp(moment: str, expected: str) -> None:
    assert exclusive_end_stamp(parse_instant(moment)) == expected


def test_exclusive_end_stamp_sorts_after_every_stored_stamp() -> None:
    bound = exclusive_end_stamp(MAX_SECOND)
    assert bound > "9999-12-31T23:59:59Z"
    assert bound > "0001-01-01T00:00:00Z"


def seed_max_second_readings(run: Runner) -> None:
    add_generation_meter(run)
    ok(run, "reading add M-GEN-01 --at 9999-12-31T22:59:59Z --cumulative-kwh 0")
    ok(run, "reading add M-GEN-01 --at 9999-12-31T23:59:59Z --cumulative-kwh 720")


def test_inclusive_metering_end_at_calendar_max(seeded: Runner, db_path: Path) -> None:
    seed_max_second_readings(seeded)
    from solvara.store import Store

    start = parse_instant("9999-12-31T22:59:59Z")
    with Store(db_path) as store:
        inclusive = metering.intervals_between(
            store,
            site_code="SITE-01",
            kind="generation",
            start=start,
            end=MAX_SECOND,
            end_inclusive=True,
        )
        exclusive = metering.intervals_between(
            store,
            site_code="SITE-01",
            kind="generation",
            start=start,
            end=MAX_SECOND,
        )
        actual_wh, intervals, partial = performance.actual_generation(
            store, start, MAX_SECOND, site_code="SITE-01"
        )
    assert [row["energy_wh"] for row in inclusive] == [720_000]
    assert exclusive == []
    assert (actual_wh, intervals, partial) == (720_000, 1, False)


def test_inclusive_asset_metering_end_at_calendar_max(seeded: Runner, db_path: Path) -> None:
    seed_max_second_readings(seeded)
    from solvara.store import Store

    start = parse_instant("9999-12-31T22:59:59Z")
    with Store(db_path) as store:
        rows = metering.asset_intervals_between(
            store,
            asset_code="PV-01",
            kind="generation",
            start=start,
            end=MAX_SECOND,
            end_inclusive=True,
        )
    assert [row["ends_at"] for row in rows] == ["9999-12-31T23:59:59Z"]


@pytest.mark.parametrize(
    ("soh_bp", "grade"),
    [
        (10_000, "A"),
        (8_000, "A"),
        (7_999, "B"),
        (7_000, "B"),
        (6_999, "C"),
        (6_000, "C"),
        (5_999, "D"),
        (5_000, "D"),
        (4_999, "reject"),
        (0, "reject"),
    ],
)
def test_grade_for_soh_bands(soh_bp: int, grade: str) -> None:
    assert grade_for_soh(soh_bp) == grade


def test_grade_rank_order_and_typed_refusal() -> None:
    assert [grade_rank(grade) for grade in GRADES] == [4, 3, 2, 1, 0]
    for bad in ("X", "", "a", "REJECT"):
        with pytest.raises(ValidationError) as caught:
            grade_rank(bad)
        assert caught.value.code == "bad_choice" or "grade" in caught.value.message
