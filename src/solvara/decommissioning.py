"""Asset decommissioning plans with ordered safety steps.

Decommissioning is a workflow, not a status flip: a plan records why
the asset is being retired, then five steps must be completed in
order (isolate, make safe, remove, dispose or recycle, restore the
site) before a second person approves completion. Approval moves the
asset to decommissioned and retires its active meters in the same
transaction. Starting a plan is refused while the asset has an active
safety permit, open work, an unresolved fault, an open outage, or a
scheduled battery dispatch — those must be closed out first, in the
open, rather than swept away by the plan.
"""

from __future__ import annotations

from solvara.assets import get_asset_row
from solvara.entity import (
    Spec,
    lister,
    present,
    require_row,
    require_unique_code,
)
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc
from solvara.validate import (
    choice_filter,
    optional_code,
    optional_text,
    require_choice,
    require_code,
)

STEPS = ("isolate", "make_safe", "remove", "dispose_or_recycle", "restore_site")
PLAN_STATUSES = ("in_progress", "completed", "cancelled")

# Open items that block starting a plan: (table, status clause, label).
_BLOCKERS = (
    ("permits", "status = 'active'", "active safety permit"),
    ("work_orders", "status IN ('open', 'in_progress', 'on_hold')", "open work order"),
    ("faults", "status IN ('open', 'acknowledged')", "unresolved fault"),
    ("outages", "ends_at IS NULL", "open outage"),
    ("dispatch_plans", "status = 'scheduled'", "scheduled dispatch plan"),
)

_SPEC: Spec = (
    ("code", "code"),
    ("asset", "asset_code"),
    ("status", "status"),
    ("reason", "reason"),
    ("started_by", "started_by"),
    ("approved_by", "approved_by"),
    ("completed_at", "completed_at"),
    ("created_at", "created_at"),
)

_SELECT = (
    "SELECT decommission_plans.*, assets.code AS asset_code FROM decommission_plans"
    " JOIN assets ON assets.id = decommission_plans.asset_id"
)


def _plan_row(store: Store, code: str) -> Row:
    row = store.fetch_one(f"{_SELECT} WHERE decommission_plans.code = ?", (require_code(code),))
    return require_row(row, "decommission plan", code, "decommission_plan_not_found")


def _present_plan(store: Store, row: Row) -> Payload:
    presented = present(row, _SPEC)
    steps = store.fetch_all(
        "SELECT step, position, status, completed_by, completed_at, note"
        " FROM decommission_steps WHERE plan_id = ? ORDER BY position",
        (row["id"],),
    )
    presented["steps"] = [dict(step) for step in steps]
    presented["steps_completed"] = sum(1 for step in steps if step["status"] == "completed")
    presented["steps_total"] = len(steps)
    return presented


def start_plan(store: Store, actor: str, *, code: str, asset_code: str, reason: str) -> Payload:
    code = require_code(code)
    reason = optional_text(reason, "reason")
    if not reason:
        raise ValidationError("decommissioning requires a reason", code="note_required")
    now = format_instant(now_utc())
    with store.transaction():
        asset = get_asset_row(store, asset_code)
        if asset["status"] == "decommissioned":
            raise ConflictError(
                f"asset {asset_code} is already decommissioned", code="already_in_status"
            )
        require_unique_code(store, "decommission_plans", code, "decommission plan")
        existing = store.fetch_one(
            "SELECT code FROM decommission_plans WHERE asset_id = ?"
            " AND status = 'in_progress' LIMIT 1",
            (asset["id"],),
        )
        if existing is not None:
            raise ConflictError(
                f"asset {asset_code} already has decommission plan {existing['code']}",
                code="decommission_in_progress",
            )
        for table, clause, label in _BLOCKERS:
            blocker = store.fetch_one(
                f"SELECT code FROM {table} WHERE asset_id = ? AND {clause} LIMIT 1",  # noqa: S608
                (asset["id"],),
            )
            if blocker is not None:
                raise ConflictError(
                    f"asset {asset_code} has {label} {blocker['code']};"
                    " close it before decommissioning",
                    code="decommission_blocked",
                )
        store.execute(
            "INSERT INTO decommission_plans(code, asset_id, status, reason,"
            " started_by, created_at, updated_at)"
            " VALUES (?, ?, 'in_progress', ?, ?, ?, ?)",
            (code, asset["id"], reason, actor, now, now),
        )
        plan = _plan_row(store, code)
        for position, step in enumerate(STEPS, start=1):
            store.execute(
                "INSERT INTO decommission_steps(plan_id, step, position, status)"
                " VALUES (?, ?, ?, 'pending')",
                (plan["id"], step, position),
            )
        if asset["status"] in ("operating", "curtailed", "faulted"):
            store.execute(
                "UPDATE assets SET status = 'maintenance', updated_at = ? WHERE id = ?",
                (now, asset["id"]),
            )
        store.audit(
            actor, "decommission.start", "decommission_plan", code, f"{asset_code}: {reason}"
        )
        return _present_plan(store, plan)


