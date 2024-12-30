"""Read-only safety incident trend report over an inclusive window.

``incident summary`` is an all-time open-load snapshot and
``action overdue`` a single due-date list; neither shows direction.
This report trends incidents that *occurred* in the window by kind
(near misses split out), severity, status, site and month -- zero
months included, so a quiet month reads as zero rather than
vanishing -- follows the corrective actions those incidents raised,
and ages every still-open action at the window end, overdue ones
named. Rates are per 100,000 worked hours from completed shifts
clipped to the window (see ``safety_trend_records``); where no
completed shift time exists the rate is null, never a fabricated
denominator. Exact decimal strings, integer counts and seconds;
three batched queries plus the site-filter check, nothing written.
The CLI exits 1 when any open action is overdue at ``to``.
"""

from __future__ import annotations

from collections import Counter
from datetime import date

from solvara import sites, validate
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.safety_incidents_records import (
    ACTION_STATUSES,
    INCIDENT_KINDS,
    INCIDENT_SEVERITIES,
    INCIDENT_STATUSES,
)
from solvara.safety_trend_records import (
    AGE_BUCKETS,
    MAX_TREND_DAYS,
    age_bucket,
    fetch_actions,
    fetch_completed_shifts,
    fetch_incidents,
    months_between,
    window_bounds,
    worked_seconds,
)
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import half_up_div, mean_int


def _hours(seconds: int) -> str:
    """Worked hours as an exact decimal string, two places half-up."""
    scaled = half_up_div(seconds * 100, 3600)
    return f"{scaled // 100}.{scaled % 100:02d}"


def _rate(count: int, seconds: int) -> str | None:
    """Events per 100,000 worked hours, four places half-up, or None."""
    if seconds <= 0:
        return None
    scaled = half_up_div(count * 100_000 * 3600 * 10_000, seconds)
    return f"{scaled // 10_000}.{scaled % 10_000:04d}"


def _tally(rows: list[Row], field: str, choices: tuple[str, ...]) -> dict[str, int]:
    counts = Counter(str(row[field]) for row in rows)
    return {choice: counts.get(choice, 0) for choice in choices}


def _bucket(rows: list[Row], seconds: int) -> Payload:
    """One trend slice: counts by kind/severity/status plus its rate."""
    kinds = _tally(rows, "kind", INCIDENT_KINDS)
    return {
        "total": len(rows),
        "near_miss": kinds["near_miss"],
        "injury": kinds["injury"],
        "by_kind": kinds,
        "by_severity": _tally(rows, "severity", INCIDENT_SEVERITIES),
        "by_status": _tally(rows, "status", INCIDENT_STATUSES),
        "open": sum(1 for row in rows if row["status"] != "closed"),
        "closed": sum(1 for row in rows if row["status"] == "closed"),
        "worked_seconds": seconds,
        "worked_hours": _hours(seconds),
        "rate_per_100k_hours": _rate(len(rows), seconds),
        "injury_rate_per_100k_hours": _rate(kinds["injury"], seconds),
        "near_miss_rate_per_100k_hours": _rate(kinds["near_miss"], seconds),
    }


def _grouped(
    rows: list[Row], key: str, labels: list[str], seconds: dict[str, int]
) -> list[Payload]:
    grouped: dict[str, list[Row]] = {label: [] for label in labels}
    for row in rows:
        grouped.setdefault(str(row[key]), []).append(row)
    return [
        {key: label, **_bucket(grouped[label], seconds.get(label, 0))} for label in sorted(grouped)
    ]


def _cohort(actions: list[Row]) -> Payload:
    """Follow-through on actions raised by in-window incidents."""
    cohort = [row for row in actions if int(row["in_cohort"])]
    by_status = _tally(cohort, "status", ACTION_STATUSES)
    settled = by_status["done"] + by_status["verified"]
    return {
        "total": len(cohort),
        "by_status": by_status,
        "settled": settled,
        "settled_bp": half_up_div(settled * 10_000, len(cohort)) if cohort else None,
    }


def _ageing(actions: list[Row], last: date) -> Payload:
    """Every open action aged at ``last``; overdue ones named."""
    open_rows = [row for row in actions if row["status"] == "open"]
    buckets = {bucket: 0 for bucket in AGE_BUCKETS}
    overdue: list[Payload] = []
    for row in open_rows:
        days = (last - parse_day(str(row["due_on"]))).days
        buckets[age_bucket(days)] += 1
        if days > 0:
            overdue.append(
                {
                    "code": row["code"],
                    "incident": row["incident_code"],
                    "site": row["site_code"],
                    "severity": row["severity"],
                    "owner": row["owner"],
                    "due_on": row["due_on"],
                    "days_overdue": days,
                }
            )
    overdue.sort(key=lambda item: (-int(item["days_overdue"]), str(item["code"])))
    ages = [int(item["days_overdue"]) for item in overdue]
    return {
        "as_of": last.isoformat(),
        "open": len(open_rows),
        "overdue": len(overdue),
        "buckets": buckets,
        "mean_days_overdue": mean_int(ages),
        "max_days_overdue": max(ages) if ages else None,
        "overdue_actions": overdue,
    }


def trend_report(
    store: Store,
    *,
    from_date: str,
    to_date: str,
    site_code: str | None = None,
) -> Payload:
    """The full trend payload; see the module docstring."""
    first, last = parse_day(from_date, "from"), parse_day(to_date, "to")
    if last < first:
        raise ValidationError("trend window end must not precede start", code="bad_period")
    days = (last - first).days + 1
    if days > MAX_TREND_DAYS:
        raise ValidationError(
            f"trend window must be 1..{MAX_TREND_DAYS} days", code="days_out_of_range"
        )
    site_code = validate.optional_code(site_code, "site")
    sites.require_site_filter(store, site_code)
    start, end, start_stamp, end_stamp = window_bounds(first, last)
    incidents = fetch_incidents(store, start_stamp, end_stamp, site_code)
    actions = fetch_actions(store, start_stamp, end_stamp, site_code)
    shifts = fetch_completed_shifts(store, start_stamp, end_stamp, site_code)
    site_seconds, month_seconds = worked_seconds(shifts, start, end)
    for row in incidents:
        row["month"] = str(row["occurred_at"])[:7]
    site_labels = sorted(
        {str(row["site_code"]) for row in incidents}
        | set(site_seconds)
        | ({site_code} if site_code else set())
    )
    ageing = _ageing(actions, last)
    totals = _bucket(incidents, sum(site_seconds.values()))
    return {
        "from": first.isoformat(),
        "to": last.isoformat(),
        "site": site_code,
        "window_days": days,
        **totals,
        "by_month": _grouped(incidents, "month", months_between(first, last), month_seconds),
        "by_site": [
            {"site": entry.pop("site_code"), **entry}
            for entry in _grouped(incidents, "site_code", site_labels, site_seconds)
        ],
        "cohort_actions": _cohort(actions),
        "open_action_ageing": ageing,
        "overdue_action_count": ageing["overdue"],
        "has_overdue_actions": bool(ageing["overdue"]),
    }
