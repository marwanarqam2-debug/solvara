"""Report-row aggregation: grouping, totals, ages and day windows.

Report modules each carried private copies of these derivations --
bucketing payload rows for a breakdown, totalling one field,
counting flags and shares, grouping child rows by parent id, and
testing a day against an optional inclusive window. Ageing the
latest child record lives in ``timeutil.age_days`` and is
re-exported here for the report modules that already import it
from this seam. They live here once so every report groups, totals and
ages identically; the field names and error codes stay the
caller's own.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara.render import Payload
from solvara.store import Row
from solvara.timeutil import age_days as age_days
from solvara.units import ratio_bp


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


def share_bp(rows: list[Payload], key: str, *values: object) -> int | None:
    """Share of rows whose ``key`` is one of ``values``, in bp.

    ``None`` for an empty listing (no denominator), half-up through
    ``ratio_bp`` like every reported share. Thirty register modules
    each restated this count-over-listing for their pass/active/
    prime share, differing only in the field and the value(s) that
    count; they now declare it (see ``share_checker``).
    """
    return ratio_bp(sum(1 for row in rows if row[key] in values), len(rows))


ShareChecker = Callable[[list[Payload]], int | None]


def share_checker(key: str, *values: object) -> ShareChecker:
    """Bind ``share_bp`` to one register's field and counted values."""
    return lambda rows: share_bp(rows, key, *values)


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


def grouper(key: str) -> Callable[[list[Row]], dict[int, list[Row]]]:
    """Bind ``grouped_by_id`` to one parent-id column, as a declaration.

    The DAC, SAF, heat-pump and green-kiln reports each declare
    ``_by_<parent> = grouper("<parent>_id")``; the binding lives
    beside the grouping it binds, not in ``batchfetch`` (which
    fetches rows -- this groups rows already in memory).
    """
    return lambda rows: grouped_by_id(rows, key)


def day_in_window(day: str, start: str | None, end: str | None) -> bool:
    """Inclusive day-window membership; either bound may be open.

    Stored days are ISO strings, so the comparison is
    lexicographic and exact across the whole calendar.
    """
    return (start is None or day >= start) and (end is None or day <= end)