def complete_step(store: Store, actor: str, code: str, *, step: str, note: str = "") -> Payload:
    step = require_choice(step, STEPS, "step")
    note = optional_text(note, "note")
    with store.transaction():
        plan = _plan_row(store, code)
        if plan["status"] != "in_progress":
            raise ConflictError(
                f"decommission plan {code} is {plan['status']}", code="already_in_status"
            )
        row = store.fetch_one(
            "SELECT * FROM decommission_steps WHERE plan_id = ? AND step = ?",
            (plan["id"], step),
        )
        if row is None:  # pragma: no cover - steps are created with the plan
            raise ConflictError(f"plan {code} has no step {step}", code="step_not_found")
        if row["status"] == "completed":
            raise ConflictError(
                f"step {step} of plan {code} is already completed", code="already_in_status"
            )
        earlier = store.fetch_one(
            "SELECT step FROM decommission_steps WHERE plan_id = ?"
            " AND position < ? AND status = 'pending' ORDER BY position LIMIT 1",
            (plan["id"], row["position"]),
        )
        if earlier is not None:
            raise ConflictError(
                f"step {earlier['step']} must be completed before {step}",
                code="step_out_of_order",
            )
        now = format_instant(now_utc())
        store.execute(
            "UPDATE decommission_steps SET status = 'completed', completed_by = ?,"
            " completed_at = ?, note = ? WHERE id = ?",
            (actor, now, note, row["id"]),
        )
        store.execute(
            "UPDATE decommission_plans SET updated_at = ? WHERE id = ?", (now, plan["id"])
        )
        store.audit(actor, "decommission.step", "decommission_plan", str(plan["code"]), step)
        return _present_plan(store, _plan_row(store, code))


def approve_plan(store: Store, actor: str, code: str) -> Payload:
    with store.transaction():
        plan = _plan_row(store, code)
        if plan["status"] != "in_progress":
            raise ConflictError(
                f"decommission plan {code} is {plan['status']}", code="already_in_status"
            )
        if actor == plan["started_by"]:
            raise ConflictError(
                "the person who started decommissioning cannot approve it",
                code="segregation_of_duties",
            )
        pending = store.fetch_all(
            "SELECT step FROM decommission_steps WHERE plan_id = ? AND status = 'pending'"
            " ORDER BY position",
            (plan["id"],),
        )
        if pending:
            names = ", ".join(str(row["step"]) for row in pending)
            raise ConflictError(
                f"decommission plan {code} has pending steps: {names}",
                code="steps_incomplete",
            )
        now = format_instant(now_utc())
        store.execute(
            "UPDATE assets SET status = 'decommissioned', updated_at = ? WHERE id = ?",
            (now, plan["asset_id"]),
        )
        retired = store.fetch_all(
            "SELECT code FROM meters WHERE asset_id = ? AND status = 'active'",
            (plan["asset_id"],),
        )
        store.execute(
            "UPDATE meters SET status = 'retired', updated_at = ?"
            " WHERE asset_id = ? AND status = 'active'",
            (now, plan["asset_id"]),
        )
        store.execute(
            "UPDATE decommission_plans SET status = 'completed', approved_by = ?,"
            " completed_at = ?, updated_at = ? WHERE id = ?",
            (actor, now, now, plan["id"]),
        )
        store.audit(
            actor,
            "decommission.approve",
            "decommission_plan",
            str(plan["code"]),
            f"asset {plan['asset_code']} decommissioned;" f" {len(retired)} meters retired",
        )
        result = _present_plan(store, _plan_row(store, code))
        result["retired_meters"] = [str(row["code"]) for row in retired]
        return result


def cancel_plan(store: Store, actor: str, code: str) -> Payload:
    with store.transaction():
        plan = _plan_row(store, code)
        if plan["status"] != "in_progress":
            raise ConflictError(
                f"decommission plan {code} is {plan['status']}", code="already_in_status"
            )
        store.execute(
            "UPDATE decommission_plans SET status = 'cancelled', updated_at = ? WHERE id = ?",
            (format_instant(now_utc()), plan["id"]),
        )
        store.audit(actor, "decommission.cancel", "decommission_plan", str(plan["code"]))
        return _present_plan(store, _plan_row(store, code))


def get_plan(store: Store, code: str) -> Payload:
    return _present_plan(store, _plan_row(store, code))


list_plans = lister(
    "list_plans",
    _SELECT,
    _SPEC,
    "decommission_plans.created_at, decommission_plans.code",
    (
        ("asset_code", "assets.code", optional_code),
        ("status", "decommission_plans.status", choice_filter(PLAN_STATUSES, "status")),
    ),
)
