"""Preventive maintenance plans and occurrence generation.

A plan is the recurring obligation — inspect this array every three
months, torque-check that turbine every 90 days — and an occurrence
is one dated instance of it, materialised as a preventive work order
scheduled to finish by its due date. Generation is idempotent over a
horizon: re-running it creates only missing occurrences, so the
planning horizon can be rolled forward safely. Compliance is judged
from occurrence due dates against actual work-order completion, and
the workload forecast sums estimated hours by due month, so crew
planning sees preventive load before it becomes overdue work.
"""

from __future__ import annotations

from datetime import date, timedelta

from solvara import entity, validate
from solvara.assets import get_asset_row
from solvara.errors import ConflictError, ValidationError
from solvara.maintenance import PRIORITIES, add_work_order, set_work_status
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import add_months, format_instant, now_utc, parse_day
from solvara.units import format_milliunits, ratio_bp

PLAN_STATUSES = ("active", "paused", "ended")
PLAN_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("paused", "ended"),
    "paused": ("active", "ended"),
    "ended": (),
}
_MAX_OCCURRENCES = 366

_PLAN_SELECT = (
    "SELECT maintenance_plans.*, assets.code AS asset_code,"
    " sites.code AS site_code FROM maintenance_plans"
    " JOIN assets ON assets.id = maintenance_plans.asset_id"
    " JOIN sites ON sites.id = assets.site_id"
)
_PLAN_SPEC: entity.Spec = (
    "code",
    ("asset", "asset_code"),
    ("site", "site_code"),
    "title",
    "interval_days",
    "interval_months",
    "starts_on",
    "ends_on",
    "lead_days",
    "priority",
    ("requires_permit", lambda r: bool(r["requires_permit"])),
    ("estimated_hours", lambda r: format_milliunits(int(r["estimated_hours_milli"]))),
    "assigned_to",
    "status",
)
plan_row = entity.row_lookup(_PLAN_SELECT, "maintenance_plans", "maintenance plan")


def add_maintenance_plan(
    store: Store,
    actor: str,
    *,
    code: str,
    asset_code: str,
    title: str,
    starts_on: str,
    interval_days: int | None = None,
    interval_months: int | None = None,
    ends_on: str | None = None,
    lead_days: int = 7,
    priority: str = "normal",
    requires_permit: bool = False,
    estimated_hours_milli: int = 0,
    assigned_to: str = "",
) -> Payload:
    code = validate.require_code(code)
    title = validate.require_name(title, "title")
    priority = validate.require_choice(priority, PRIORITIES, "priority")
    if (interval_days is None) == (interval_months is None):
        raise ValidationError(
            "give exactly one of --interval-days and --interval-months",
            code="bad_interval",
        )
    interval = interval_days if interval_days is not None else interval_months
    if interval is None or interval <= 0:
        raise ValidationError("interval must be positive", code="bad_interval")
    if lead_days < 0:
        raise ValidationError("lead days must not be negative", code="negative_value")
    if estimated_hours_milli < 0:
        raise ValidationError("estimated hours must not be negative", code="negative_value")
    start = parse_day(starts_on, "starts_on")
    end = parse_day(ends_on, "ends_on") if ends_on else None
    if end is not None and end < start:
        raise ValidationError("ends_on is before starts_on", code="bad_period")
    stamp = format_instant(now_utc())
    with store.transaction():
        asset = get_asset_row(store, asset_code)
        if asset["status"] == "decommissioned":
            raise ConflictError(f"asset {asset_code} is decommissioned", code="asset_closed")
        entity.require_unique_code(store, "maintenance_plans", code, "maintenance plan")
        store.execute(
            "INSERT INTO maintenance_plans(code, asset_id, title, interval_days,"
            " interval_months, starts_on, ends_on, lead_days, priority,"
            " requires_permit, estimated_hours_milli, assigned_to, status,"
            " created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)",
            (
                code,
                asset["id"],
                title,
                interval_days,
                interval_months,
                start.isoformat(),
                end.isoformat() if end else None,
                lead_days,
                priority,
                1 if requires_permit else 0,
                estimated_hours_milli,
                validate.optional_text(assigned_to, "assigned_to", max_len=80),
                stamp,
                stamp,
            ),
        )
        store.audit(actor, "plan.add", "maintenance_plan", code, f"on {asset_code}")
        return entity.present(plan_row(store, code), _PLAN_SPEC)


