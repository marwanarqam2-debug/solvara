"""Preventive maintenance plans and occurrence generation.

A plan is the recurring obligation — inspect this array every three
months, torque-check that turbine every 90 days — and an occurrence
is one dated instance of it, materialised as a preventive work order
scheduled to finish by its due date. Generation is idempotent over a
horizon: re-running it creates only missing occurrences, so the
planning horizon can be rolled forward safely. Occurrence
generation lives in ``planning_occurrences`` and due/compliance/
workload reporting in ``planning_reports``; both are re-exported
here so callers keep one import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.assets import get_asset_row
from solvara.errors import ConflictError, ValidationError
from solvara.maintenance import PRIORITIES
from solvara.planning_occurrences import due_dates as due_dates
from solvara.planning_occurrences import generate_occurrences as generate_occurrences
from solvara.planning_occurrences import skip_occurrence as skip_occurrence
from solvara.planning_reports import compliance_report as compliance_report
from solvara.planning_reports import due_report as due_report
from solvara.planning_reports import workload_forecast as workload_forecast
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import now_stamp, parse_day

PLAN_STATUSES = ("active", "paused", "ended")
PLAN_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("paused", "ended"),
    "paused": ("active", "ended"),
    "ended": (),
}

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
    entity.bool_field("requires_permit"),
    entity.milli_field("estimated_hours", "estimated_hours_milli"),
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
    stamp = now_stamp()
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
    return entity.lifecycle_status(
        store,
        actor,
        table="maintenance_plans",
        label="maintenance plan",
        lookup=plan_row,
        code=code,
        target=status,
        transitions=PLAN_TRANSITIONS,
        audit_action="plan.status",
        entity="maintenance_plan",
        spec=_PLAN_SPEC,
        audit_detail=status,
    )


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
