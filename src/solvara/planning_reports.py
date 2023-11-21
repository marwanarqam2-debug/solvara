"""Preventive-maintenance reporting over plan occurrences.

Split from ``planning`` (the plan register) at the reporting seam:
due, compliance and workload figures all replay the same occurrence
rows, so the shared select and its site-filtered fetch live here once.
Cancelled occurrences stay visible in every figure — skipping a task
must not silently improve or worsen a rate.
"""

from __future__ import annotations

from datetime import timedelta

from solvara import validate, validity
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import add_months, parse_day
from solvara.units import format_milliunits, ratio_bp

_OCCURRENCE_SELECT = (
    "SELECT plan_occurrences.due_on, maintenance_plans.code AS plan_code,"
    " maintenance_plans.title, maintenance_plans.estimated_hours_milli,"
    " assets.code AS asset_code, sites.code AS site_code,"
    " work_orders.code AS work_order_code, work_orders.status AS work_status,"
    " work_orders.priority, work_orders.completed_at, work_orders.assigned_to"
    " FROM plan_occurrences"
    " JOIN maintenance_plans ON maintenance_plans.id = plan_occurrences.plan_id"
    " JOIN assets ON assets.id = maintenance_plans.asset_id"
    " JOIN sites ON sites.id = assets.site_id"
    " JOIN work_orders ON work_orders.id = plan_occurrences.work_order_id"
)


def _occurrence_rows(store: Store, site_code: str | None) -> list[Row]:
    """Occurrence rows, optionally for one site (nullable parameter)."""
    site = validate.optional_code(site_code, "site")
    return store.fetch_all(
        f"{_OCCURRENCE_SELECT} WHERE (? IS NULL OR sites.code = ?)"
        " ORDER BY plan_occurrences.due_on",
        (site, site),
    )


def due_report(
    store: Store, *, as_of: str, within_days: int = 30, site_code: str | None = None
) -> Payload:
    """Open occurrences due by ``as_of + within_days``, overdue first."""
    validity.require_within_days(within_days)
    day = parse_day(as_of, "as_of")
    limit = day + timedelta(days=within_days)
    items: list[Payload] = []
    for row in _occurrence_rows(store, site_code):
        if row["work_status"] in ("completed", "cancelled"):
            continue
        due = parse_day(str(row["due_on"]))
        if due > limit:
            continue
        items.append(
            {
                "plan": row["plan_code"],
                "work_order": row["work_order_code"],
                "asset": row["asset_code"],
                "site": row["site_code"],
                "title": row["title"],
                "due_on": row["due_on"],
                "status": row["work_status"],
                "priority": row["priority"],
                "assigned_to": row["assigned_to"],
                "days_overdue": max(0, (day - due).days),
                "overdue": due < day,
            }
        )
    items.sort(key=lambda item: (-int(item["days_overdue"]), str(item["due_on"])))
    overdue = [item for item in items if item["overdue"]]
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "count": len(items),
        "overdue_count": len(overdue),
        "occurrences": items,
    }


def compliance_report(store: Store, *, as_of: str, site_code: str | None = None) -> Payload:
    """Preventive compliance: due occurrences done on time, late, open.

    Cancelled occurrences are excluded from the denominator and
    reported separately — skipping a task by cancelling it must not
    silently improve or worsen the compliance rate.
    """
    day = parse_day(as_of, "as_of")
    on_time = late = open_overdue = cancelled = not_yet_due = 0
    late_days_total = 0
    by_plan: dict[str, dict[str, int]] = {}
    for row in _occurrence_rows(store, site_code):
        due = parse_day(str(row["due_on"]))
        entry = by_plan.setdefault(
            str(row["plan_code"]),
            {"due": 0, "on_time": 0, "late": 0, "open_overdue": 0, "cancelled": 0},
        )
        if row["work_status"] == "cancelled":
            cancelled += 1
            entry["cancelled"] += 1
            continue
        if due > day:
            not_yet_due += 1
            continue
        entry["due"] += 1
        if row["work_status"] == "completed":
            completed_day = parse_day(str(row["completed_at"])[:10])
            if completed_day <= due:
                on_time += 1
                entry["on_time"] += 1
            else:
                late += 1
                entry["late"] += 1
                late_days_total += (completed_day - due).days
        else:
            open_overdue += 1
            entry["open_overdue"] += 1
    due_total = on_time + late + open_overdue
    return {
        "as_of": day.isoformat(),
        "due_occurrences": due_total,
        "completed_on_time": on_time,
        "completed_late": late,
        "open_overdue": open_overdue,
        "cancelled": cancelled,
        "not_yet_due": not_yet_due,
        "average_late_days": (format_milliunits(late_days_total * 1000 // late) if late else None),
        "compliance_bp": ratio_bp(on_time, due_total),
        "by_plan": [{"plan": name, **values} for name, values in sorted(by_plan.items())],
    }


def workload_forecast(
    store: Store, *, from_month: str, months: int = 6, site_code: str | None = None
) -> Payload:
    """Estimated preventive hours by due month over a horizon."""
    if not 1 <= months <= 36:
        raise ValidationError("months must be 1..36", code="bad_months")
    first = parse_day(f"{from_month}-01", "from_month") if len(from_month) == 7 else None
    if first is None:
        raise ValidationError("from_month must be YYYY-MM", code="bad_period")
    buckets: dict[str, dict[str, int]] = {}
    for offset in range(months):
        month_start = add_months(first, offset)
        buckets[f"{month_start.year:04d}-{month_start.month:02d}"] = {
            "occurrences": 0,
            "open_occurrences": 0,
            "estimated_hours_milli": 0,
            "open_hours_milli": 0,
        }
    for row in _occurrence_rows(store, site_code):
        bucket = buckets.get(str(row["due_on"])[:7])
        if bucket is None or row["work_status"] == "cancelled":
            continue
        hours = int(row["estimated_hours_milli"])
        bucket["occurrences"] += 1
        bucket["estimated_hours_milli"] += hours
        if row["work_status"] != "completed":
            bucket["open_occurrences"] += 1
            bucket["open_hours_milli"] += hours
    return {
        "from_month": from_month,
        "months": [
            {
                "month": name,
                **values,
                "estimated_hours": format_milliunits(values["estimated_hours_milli"]),
                "open_hours": format_milliunits(values["open_hours_milli"]),
            }
            for name, values in buckets.items()
        ],
        "total_open_hours": format_milliunits(
            sum(values["open_hours_milli"] for values in buckets.values())
        ),
    }
