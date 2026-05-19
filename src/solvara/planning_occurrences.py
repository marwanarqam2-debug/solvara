"""Plan occurrence generation and skipping.

Split from ``planning`` (the plan register) at the occurrence seam:
a plan is the recurring obligation, an occurrence is one dated
instance materialised as a preventive work order. Generation is
idempotent over a horizon, and skipping cancels the work order so
the skip stays visible in compliance as a cancellation.
"""

from __future__ import annotations

from datetime import date

from solvara import planning
from solvara.errors import ConflictError, ValidationError
from solvara.maintenance import add_work_order, set_work_status
from solvara.planning_reports import _OCCURRENCE_SELECT
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import add_months, now_stamp, parse_day, shifted_day

_MAX_OCCURRENCES = 366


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
            offset_months = step * int(plan["interval_months"])
            if start.year * 12 + (start.month - 1) + offset_months > 9999 * 12 + 11:
                break
            due = add_months(start, offset_months)
        else:
            offset_days = step * int(plan["interval_days"])
            if offset_days > (limit - start).days:
                break
            due = shifted_day(start, offset_days, "due_on")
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
        plan = planning.plan_row(store, code)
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
            scheduled_start = shifted_day(due, -int(plan["lead_days"]), "scheduled_start")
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
                    now_stamp(),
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
