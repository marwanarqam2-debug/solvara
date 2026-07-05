"""Report-row aggregation: grouping, totals, ages and day windows.

Report modules each carried private copies of these derivations --
bucketing payload rows for a breakdown, totalling one field,
counting flags, ageing the latest child record, grouping child
rows by parent id, and testing a day against an optional inclusive
window. They live here once so every report groups, totals and
ages identically; the field names and error codes stay the
caller's own.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date

from solvara.render import Payload
from solvara.store import Row
from solvara.timeutil import parse_day


def grouped_rows(
    rows: list[Payload],
    key: str,
    totals: Callable[[list[Payload]], dict[str, object]],
) -> list[Payload]:
    """Report rows bucketed by ``key`` (sorted), each totalled once.

    The grouping behind per-vehicle/per-charger/per-month report
    breakdowns, instead of a hand-rolled bucket loop per report.
    """
    buckets: dict[str, list[Payload]] = {}
    for row in rows:
        buckets.setdefault(str(row[key]), []).append(row)
    return [{key: name, **totals(buckets[name])} for name in sorted(buckets)]


def total_of(rows: list[Payload], key: str) -> int:
    """Sum one integer field over report rows; missing/None counts 0.

    The aggregation behind every report total, instead of each
    report restating ``sum(int(row[key] or 0) for row in rows)``.
    """
    return sum(int(row.get(key) or 0) for row in rows)


def count_flag(rows: list[Payload], key: str) -> int:
    """Count report rows whose ``key`` flag is truthy."""
    return sum(1 for row in rows if row.get(key))


def count_where(rows: list[Payload], key: str, value: object) -> int:
    """Count report rows whose ``key`` equals ``value``."""
    return sum(1 for row in rows if row.get(key) == value)


def grouped_by_id(rows: list[Row], key: str) -> dict[int, list[Row]]:
    """Child rows bucketed by their parent id column, order kept.

    The in-memory grouping behind batched report scans: one query
    fetches every parent's children, this buckets them for the
    per-parent derivation instead of a private ``_by_<parent>``
    loop per report.
    """
    grouped: dict[int, list[Row]] = {}
    for row in rows:
        grouped.setdefault(int(row[key]), []).append(row)
    return grouped


def age_days(day: date, latest: object, field: str) -> int | None:
    """Whole days from the latest record's day to ``day``.

    ``None`` when there is no record yet, so a report's stale
    check distinguishes missing evidence from fresh evidence
    instead of ageing an absent record as zero days old. A latest
    day after ``day`` ages negative, exactly as the private
    copies computed it.
    """
    if not latest:
        return None
    return (day - parse_day(str(latest), field)).days


def day_in_window(day: str, start: str | None, end: str | None) -> bool:
    """Inclusive day-window membership; either bound may be open.

    Stored days are ISO strings, so the comparison is
    lexicographic and exact across the whole calendar.
    """
    return (start is None or day >= start) and (end is None or day <= end)
