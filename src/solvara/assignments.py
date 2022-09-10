"""Contractor assignments to work orders.

An assignment is the engagement record: which contractor works which
work order, in what role, from when. It lives beside the work order
rather than on it, so several firms can share one job and history
survives completion. Only active contractors with insurance covering
the start date may be assigned, closed work orders take no new
assignments, and a contractor cannot overlap themselves on one job.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.contractors import ASSIGNMENT_ROLES, ASSIGNMENT_STATUSES, contractor_row
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import format_instant, now_utc, parse_day

_SELECT = (
    "SELECT work_assignments.*, work_orders.code AS work_order_code,"
    " contractors.code AS contractor_code, assets.code AS asset_code,"
    " sites.code AS site_code FROM work_assignments"
    " JOIN work_orders ON work_orders.id = work_assignments.work_order_id"
    " JOIN contractors ON contractors.id = work_assignments.contractor_id"
    " JOIN assets ON assets.id = work_orders.asset_id"
    " JOIN sites ON sites.id = assets.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("work_order", "work_order_code"),
    ("contractor", "contractor_code"),
    ("asset", "asset_code"),
    ("site", "site_code"),
    "role",
    "starts_on",
    "ends_on",
    "status",
    "assigned_by",
)
assignment_row = entity.row_lookup(_SELECT, "work_assignments", "assignment")


def add_assignment(
    store: Store,
    actor: str,
    *,
    code: str,
    work_order_code: str,
    contractor_code: str,
    role: str = "lead",
    starts_on: str,
    ends_on: str | None = None,
) -> Payload:
    code = validate.require_code(code)
    role = validate.require_choice(role, ASSIGNMENT_ROLES, "role")
    start = parse_day(starts_on, "starts_on")
    end = parse_day(ends_on, "ends_on") if ends_on else None
    if end is not None and end <= start:
        raise ValidationError("ends_on must be after starts_on", code="bad_period")
    stamp = format_instant(now_utc())
    with store.transaction():
        contractor = contractor_row(store, contractor_code)
        if contractor["status"] != "active":
            raise ConflictError(
                f"contractor {contractor_code} is {contractor['status']}" " and cannot be assigned",
                code="contractor_not_active",
            )
        expiry = contractor["insurance_expiry_on"]
        if expiry is not None and start > parse_day(str(expiry)):
            raise ConflictError(
                f"contractor {contractor_code} insurance expired on {expiry}",
                code="insurance_expired",
            )
        work = entity.asset_entity_row(store, "work_orders", work_order_code, "work_order")
        if work["status"] in ("completed", "cancelled"):
            raise ConflictError(
                f"work order {work_order_code} is {work['status']}", code="work_closed"
            )
        overlap = store.fetch_one(
            "SELECT code FROM work_assignments WHERE work_order_id = ?"
            " AND contractor_id = ? AND status = 'active'"
            " AND starts_on < COALESCE(?, '9999-12-31')"
            " AND ? < COALESCE(ends_on, '9999-12-31') LIMIT 1",
            (work["id"], contractor["id"], end.isoformat() if end else None, start.isoformat()),
        )
        if overlap is not None:
            raise ConflictError(
                f"assignment {overlap['code']} already covers {contractor_code}"
                f" on {work_order_code} in that window",
                code="assignment_overlap",
            )
        entity.require_unique_code(store, "work_assignments", code, "assignment")
        store.execute(
            "INSERT INTO work_assignments(code, work_order_id, contractor_id, role,"
            " starts_on, ends_on, status, assigned_by, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)",
            (
                code,
                work["id"],
                contractor["id"],
                role,
                start.isoformat(),
                end.isoformat() if end else None,
                actor,
                stamp,
                stamp,
            ),
        )
        store.audit(
            actor,
            "assignment.add",
            "work_assignment",
            code,
            f"{contractor_code} on {work_order_code}",
        )
        return entity.present(assignment_row(store, code), _SPEC)


def get_assignment(store: Store, code: str) -> Payload:
    return entity.present(assignment_row(store, code), _SPEC)


list_assignments = entity.lister(
    "list_assignments",
    _SELECT,
    _SPEC,
    "work_assignments.starts_on, work_assignments.code",
    (
        ("contractor_code", "contractors.code", validate.optional_code),
        ("work_order_code", "work_orders.code", validate.optional_code),
        (
            "status",
            "work_assignments.status",
            validate.choice_filter(ASSIGNMENT_STATUSES, "status"),
        ),
    ),
)


def set_assignment_status(store: Store, actor: str, code: str, status: str) -> Payload:
    """Complete or cancel an active assignment; both are terminal."""
    target = validate.require_choice(status, ("completed", "cancelled"), "status")
    return entity.transitioned(
        store,
        actor,
        lookup=assignment_row,
        code=code,
        spec=_SPEC,
        table="work_assignments",
        label="assignment",
        allowed_from=("active",),
        target=target,
        entity="work_assignment",
        audit_action=f"assignment.{target}",
    )
