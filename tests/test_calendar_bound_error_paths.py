"""Calendar-bound error paths for instants and month arithmetic.

Round 123 probing found three raw-overflow leaks at the calendar
ends: ``trailing_instant_bound`` with a negative age near
9999-12-31, ``format_instant`` converting an aware instant whose
UTC form leaves the calendar, and ``format_instant`` silently
reading a naive instant as local time. The bound helpers now cap
or refuse with typed errors; the month/horizon arithmetic around
them is pinned at both ends so the caps stay exact.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from fractions import Fraction

import pytest

from solvara import timeutil, validity
from solvara.errors import ValidationError

UTC = timezone.utc
MAX_STAMP = "9999-12-31T23:59:59Z"
MIN_STAMP = "0001-01-01T00:00:00Z"


@pytest.mark.parametrize(
    ("moment", "seconds", "expected"),
    [
        # Negative age: bound after the moment, capped at the last
        # representable stamp instead of overflowing.
        (datetime(9999, 12, 31, 23, 59, 59, tzinfo=UTC), -1, MAX_STAMP),
        (datetime(9999, 12, 31, 23, 59, 59, tzinfo=UTC), -86_400, MAX_STAMP),
        (datetime(9999, 12, 31, tzinfo=UTC), -(10**18), MAX_STAMP),
        (datetime(2026, 1, 1, tzinfo=UTC), -(10**18), MAX_STAMP),
        (datetime(2026, 1, 1, tzinfo=UTC), -3_600, "2026-01-01T01:00:00Z"),
        (datetime(2026, 1, 1, tzinfo=UTC), -86_400, "2026-01-02T00:00:00Z"),
        (datetime(1, 1, 1, tzinfo=UTC), -1, "0001-01-01T00:00:01Z"),
        (datetime(9999, 12, 31, 23, 59, 58, tzinfo=UTC), -1, MAX_STAMP),
        (datetime(9999, 12, 31, 23, 59, 58, tzinfo=UTC), -2, MAX_STAMP),
        # Zero age is the moment itself at both ends.
        (datetime(1, 1, 1, tzinfo=UTC), 0, MIN_STAMP),
        (datetime(9999, 12, 31, 23, 59, 59, tzinfo=UTC), 0, MAX_STAMP),
        # Positive age past the floor is the empty bound.
        (datetime(1, 1, 1, tzinfo=UTC), 1, ""),
        (datetime(2026, 1, 1, tzinfo=UTC), 10**18, ""),
    ],
)
def test_trailing_instant_bound_both_directions(
    moment: datetime, seconds: int, expected: str
) -> None:
    assert timeutil.trailing_instant_bound(moment, seconds) == expected


def test_trailing_instant_bound_cap_is_exact_for_stored_stamps() -> None:
    # Every stored stamp sorts at or before the capped bound, so a
    # stale compare against it matches everything, exactly as the
    # unrepresentable true bound would.
    bound = timeutil.trailing_instant_bound(datetime(9999, 12, 31, tzinfo=UTC), -(10**9))
    assert bound == MAX_STAMP
    for stamp in (MIN_STAMP, "2026-06-15T12:00:00Z", MAX_STAMP):
        assert stamp <= bound


def test_trailing_instant_bound_microsecond_moment() -> None:
    moment = datetime(9999, 12, 31, 23, 59, 59, 500_000, tzinfo=UTC)
    assert timeutil.trailing_instant_bound(moment, -1) == MAX_STAMP
    assert timeutil.trailing_instant_bound(moment, 1) == "9999-12-31T23:59:58Z"
    floor = datetime(1, 1, 1, 0, 0, 0, 500_000, tzinfo=UTC)
    assert timeutil.trailing_instant_bound(floor, 1) == ""


@pytest.mark.parametrize(
    "moment",
    [
        datetime(2026, 1, 1),
        datetime(1, 1, 1),
        datetime(9999, 12, 31, 23, 59, 59),
        datetime(2026, 6, 15, 12, 30, 45, 123_456),
    ],
)
def test_format_instant_refuses_naive_instants(moment: datetime) -> None:
    with pytest.raises(ValidationError) as caught:
        timeutil.format_instant(moment)
    assert caught.value.code == "naive_timestamp"
    assert caught.value.exit_status == 2


@pytest.mark.parametrize(
    "moment",
    [
        # UTC form falls in year 10000 / year 0: unrepresentable.
        datetime(9999, 12, 31, 23, 59, tzinfo=timezone(timedelta(hours=-5))),
        datetime(9999, 12, 31, 20, 0, tzinfo=timezone(timedelta(hours=-5))),
        datetime(1, 1, 1, 0, 30, tzinfo=timezone(timedelta(hours=5))),
        datetime(1, 1, 1, 4, 59, tzinfo=timezone(timedelta(hours=5))),
    ],
)
def test_format_instant_offset_conversion_out_of_range(moment: datetime) -> None:
    with pytest.raises(ValidationError) as caught:
        timeutil.format_instant(moment)
    assert caught.value.code == "out_of_range"


@pytest.mark.parametrize(
    ("moment", "expected"),
    [
        (datetime(9999, 12, 31, 18, 59, 59, tzinfo=timezone(timedelta(hours=-5))), MAX_STAMP),
        (datetime(1, 1, 1, 5, 0, tzinfo=timezone(timedelta(hours=5))), MIN_STAMP),
        (
            datetime(2026, 1, 1, 5, 30, tzinfo=timezone(timedelta(hours=5, minutes=30))),
            "2026-01-01T00:00:00Z",
        ),
        (
            datetime(2026, 1, 1, 0, 0, tzinfo=timezone(timedelta(hours=-5))),
            "2026-01-01T05:00:00Z",
        ),
    ],
)
def test_format_instant_offset_conversion_at_edges(moment: datetime, expected: str) -> None:
    assert timeutil.format_instant(moment) == expected


def test_trailing_bound_offset_moment_out_of_range_is_typed() -> None:
    moment = datetime(9999, 12, 31, 23, 59, tzinfo=timezone(timedelta(hours=-5)))
    with pytest.raises(ValidationError) as caught:
        timeutil.trailing_instant_bound(moment, 60)
    assert caught.value.code == "out_of_range"
    naive = datetime(2026, 1, 1)
    with pytest.raises(ValidationError) as caught:
        timeutil.trailing_instant_bound(naive, 60)
    assert caught.value.code == "naive_timestamp"


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("9999-12", "out_of_range"),
        ("0000-01", "bad_month"),
        ("0000-12", "bad_month"),
        ("9999-13", "bad_month"),
        ("2026-00", "bad_month"),
    ],
)
def test_parse_month_calendar_ends(text: str, code: str) -> None:
    # December 9999 has no representable half-open end, so the
    # window is refused rather than capped: callers store and
    # compare the end day, and a capped end would move it.
    with pytest.raises(ValidationError) as caught:
        timeutil.parse_month(text)
    assert caught.value.code == code


@pytest.mark.parametrize(
    ("text", "start", "end"),
    [
        ("0001-01", date(1, 1, 1), date(1, 2, 1)),
        ("9999-11", date(9999, 11, 1), date(9999, 12, 1)),
        ("2028-02", date(2028, 2, 1), date(2028, 3, 1)),
        ("2026-12", date(2026, 12, 1), date(2027, 1, 1)),
    ],
)
def test_parse_month_representable_windows(text: str, start: date, end: date) -> None:
    assert timeutil.parse_month(text) == (start, end)


@pytest.mark.parametrize(
    ("day", "days", "expected"),
    [
        (date.max, 0, date.max),
        (date.min, 0, date.min),
        (date(9999, 12, 30), 1, date.max),
        (date(1, 1, 2), -1, date.min),
        (date(2026, 2, 28), 1, date(2026, 3, 1)),
        (date(2028, 2, 28), 1, date(2028, 2, 29)),
    ],
)
def test_shifted_day_exact_inside_calendar(day: date, days: int, expected: date) -> None:
    assert timeutil.shifted_day(day, days) == expected


@pytest.mark.parametrize(
    ("day", "days"),
    [
        (date.max, 1),
        (date.min, -1),
        (date(2026, 1, 1), 10**18),
        (date(2026, 1, 1), -(10**18)),
        (date.max, 10**9),
        (date.min, -(10**9)),
    ],
)
def test_shifted_day_refuses_past_calendar_ends(day: date, days: int) -> None:
    with pytest.raises(ValidationError) as caught:
        timeutil.shifted_day(day, days, "due_on")
    assert caught.value.code == "out_of_range"
    assert "due_on" in caught.value.message


@pytest.mark.parametrize(
    ("start", "months"),
    [
        (date(2026, 1, 31), 1),
        (date(2026, 1, 31), 2),
        (date(2026, 3, 31), -1),
        (date(2028, 2, 29), 12),
        (date(2028, 2, 29), -12),
        (date(1, 1, 31), 1),
        (date(9999, 11, 30), 1),
        (date(2026, 6, 15), 0),
        (date(2026, 6, 15), 120),
        (date(2026, 6, 15), -120),
    ],
)
def test_add_months_days_matches_add_months(start: date, months: int) -> None:
    expected = (timeutil.add_months(start, months) - start).days
    assert timeutil.add_months_days(start, months) == expected


@pytest.mark.parametrize(
    ("start", "months", "expected"),
    [
        # Spans whose end date is unrepresentable stay exact.
        (date(9999, 12, 31), 1, 31),
        (date(9999, 12, 31), 12, 366),  # year 10000 is a leap year
        (date(9999, 1, 31), 12, 365),
        (date(1, 1, 1), -1, -31),
        (date(1, 3, 31), -2, -59),
    ],
)
def test_add_months_days_exact_past_ends(start: date, months: int, expected: int) -> None:
    assert timeutil.add_months_days(start, months) == expected


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        (date(9999, 1, 31), date(9999, 12, 31), 11),
        (date(1, 1, 31), date(1, 2, 28), 1),
        (date(2026, 2, 28), date(2026, 1, 31), -1),
        (date(2026, 1, 31), date(2026, 1, 31), 0),
        (date(1, 1, 1), date(9999, 12, 31), 119_987),
    ],
)
def test_whole_months_between_calendar_ends(start: date, end: date, expected: int) -> None:
    assert timeutil.whole_months_between(start, end) == expected


@pytest.mark.parametrize(
    ("day", "months", "expected"),
    [
        (date(9999, 12, 31), 1, date.max),
        (date(9999, 6, 15), 10**12, date.max),
        (date(1, 1, 1), -1, date.min),
        (date(2026, 6, 15), -(10**12), date.min),
        (date(9999, 11, 30), 1, date(9999, 12, 30)),
        (date(1, 2, 28), -1, date(1, 1, 28)),
    ],
)
def test_horizon_months_caps(day: date, months: int, expected: date) -> None:
    assert validity.horizon_months(day, months) == expected


@pytest.mark.parametrize(
    ("day", "days", "expected"),
    [
        (date.max, 1, date.max),
        (date.min, -1, date.min),
        (date(2026, 1, 1), 10**18, date.max),
        (date(2026, 1, 1), -(10**18), date.min),
        (date(9999, 12, 30), 1, date.max),
        (date(1, 1, 2), -1, date.min),
    ],
)
def test_horizon_day_caps(day: date, days: int, expected: date) -> None:
    assert validity.horizon_day(day, days) == expected


@pytest.mark.parametrize(
    ("base", "bp", "years"),
    [
        (100_000, 250, 3),
        (99_999, 1, 10),
        (50_000, -100, 5),
        (123_456, 999, 7),
        (100, 1, 100),
    ],
)
def test_escalated_annual_cents_matches_exact_fraction(base: int, bp: int, years: int) -> None:
    exact = Fraction(base * (10_000 + bp) ** years, 10_000**years)
    # Half-up to whole cents, computed independently of half_up_div.
    expected = (exact.numerator * 2 + exact.denominator) // (2 * exact.denominator)
    assert validity.escalated_annual_cents(base, bp, years) == expected


@pytest.mark.parametrize(
    ("start", "as_of", "expected"),
    [
        (date(1, 1, 1), date(9999, 12, 31), 9998),
        (date(2026, 2, 28), date(2027, 2, 28), 1),
        (date(2026, 6, 15), date(2026, 6, 14), 0),
        (date(9999, 12, 31), date(9999, 12, 31), 0),
    ],
)
def test_completed_years_calendar_ends(start: date, as_of: date, expected: int) -> None:
    assert validity.completed_years(start, as_of) == expected


def test_day_bounds_at_calendar_floor() -> None:
    start, end = timeutil.day_bounds(date.min)
    assert start == datetime(1, 1, 1, tzinfo=UTC)
    assert end == datetime(1, 1, 2, tzinfo=UTC)
    assert timeutil.day_start(date.max) == datetime(9999, 12, 31, tzinfo=UTC)


def test_window_stamps_at_calendar_ceiling() -> None:
    start = datetime(9999, 12, 31, 23, 0, tzinfo=UTC)
    end = datetime(9999, 12, 31, 23, 59, 59, tzinfo=UTC)
    assert timeutil.window_stamps(start, end) == (
        "9999-12-31T23:00:00Z",
        MAX_STAMP,
    )
    with pytest.raises(ValidationError) as caught:
        timeutil.window_stamps(end, start)
    assert caught.value.code == "bad_period"
