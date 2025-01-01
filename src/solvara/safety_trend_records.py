"""Batched reads behind the safety incident trend report.

Three queries feed the whole report: incidents occurring in the
window, corrective actions (the in-window cohort plus every still
open action at the site, for ageing), and completed shifts
overlapping the window. Worked time is completed shift time clipped
to the window with overlaps merged per crew member and site, so a
person rostered twice at once is never double-counted; scheduled
and cancelled shifts are not worked hours and never enter a rate.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from solvara.store import Row, Store
from solvara.timeutil import format_instant, format_month, parse_instant

MAX_TREND_DAYS = 3660
# Ageing buckets for open actions, by whole days overdue at ``to``;
# ``current`` is due on or after ``to`` (due that day is not overdue,
# matching ``action overdue``).
AGE_BUCKETS = ("current", "1_7", "8_30", "31_90", "over_90")


def window_bounds(first: date, last: date) -> tuple[datetime, datetime, str, str]:
    """Half-open [first, last] day window as instants and stamps.

    The end stamp past 9999-12-31 is unrepresentable, so the
    lexicographic ``T24`` bound stands in: it sorts after every
    stored stamp that day, which is exact for a range end.
    """
    start = datetime(first.year, first.month, first.day, tzinfo=timezone.utc)
    if last == date.max:
        end = datetime.max.replace(tzinfo=timezone.utc)
        return start, end, format_instant(start), "9999-12-31T24:00:00Z"
    end = datetime(last.year, last.month, last.day, tzinfo=timezone.utc) + timedelta(days=1)
    return start, end, format_instant(start), format_instant(end)


def fetch_incidents(
    store: Store, start_stamp: str, end_stamp: str, site_code: str | None
) -> list[Row]:
    return store.fetch_all(
        "SELECT safety_incidents.code AS code, sites.code AS site_code,"
        " safety_incidents.kind AS kind, safety_incidents.severity AS severity,"
        " safety_incidents.status AS status, safety_incidents.occurred_at AS occurred_at"
        " FROM safety_incidents JOIN sites ON sites.id = safety_incidents.site_id"
        " WHERE safety_incidents.occurred_at >= ? AND safety_incidents.occurred_at < ?"
        " AND (? IS NULL OR sites.code = ?)"
        " ORDER BY safety_incidents.occurred_at, safety_incidents.code",
        (start_stamp, end_stamp, site_code, site_code),
    )


def fetch_actions(
    store: Store, start_stamp: str, end_stamp: str, site_code: str | None
) -> list[Row]:
    """Cohort actions plus every open action, flagged by ``in_cohort``.

    The cohort (actions on incidents that occurred in the window)
    shows follow-through on the trend itself; the open set, whatever
    incident raised it, is what ages and can be overdue at ``to``.
    """
    return store.fetch_all(
        "SELECT corrective_actions.code AS code,"
        " safety_incidents.code AS incident_code, sites.code AS site_code,"
        " safety_incidents.severity AS severity, corrective_actions.owner AS owner,"
        " corrective_actions.due_on AS due_on, corrective_actions.status AS status,"
        " CASE WHEN safety_incidents.occurred_at >= ?"
        " AND safety_incidents.occurred_at < ? THEN 1 ELSE 0 END AS in_cohort"
        " FROM corrective_actions"
        " JOIN safety_incidents ON safety_incidents.id = corrective_actions.incident_id"
        " JOIN sites ON sites.id = safety_incidents.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " AND (corrective_actions.status = 'open'"
        " OR (safety_incidents.occurred_at >= ? AND safety_incidents.occurred_at < ?))"
        " ORDER BY corrective_actions.due_on, corrective_actions.code",
        (start_stamp, end_stamp, site_code, site_code, start_stamp, end_stamp),
    )


def fetch_completed_shifts(
    store: Store, start_stamp: str, end_stamp: str, site_code: str | None
) -> list[Row]:
    return store.fetch_all(
        "SELECT shifts.crew_id AS crew_id, sites.code AS site_code,"
        " shifts.starts_at AS starts_at, shifts.ends_at AS ends_at"
        " FROM shifts JOIN sites ON sites.id = shifts.site_id"
        " WHERE shifts.status = 'completed'"
        " AND shifts.starts_at < ? AND shifts.ends_at > ?"
        " AND (? IS NULL OR sites.code = ?)"
        " ORDER BY shifts.crew_id, sites.code, shifts.starts_at",
        (end_stamp, start_stamp, site_code, site_code),
    )


def _merge(intervals: list[tuple[datetime, datetime]]) -> list[tuple[datetime, datetime]]:
    merged: list[tuple[datetime, datetime]] = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _month_chunks(start: datetime, end: datetime) -> list[tuple[str, int]]:
    """Split one interval at UTC month boundaries into (month, seconds)."""
    chunks: list[tuple[str, int]] = []
    cursor = start
    while cursor < end:
        if cursor.year == 9999 and cursor.month == 12:
            boundary = end
        else:
            year, month = (
                (cursor.year + 1, 1)
                if cursor.month == 12
                else (
                    cursor.year,
                    cursor.month + 1,
                )
            )
            boundary = min(end, datetime(year, month, 1, tzinfo=timezone.utc))
        chunks.append((format_month(cursor.date()), int((boundary - cursor).total_seconds())))
        cursor = boundary
    return chunks


def worked_seconds(
    shifts: list[Row], start: datetime, end: datetime
) -> tuple[dict[str, int], dict[str, int]]:
    """Worked seconds by site and by month from completed shifts.

    Each shift is clipped to the window, overlaps merged per crew
    member at each site, then split across months. A member somehow
    completed at two sites at once counts at both: the schema cannot
    say which site the hour belongs to, and inventing a split would
    be worse than stating the attribution.
    """
    per_person: dict[tuple[int, str], list[tuple[datetime, datetime]]] = {}
    for row in shifts:
        clipped = (
            max(parse_instant(str(row["starts_at"])), start),
            min(parse_instant(str(row["ends_at"])), end),
        )
        if clipped[0] < clipped[1]:
            key = (int(row["crew_id"]), str(row["site_code"]))
            per_person.setdefault(key, []).append(clipped)
    by_site: dict[str, int] = {}
    by_month: dict[str, int] = {}
    for (_, site), intervals in per_person.items():
        for begin, finish in _merge(intervals):
            seconds = int((finish - begin).total_seconds())
            by_site[site] = by_site.get(site, 0) + seconds
            for month, chunk in _month_chunks(begin, finish):
                by_month[month] = by_month.get(month, 0) + chunk
    return by_site, by_month


def months_between(first: date, last: date) -> list[str]:
    """Every ``YYYY-MM`` the window touches, zero months included."""
    months: list[str] = []
    year, month = first.year, first.month
    while (year, month) <= (last.year, last.month):
        months.append(format_month(date(year, month, 1)))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return months


def age_bucket(days_overdue: int) -> str:
    if days_overdue <= 0:
        return "current"
    if days_overdue <= 7:
        return "1_7"
    if days_overdue <= 30:
        return "8_30"
    if days_overdue <= 90:
        return "31_90"
    return "over_90"
