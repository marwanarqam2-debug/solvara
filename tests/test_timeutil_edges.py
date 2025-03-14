"""Time handling edges beyond test_timeutil_validate: month anchoring
and clamping, half-open windows, optional filters, and the refusal
codes for naive, malformed and out-of-range input."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from solvara.errors import ValidationError
from solvara.timeutil import (
    UTC,
    add_months,
    date_or_today,
    day_bounds,
    day_or_today,
    day_window,
    format_instant,
    now_stamp,
    now_utc,
    optional_day,
    optional_stamp,
    overlap_seconds,
    overlaps,
    parse_day,
    parse_instant,
    parse_month,
    period_seconds,
    require_period,
    today_iso,
    whole_months_between,
    window_stamps,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"),
        ("2026-01-01T00:00:00z", "2026-01-01T00:00:00Z"),
        ("2026-01-01T05:30:00+05:30", "2026-01-01T00:00:00Z"),
        ("2025-12-31T19:00:00-05:00", "2026-01-01T00:00:00Z"),
        (" 2026-06-15T12:00:00+02:00 ", "2026-06-15T10:00:00Z"),
        ("2026-01-01T00:00:00.500000Z", "2026-01-01T00:00:00Z"),
        ("2028-02-29T23:59:59Z", "2028-02-29T23:59:59Z"),
    ],
)
def test_parse_instant_normalises_offsets(text: str, expected: str) -> None:
    moment = parse_instant(text)
    assert moment.tzinfo == UTC
    assert format_instant(moment) == expected


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("2026-01-01T00:00:00", "naive_timestamp"),
        ("2026-01-01", "naive_timestamp"),
        ("not-a-time", "bad_timestamp"),
        ("2026-13-01T00:00:00Z", "bad_timestamp"),
        ("2026-01-01T25:00:00Z", "bad_timestamp"),
        ("", "bad_timestamp"),
        ("9999-12-31T23:00:00-05:00", "out_of_range"),
    ],
)
def test_parse_instant_refusals(text: str, code: str) -> None:
    with pytest.raises(ValidationError) as exc:
        parse_instant(text, "starts_at")
    assert exc.value.code == code
    assert "starts_at" in exc.value.message


def test_format_instant_converts_aware_moments() -> None:
    plus_two = timezone(timedelta(hours=2))
    moment = datetime(2026, 1, 1, 2, 0, 0, tzinfo=plus_two)
    assert format_instant(moment) == "2026-01-01T00:00:00Z"
    assert format_instant(datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC)) == (
        "2026-12-31T23:59:59Z"
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2026-01-01", date(2026, 1, 1)),
        (" 2028-02-29 ", date(2028, 2, 29)),
        ("9999-12-31", date(9999, 12, 31)),
        ("20260101", date(2026, 1, 1)),  # ISO basic format is accepted
    ],
)
def test_parse_day_valid(text: str, expected: date) -> None:
    assert parse_day(text) == expected


@pytest.mark.parametrize("text", ["2026-02-29", "2026-13-01", "01/01/2026", "", "2026-1-1"])
def test_parse_day_refusals(text: str) -> None:
    with pytest.raises(ValidationError) as exc:
        parse_day(text, "valid_from")
    assert exc.value.code == "bad_date"
    assert "valid_from" in exc.value.message


def test_day_bounds_is_half_open_utc_day() -> None:
    start, end = day_bounds(date(2026, 1, 31))
    assert format_instant(start) == "2026-01-31T00:00:00Z"
    assert format_instant(end) == "2026-02-01T00:00:00Z"
    assert period_seconds(start, end) == 86_400
    start, end = day_bounds(date(2028, 2, 29))
    assert format_instant(end) == "2028-03-01T00:00:00Z"


def test_day_bounds_refuses_overflow_day() -> None:
    with pytest.raises(ValidationError) as exc:
        day_bounds(date(9999, 12, 31))
    assert exc.value.code == "out_of_range"


def test_require_period_and_window_stamps() -> None:
    start = parse_instant("2026-01-01T00:00:00+01:00")
    end = parse_instant("2026-01-02T00:00:00Z")
    require_period(start, end)
    assert window_stamps(start, end) == ("2025-12-31T23:00:00Z", "2026-01-02T00:00:00Z")
    for bad_end in (start, start - timedelta(seconds=1)):
        with pytest.raises(ValidationError) as exc:
            require_period(start, bad_end, "outage")
        assert exc.value.code == "bad_period"
        assert "outage" in exc.value.message
        with pytest.raises(ValidationError):
            window_stamps(start, bad_end)


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        # (a_start, a_end), (b_start, b_end) as hours from midnight.
        ((0, 6), (6, 12), False),  # touching half-open windows
        ((6, 12), (0, 6), False),
        ((0, 6), (5, 12), True),
        ((0, 12), (3, 4), True),  # containment
        ((3, 4), (0, 12), True),
        ((0, 6), (7, 12), False),
        ((0, 6), (0, 6), True),  # identical
        ((0, 1), (2, 3), False),
    ],
)
def test_overlaps_half_open_table(a: tuple[int, int], b: tuple[int, int], expected: bool) -> None:
    base = datetime(2026, 1, 1, tzinfo=UTC)

    def at(hours: int) -> datetime:
        return base + timedelta(hours=hours)

    assert overlaps(at(a[0]), at(a[1]), at(b[0]), at(b[1])) is expected
    seconds = overlap_seconds(at(a[0]), at(a[1]), at(b[0]), at(b[1]))
    assert (seconds > 0) is expected


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        ((0, 12), (6, 18), 6 * 3600),
        ((0, 6), (6, 12), 0),
        ((0, 6), (7, 12), 0),
        ((0, 24), (3, 4), 3600),
        ((5, 5), (0, 24), 0),  # empty window overlaps nothing
    ],
)
def test_overlap_seconds_table(a: tuple[int, int], b: tuple[int, int], expected: int) -> None:
    base = datetime(2026, 1, 1, tzinfo=UTC)

    def at(hours: int) -> datetime:
        return base + timedelta(hours=hours)

    assert overlap_seconds(at(a[0]), at(a[1]), at(b[0]), at(b[1])) == expected
    # Symmetric in its two windows.
    assert overlap_seconds(at(b[0]), at(b[1]), at(a[0]), at(a[1])) == expected


def test_period_seconds_sign_and_scale() -> None:
    start = parse_instant("2026-01-01T00:00:00Z")
    assert period_seconds(start, start) == 0
    assert period_seconds(start, start + timedelta(days=31)) == 31 * 86_400
    assert period_seconds(start + timedelta(hours=1), start) == -3600


def test_optional_stamp_and_day_pass_none_through() -> None:
    assert optional_stamp(None, "from") is None
    assert optional_stamp("", "from") is None
    assert optional_stamp("2026-01-01T03:00:00+03:00", "from") == "2026-01-01T00:00:00Z"
    with pytest.raises(ValidationError) as exc:
        optional_stamp("2026-01-01T00:00:00", "from")
    assert exc.value.code == "naive_timestamp"
    assert optional_day(None) is None
    assert optional_day("") is None
    assert optional_day("2026-02-28") == "2026-02-28"
    with pytest.raises(ValidationError) as exc:
        optional_day("28-02-2026", "as_of")
    assert exc.value.code == "bad_date"


def test_day_window_order_checked_inclusive() -> None:
    assert day_window(None, None) == (None, None)
    assert day_window("2026-01-01", None) == ("2026-01-01", None)
    assert day_window(None, "2026-01-31") == (None, "2026-01-31")
    # Inclusive both ends: a single-day window is valid.
    assert day_window("2026-01-15", "2026-01-15") == ("2026-01-15", "2026-01-15")
    with pytest.raises(ValidationError) as exc:
        day_window("2026-02-01", "2026-01-31")
    assert exc.value.code == "bad_period"
    with pytest.raises(ValidationError):
        day_window("junk", None)


@pytest.mark.parametrize(
    ("start", "months", "expected"),
    [
        (date(2026, 1, 31), 1, date(2026, 2, 28)),  # clamped to month end
        (date(2026, 1, 31), 2, date(2026, 3, 31)),  # anchored, no drift
        (date(2028, 1, 31), 1, date(2028, 2, 29)),  # leap February
        (date(2026, 3, 31), -1, date(2026, 2, 28)),
        (date(2026, 3, 31), -2, date(2026, 1, 31)),
        (date(2026, 12, 15), 1, date(2027, 1, 15)),
        (date(2026, 1, 15), -1, date(2025, 12, 15)),
        (date(2026, 1, 15), 12, date(2027, 1, 15)),
        (date(2026, 1, 15), 0, date(2026, 1, 15)),
        (date(2024, 2, 29), 12, date(2025, 2, 28)),
        (date(2024, 2, 29), 48, date(2028, 2, 29)),
        (date(2026, 10, 31), 4, date(2027, 2, 28)),
    ],
)
def test_add_months_anchored_and_clamped(start: date, months: int, expected: date) -> None:
    assert add_months(start, months) == expected


@pytest.mark.parametrize(
    ("start", "months"), [(date(9999, 12, 1), 1), (date(1, 1, 1), -1), (date(2026, 1, 1), 200_000)]
)
def test_add_months_out_of_range(start: date, months: int) -> None:
    with pytest.raises(ValidationError) as exc:
        add_months(start, months)
    assert exc.value.code == "out_of_range"


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        (date(2026, 1, 15), date(2026, 1, 15), 0),
        (date(2026, 1, 15), date(2026, 2, 14), 0),
        (date(2026, 1, 15), date(2026, 2, 15), 1),
        (date(2026, 1, 31), date(2026, 2, 28), 1),  # clamped anniversary
        (date(2026, 1, 31), date(2026, 3, 30), 1),
        (date(2026, 1, 31), date(2026, 3, 31), 2),
        (date(2026, 1, 1), date(2027, 1, 1), 12),
        (date(2026, 1, 1), date(2026, 12, 31), 11),
        (date(2024, 2, 29), date(2025, 2, 28), 12),
        (date(2026, 2, 15), date(2026, 1, 15), -1),  # negative before start
        (date(2026, 2, 14), date(2026, 1, 15), 0),
        (date(2027, 1, 1), date(2026, 1, 1), -12),
    ],
)
def test_whole_months_between_table(start: date, end: date, expected: int) -> None:
    assert whole_months_between(start, end) == expected
    # Antisymmetric: swapping negates.
    assert whole_months_between(end, start) == -expected


@pytest.mark.parametrize(
    ("text", "days"),
    [("2026-01", 31), ("2026-02", 28), ("2028-02", 29), ("2026-04", 30)],
)
def test_parse_month_lengths(text: str, days: int) -> None:
    start, end = parse_month(text)
    assert start.day == 1
    assert (end - start).days == days
    assert end == add_months(start, 1)


def test_date_or_today_explicit_and_default() -> None:
    assert date_or_today("2026-03-05") == date(2026, 3, 5)
    assert day_or_today("2026-03-05") == "2026-03-05"
    # The default is today in UTC; bracket the call to stay exact
    # even if it straddles midnight.
    before = now_utc().date()
    defaulted = date_or_today(None)
    after = now_utc().date()
    assert before <= defaulted <= after
    assert day_or_today("") in {before.isoformat(), after.isoformat()}
    with pytest.raises(ValidationError):
        date_or_today("05/03/2026")


def test_now_helpers_are_utc_and_second_precision() -> None:
    moment = now_utc()
    assert moment.tzinfo == UTC
    assert moment.microsecond == 0
    stamp = now_stamp()
    assert stamp.endswith("Z") and len(stamp) == 20
    assert parse_instant(stamp) <= now_utc()
    assert today_iso() in {
        now_utc().date().isoformat(),
        (now_utc().date() - timedelta(days=1)).isoformat(),
    }
