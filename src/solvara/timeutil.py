"""Instant and period handling. All instants are timezone-aware UTC."""

from __future__ import annotations

import calendar
import re
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone

from solvara.errors import ValidationError

UTC = timezone.utc


def parse_instant(text: str, field: str = "timestamp") -> datetime:
    """Parse an ISO-8601 instant; a timezone offset is required."""
    stripped = text.strip()
    candidate = stripped[:-1] + "+00:00" if stripped.endswith(("Z", "z")) else stripped
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        raise ValidationError(
            f"{field} is not an ISO-8601 timestamp: {text!r}", code="bad_timestamp"
        ) from None
    if parsed.tzinfo is None:
        raise ValidationError(
            f"{field} must carry a timezone offset: {text!r}", code="naive_timestamp"
        )
    try:
        return parsed.astimezone(UTC)
    except OverflowError:
        raise ValidationError(f"{field} is out of range: {text!r}", code="out_of_range") from None


def _as_utc(moment: datetime) -> datetime:
    """``moment`` in UTC, typed errors at both calendar ends.

    A naive instant is refused (``astimezone`` would silently read
    it as local time; every instant here is timezone-aware), and
    an offset conversion past year 9999 or before year 1 is the
    same ``out_of_range`` ``parse_instant`` raises, not a raw
    ``OverflowError``.
    """
    if moment.tzinfo is None:
        raise ValidationError(
            f"timestamp must carry a timezone offset: {moment!r}", code="naive_timestamp"
        )
    try:
        return moment.astimezone(UTC)
    except OverflowError:
        raise ValidationError(
            f"timestamp is out of range: {moment!r}", code="out_of_range"
        ) from None


def format_instant(moment: datetime) -> str:
    """Stored ISO-Z stamp, year zero-padded to four digits.

    ``strftime("%Y")`` does not zero-pad years below 1000 on every
    platform, which would break the lexicographic ordering every
    stored-stamp comparison relies on (``999-...`` sorts after
    ``1000-...``); formatting the fields directly keeps stamps
    sortable across the whole calendar.
    """
    utc = _as_utc(moment)
    return (
        f"{utc.year:04d}-{utc.month:02d}-{utc.day:02d}"
        f"T{utc.hour:02d}:{utc.minute:02d}:{utc.second:02d}Z"
    )


def format_month(day: date) -> str:
    """``YYYY-MM`` label, year zero-padded like ``format_instant``."""
    return f"{day.year:04d}-{day.month:02d}"


_MIN_INSTANT = datetime(1, 1, 1, tzinfo=UTC)
_MAX_INSTANT = datetime(9999, 12, 31, 23, 59, 59, tzinfo=UTC)


def trailing_instant_bound(moment: datetime, seconds: int) -> str:
    """Stamp ``seconds`` before ``moment``, for stale compares.

    The instant mirror of ``validity.trailing_bound``: when the
    bound precedes the representable range it is the empty string,
    which sorts before every stored stamp, so ``raised_at <= bound``
    matches nothing instead of underflowing ``timedelta``
    arithmetic. A ``seconds`` count larger than the calendar is
    handled the same way without constructing the timedelta.
    """
    if seconds < 0:
        # A negative age is a bound after ``moment``; past the last
        # representable stamp it caps there, which stays exact for
        # stored-stamp compares (no stored stamp sorts after it)
        # instead of overflowing timedelta arithmetic.
        remaining = _MAX_INSTANT - _as_utc(moment)
        remaining_us = (
            remaining.days * 86_400 + remaining.seconds
        ) * 1_000_000 + remaining.microseconds
        if -seconds * 1_000_000 > remaining_us:
            return format_instant(_MAX_INSTANT)
        return format_instant(moment - timedelta(seconds=seconds))
    elapsed = _as_utc(moment) - _MIN_INSTANT
    elapsed_us = (elapsed.days * 86_400 + elapsed.seconds) * 1_000_000 + elapsed.microseconds
    if seconds * 1_000_000 > elapsed_us:
        return ""
    return format_instant(moment - timedelta(seconds=seconds))


def exclusive_end_stamp(moment: datetime) -> str:
    """Exclusive stamp bound just past ``moment``'s whole second.

    The widen-by-a-second bound behind inclusive-end windows
    (``(start, end]`` generation scoring): at the last
    representable second the true bound is unrepresentable, so
    the lexicographic ``T24`` bound of the final day stands in --
    it sorts after every stored stamp, which is exact for a
    range end and is never parsed back.
    """
    if _as_utc(moment) >= _MAX_INSTANT:
        return "9999-12-31T24:00:00Z"
    return format_instant(moment + timedelta(seconds=1))


def parse_day(text: str, field: str = "date") -> date:
    try:
        return date.fromisoformat(text.strip())
    except ValueError:
        raise ValidationError(f"{field} is not an ISO date: {text!r}", code="bad_date") from None


def shifted_day(day: date, days: int, field: str = "date") -> date:
    """``day + days`` exactly, for a derived date that gets stored.

    A stored due/expiry date may not be capped the way a report
    horizon is (``validity.horizon_day``): capping would silently
    move the obligation. When the true date falls outside the
    representable calendar the caller gets the same clean
    ``out_of_range`` validation error ``add_months`` raises,
    instead of a raw ``OverflowError`` from ``timedelta``.
    """
    if days > (date.max - day).days or days < (date.min - day).days:
        raise ValidationError(f"{field} is out of range: {day} + {days} days", code="out_of_range")
    return day + timedelta(days=days)


def day_start(day: date) -> datetime:
    """Midnight UTC at the start of ``day``; exact even at date.max.

    Half-open period ends only need the start of the end day, and
    computing it through ``day_bounds`` would overflow on
    9999-12-31 even though the instant itself is representable.
    """
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


