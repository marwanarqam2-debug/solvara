"""Date-window arithmetic shared by tenure and cover registers.

Land leases, site permits and insurance policies are all instruments
that run over a half-open ``[starts_on, ends_on)`` window, escalate or
expire on anniversaries, and are reported as-of a date. The window
rules live here once so the three registers classify "in force",
"lapsed" and "expiring soon" identically instead of drifting apart.
"""

from __future__ import annotations

from datetime import date, timedelta

from solvara.errors import ValidationError
from solvara.timeutil import add_months, whole_months_between
from solvara.units import half_up_div


def require_window(start: date, end: date, label: str) -> None:
    """Refuse a window that ends on or before it starts."""
    if end <= start:
        raise ValidationError(f"{label} ends_on must be after starts_on", code="bad_period")


def require_within_days(within_days: int, max_days: int | None = None) -> int:
    if within_days < 0:
        raise ValidationError("within_days must not be negative", code="negative_value")
    if max_days is not None and within_days > max_days:
        raise ValidationError(f"within_days must be 0..{max_days}", code="days_out_of_range")
    return within_days


def horizon_day(day: date, within_days: int) -> date:
    """``day + within_days``, capped at the representable date range.

    A report horizon is a comparison bound, not a stored date: an
    as-of day near 9999-12-31 (or a within-days count larger than
    the calendar) must classify everything as inside the horizon
    instead of overflowing ``timedelta`` arithmetic into a crash.
    """
    if within_days >= (date.max - day).days:
        return date.max
    if within_days <= (date.min - day).days:
        return date.min
    return day + timedelta(days=within_days)


def horizon_months(day: date, months: int) -> date:
    """``add_months(day, months)`` capped at the calendar ends.

    The month-granularity mirror of ``horizon_day`` for report
    horizons: a five-year life horizon from an as-of day in 9996,
    or a trailing drill horizon from year 1, must classify by the
    capped bound instead of raising ``add_months``' out-of-range
    error. Capping is exact for the compares horizons feed --
    every stored day is inside a ceiling-capped horizon and no
    stored day precedes a floor-capped trailing bound.
    """
    index = day.year * 12 + (day.month - 1) + months
    if index < 12:
        return date.min
    if index > 9999 * 12 + 11:
        return date.max
    return add_months(day, months)


def trailing_bound(day: date, days: int) -> str:
    """ISO bound ``days`` before ``day``, for stale/trailing compares.

    The mirror of ``horizon_day`` at the other calendar end: when
    ``day - days`` precedes the representable range, the bound is
    the empty string, which sorts before every ISO day. That keeps
    both compare shapes exact -- ``recorded < bound`` is never stale
    and ``recorded > bound`` keeps a row dated 0001-01-01 inside the
    trailing window -- instead of underflowing ``timedelta``.
    """
    if days > (day - date.min).days:
        return ""
    if days < -(date.max - day).days:
        # A negative age is a bound after ``day``; past the last
        # representable day it caps there, exact for stored-day
        # compares (no stored day sorts after it), mirroring
        # ``timeutil.trailing_instant_bound``.
        return date.max.isoformat()
    return (day - timedelta(days=days)).isoformat()


def in_window(start: date, end: date | None, as_of: date) -> bool:
    """Half-open membership; an open-ended window never lapses."""
    return start <= as_of and (end is None or as_of < end)


def expiry_class(end: date | None, as_of: date, within_days: int) -> str:
    """Classify a window end relative to ``as_of`` for expiry reports.

    ``lapsed`` means the end has been reached while the instrument is
    still recorded live; ``expiring`` means it ends inside the report
    horizon; ``open_ended`` instruments have no end to report.
    """
    if end is None:
        return "open_ended"
    if end <= as_of:
        return "lapsed"
    if end <= horizon_day(as_of, within_days):
        return "expiring"
    return "current"


def days_until(day: date | None, as_of: date) -> int | None:
    return None if day is None else (day - as_of).days


def completed_years(start: date, as_of: date) -> int:
    """Whole anniversaries of ``start`` reached by ``as_of`` (0 before)."""
    return max(0, whole_months_between(start, as_of) // 12)


def escalated_annual_cents(base_cents: int, escalation_bp: int, years: int) -> int:
    """Annual amount after ``years`` compound escalations, exact cents.

    The compound factor is applied as one integer fraction
    ``(10000 + bp) ** years / 10000 ** years`` and rounded half-up
    once, so year three is not the product of three rounded years.
    """
    if years <= 0 or escalation_bp == 0:
        return base_cents
    return half_up_div(base_cents * (10_000 + escalation_bp) ** years, 10_000**years)


def notice_deadline(ends_on: date, notice_period_days: int) -> date:
    """Last day notice can be served for a window ending ``ends_on``."""
    return horizon_day(ends_on, -notice_period_days)


def age_bucket(age_days: int) -> str:
    """Ageing bucket label for an open item, by whole days old."""
    if age_days <= 30:
        return "0-30"
    if age_days <= 60:
        return "31-60"
    if age_days <= 90:
        return "61-90"
    return "91+"


AGE_BUCKETS = ("0-30", "31-60", "61-90", "91+")