def set_plan_status(store: Store, actor: str, code: str, status: str) -> Payload:
    status = validate.require_choice(status, PLAN_STATUSES, "status")
    with store.transaction():
        row = plan_row(store, code)
        entity.check_transition(
            "maintenance plan", code, str(row["status"]), status, PLAN_TRANSITIONS
        )
        store.execute(
            "UPDATE maintenance_plans SET status = ?, updated_at = ? WHERE id = ?",
            (status, format_instant(now_utc()), row["id"]),
        )
        store.audit(actor, "plan.status", "maintenance_plan", str(row["code"]), status)
        return entity.present(plan_row(store, code), _PLAN_SPEC)


def get_plan(store: Store, code: str) -> Payload:
    row = plan_row(store, code)
    result = entity.present(row, _PLAN_SPEC)
    counts = store.fetch_one(
        "SELECT COUNT(*) AS total,"
        " SUM(CASE WHEN work_orders.status = 'completed' THEN 1 ELSE 0 END) AS done,"
        " MIN(CASE WHEN work_orders.status IN ('open','in_progress','on_hold')"
        " THEN plan_occurrences.due_on END) AS next_due"
        " FROM plan_occurrences JOIN work_orders"
        " ON work_orders.id = plan_occurrences.work_order_id"
        " WHERE plan_occurrences.plan_id = ?",
        (row["id"],),
    )
    result["occurrences"] = int(counts["total"] or 0) if counts else 0
    result["completed_occurrences"] = int(counts["done"] or 0) if counts else 0
    result["next_due_on"] = counts["next_due"] if counts else None
    return result


list_plans = entity.lister(
    "list_plans",
    _PLAN_SELECT,
    _PLAN_SPEC,
    "maintenance_plans.code",
    (
        ("asset_code", "assets.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "maintenance_plans.status",
            validate.choice_filter(PLAN_STATUSES, "status"),
        ),
    ),
)


def due_dates(plan: Row, horizon_end: date) -> list[date]:
    """Occurrence due dates from the plan start to the horizon.

    Month intervals anchor on the start day (Jan 31 -> Feb 28 ->
    Mar 31) via ``add_months`` on the original start, so a monthly
    plan never drifts. The plan end date caps the series.
    """
    start = parse_day(str(plan["starts_on"]))
    end = parse_day(str(plan["ends_on"])) if plan["ends_on"] else horizon_end
    limit = min(end, horizon_end)
    dates: list[date] = []
    step = 0
    while len(dates) <= _MAX_OCCURRENCES:
        if plan["interval_months"] is not None:
            due = add_months(start, step * int(plan["interval_months"]))
        else:
            due = start + timedelta(days=step * int(plan["interval_days"]))
        if due > limit:
            break
        dates.append(due)
        step += 1
    if len(dates) > _MAX_OCCURRENCES:
        raise ValidationError(
            f"plan {plan['code']} would generate over {_MAX_OCCURRENCES}"
            " occurrences in the horizon; shorten it",
            code="horizon_too_large",
        )
    return dates