def day_bounds(day: date) -> tuple[datetime, datetime]:
    start = datetime(day.year, day.month, day.day, tzinfo=UTC)
    try:
        return start, start + timedelta(days=1)
    except OverflowError:
        raise ValidationError(f"date is out of range: {day}", code="out_of_range") from None


def require_period(start: datetime, end: datetime, field: str = "period") -> None:
    if end <= start:
        raise ValidationError(f"{field} end must be after start", code="bad_period")


def overlaps(a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime) -> bool:
    """Half-open [start, end) overlap; touching periods do not overlap."""
    return a_start < b_end and b_start < a_end


def window_stamps(start: datetime, end: datetime, field: str = "period") -> tuple[str, str]:
    """Validate a half-open window and return its stored-format stamps."""
    require_period(start, end, field)
    return format_instant(start), format_instant(end)


def optional_stamp(text: str | None, field: str) -> str | None:
    """Parse an optional instant filter to its stamp; None passes through."""
    return format_instant(parse_instant(text, field)) if text else None


def period_seconds(start: datetime, end: datetime) -> int:
    return int((end - start).total_seconds())


def overlap_seconds(a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime) -> int:
    start = max(a_start, b_start)
    end = min(a_end, b_end)
    if end <= start:
        return 0
    return int((end - start).total_seconds())


def now_utc() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def date_or_today(text: str | None, field: str = "on") -> date:
    """The named day, or today (UTC) when the operator gave none."""
    return parse_day(text, field) if text else now_utc().date()


def day_or_today(text: str | None, field: str = "on") -> str:
    """``date_or_today`` as the stored ISO day string."""
    return date_or_today(text, field).isoformat()


def optional_day(text: str | None, field: str = "on") -> str | None:
    """The named day as ISO, or None when the operator gave none."""
    return parse_day(text, field).isoformat() if text else None


def today_iso() -> str:
    """Today (UTC) as the stored ISO day string."""
    return now_utc().date().isoformat()


def now_stamp() -> str:
    """Current UTC instant in the stored ISO-Z format."""
    return format_instant(now_utc())


def add_months(day: date, months: int) -> date:
    """Add calendar months, clamping the day to the target month's end.

    Anchored on the original day each call, so Jan 31 + 1 month is
    Feb 28 while Jan 31 + 2 months is Mar 31, not Mar 28.
    """
    total = day.year * 12 + (day.month - 1) + months
    year, month = divmod(total, 12)
    month += 1
    if not 1 <= year <= 9999:
        raise ValidationError(
            f"adding {months} months to {day} is out of range", code="out_of_range"
        )
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def _extended_ordinal(year: int, month: int, day: int) -> int:
    """Proleptic Gregorian ordinal for any year >= 1, past date.max."""
    before_year = year - 1
    days = 365 * before_year + before_year // 4 - before_year // 100 + before_year // 400
    leap = year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
    month_starts = (0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334)
    return days + month_starts[month - 1] + (1 if leap and month > 2 else 0) + day


def add_months_days(day: date, months: int) -> int:
    """Days from ``day`` to ``add_months(day, months)``, exact past date.max.

    A pro-rata denominator needs the true length of a period whose
    full end falls in year 10000, where the end date itself cannot
    be represented; the span still can, as an integer.
    """
    index = day.year * 12 + (day.month - 1) + months
    year, month = divmod(index, 12)
    month += 1
    target_day = min(day.day, calendar.monthrange(year, month)[1])
    return _extended_ordinal(year, month, target_day) - day.toordinal()


_MONTH_RE = re.compile(r"^(\d{4})-(\d{2})$")


def parse_month(text: str, field: str = "month", *, code: str = "bad_month") -> tuple[date, date]:
    """Parse a YYYY-MM month into its half-open [start, end) day window."""
    match = _MONTH_RE.match(text.strip())
    if match is None:
        raise ValidationError(f"{field} must be YYYY-MM: {text!r}", code=code)
    try:
        start = date(int(match.group(1)), int(match.group(2)), 1)
    except ValueError:
        raise ValidationError(f"{field} must be YYYY-MM: {text!r}", code=code) from None
    return start, add_months(start, 1)


def whole_months_between(start: date, end: date) -> int:
    """Whole calendar months from ``start`` to ``end`` (negative before).

    Anchored like ``add_months``: Jan 31 to Feb 28 is one whole month
    (the clamped anniversary), Jan 31 to Mar 30 is still one, and
    Mar 31 is two. Asset age and tenure both count this way.
    """
    if end < start:
        return -whole_months_between(end, start)
    months = (end.year - start.year) * 12 + end.month - start.month
    if add_months(start, months) > end:
        months -= 1
    return months


def day_window(from_on: str | None, to_on: str | None) -> tuple[str | None, str | None]:
    """Optional inclusive report window as ISO days, order checked."""
    start = parse_day(from_on, "from").isoformat() if from_on else None
    end = parse_day(to_on, "to").isoformat() if to_on else None
    if start and end and end < start:
        raise ValidationError("to must not precede from", code="bad_period")
    return start, end


def age_days(day: date, latest: object, field: str = "checked_on") -> int | None:
    """Whole days from ``latest`` (an ISO day or None) to ``day``.

    Report cadence checks in the DAC, SAF and heat-pump registers
    each restated this None-or-difference; ``field`` names the
    anchor column for the typed parse error.
    """
    if not latest:
        return None
    return (day - parse_day(str(latest), field)).days


def age_checker(field: str) -> Callable[[date, object], int | None]:
    """Bind ``age_days`` to one anchor column, as a declaration."""
    return lambda day, latest: age_days(day, latest, field)