def generate_occurrences(store: Store, actor: str, code: str, *, horizon_end: str) -> Payload:
    """Materialise missing occurrences as preventive work orders."""
    horizon = parse_day(horizon_end, "horizon_end")
    with store.transaction():
        plan = plan_row(store, code)
        if plan["status"] != "active":
            raise ConflictError(
                f"plan {code} is {plan['status']}; only active plans generate",
                code="plan_not_active",
            )
        created: list[str] = []
        existing = 0
        for due in due_dates(plan, horizon):
            found = store.fetch_one(
                "SELECT id FROM plan_occurrences WHERE plan_id = ? AND due_on = ?",
                (plan["id"], due.isoformat()),
            )
            if found is not None:
                existing += 1
                continue
            work_code = f"{plan['code']}-{due:%y%m%d}"
            if len(work_code) > 32:
                raise ValidationError(
                    f"generated work order code {work_code} exceeds 32 characters",
                    code="bad_code",
                )
            clash = store.fetch_one("SELECT id FROM work_orders WHERE code = ?", (work_code,))
            if clash is not None:
                raise ConflictError(
                    f"work order {work_code} already exists outside plan {code}",
                    code="code_clash",
                )
            scheduled_start = due - timedelta(days=int(plan["lead_days"]))
            add_work_order(
                store,
                actor,
                code=work_code,
                asset_code=str(plan["asset_code"]),
                title=str(plan["title"]),
                kind="preventive",
                priority=str(plan["priority"]),
                requires_permit=bool(plan["requires_permit"]),
                scheduled_start=f"{scheduled_start.isoformat()}T00:00:00Z",
                scheduled_end=f"{due.isoformat()}T00:00:00Z",
                assigned_to=str(plan["assigned_to"]),
            )
            work = store.fetch_one("SELECT id FROM work_orders WHERE code = ?", (work_code,))
            store.execute(
                "INSERT INTO plan_occurrences(plan_id, work_order_id, due_on, created_at)"
                " VALUES (?, ?, ?, ?)",
                (
                    plan["id"],
                    int(work["id"]) if work else 0,
                    due.isoformat(),
                    format_instant(now_utc()),
                ),
            )
            created.append(work_code)
        if created:
            store.audit(
                actor,
                "plan.generate",
                "maintenance_plan",
                str(plan["code"]),
                f"{len(created)} occurrences to {horizon.isoformat()}",
            )
        return {
            "plan": plan["code"],
            "horizon_end": horizon.isoformat(),
            "created": created,
            "created_count": len(created),
            "existing_count": existing,
        }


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
    if site_code is None:
        return store.fetch_all(f"{_OCCURRENCE_SELECT} ORDER BY plan_occurrences.due_on")
    return store.fetch_all(
        f"{_OCCURRENCE_SELECT} WHERE sites.code = ? ORDER BY plan_occurrences.due_on",
        (validate.require_code(site_code, "site"),),
    )


def due_report(
    store: Store, *, as_of: str, within_days: int = 30, site_code: str | None = None
) -> Payload:
    """Open occurrences due by ``as_of + within_days``, overdue first."""
    if within_days < 0:
        raise ValidationError("within_days must not be negative", code="negative_value")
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


def skip_occurrence(store: Store, actor: str, work_order_code: str) -> Payload:
    """Skip one planned occurrence by cancelling its work order.

    Only open occurrences can be skipped; work already started must
    be finished or cancelled through the work-order lifecycle, and
    the skip stays visible in compliance as a cancellation.
    """
    with store.transaction():
        row = store.fetch_one(
            f"{_OCCURRENCE_SELECT} WHERE work_orders.code = ?", (work_order_code,)
        )
        if row is None:
            raise ValidationError(
                f"work order {work_order_code} is not a plan occurrence",
                code="not_an_occurrence",
            )
        if row["work_status"] != "open":
            raise ConflictError(
                f"occurrence {work_order_code} is {row['work_status']}, not open",
                code="bad_transition",
            )
        set_work_status(store, actor, work_order_code, "cancelled")
        store.audit(actor, "plan.skip", "maintenance_plan", str(row["plan_code"]), work_order_code)
        return {
            "plan": row["plan_code"],
            "work_order": work_order_code,
            "due_on": row["due_on"],
            "status": "cancelled",
        }
