"""Interconnection milestones and withdrawals.

Split from ``interconnect_milestones`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``interconnect_milestones``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.interconnect_requests import request_row, require_live_request
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_or_today, parse_day

MILESTONE_KINDS = (
    "site_control",
    "permits",
    "equipment",
    "construction",
    "commissioning",
    "commercial_operation",
)
MILESTONE_STATUSES = ("pending", "completed", "missed", "waived")
MILESTONE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "pending": ("completed", "missed", "waived"),
    "completed": (),
    "missed": (),
    "waived": (),
}

_MILESTONE_SELECT = (
    "SELECT ix_milestones.*, ix_requests.code AS request_code FROM ix_milestones"
    " JOIN ix_requests ON ix_requests.id = ix_milestones.request_id"
)
_MILESTONE_SPEC: entity.Spec = (
    "code",
    ("request", "request_code"),
    "kind",
    "due_on",
    "status",
    "created_by",
    "completed_by",
    "completed_on",
    *entity.SPEC_TAIL,
)
milestone_row = entity.row_lookup(_MILESTONE_SELECT, "ix_milestones", "interconnection milestone")
get_milestone = entity.presenter(milestone_row, _MILESTONE_SPEC)
list_milestones = entity.lister(
    "list_milestones",
    _MILESTONE_SELECT,
    _MILESTONE_SPEC,
    "ix_milestones.due_on, ix_milestones.code",
    (
        ("request_code", "ix_requests.code", validate.optional_code),
        ("kind", "ix_milestones.kind", validate.choice_filter(MILESTONE_KINDS, "kind")),
        ("status", "ix_milestones.status", validate.choice_filter(MILESTONE_STATUSES, "status")),
    ),
)


def add_milestone(
    store: Store,
    actor: str,
    *,
    code: str,
    request_code: str,
    kind: str,
    due_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, MILESTONE_KINDS, "kind")
    due = parse_day(due_on, "due_on").isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        request = require_live_request(store, request_code)
        if due < str(request["submitted_on"]):
            raise errors.ValidationError(
                "milestone due_on precedes the request submission",
                code="milestone_before_request",
            )
        clash = store.fetch_one(
            "SELECT code FROM ix_milestones WHERE request_id = ? AND kind = ?"
            " AND status IN ('pending','completed')",
            (request["id"], kind),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"request {request_code} already has {kind} milestone {clash['code']}",
                code="ix_milestone_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="ix_milestones",
            label="interconnection milestone",
            values={
                "code": code,
                "request_id": request["id"],
                "kind": kind,
                "due_on": due,
                "status": "pending",
                "created_by": actor,
                "completed_by": None,
                "completed_on": None,
                "note": note,
            },
            audit_action="ixmilestone.add",
            entity="ix_milestone",
            detail=f"{kind} due {due} for {request_code}",
            lookup=milestone_row,
            spec=_MILESTONE_SPEC,
        )


def set_milestone_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, MILESTONE_STATUSES, "status")
    # Completion may precede the due date: early is good, so the
    # anchor is the request submission, checked below.
    day = day_or_today(on, "on")
    with store.transaction():
        row = milestone_row(store, code)
        entity.check_transition(
            "interconnection milestone", code, str(row["status"]), target, MILESTONE_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "completed":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"milestone {code} was set by {actor}; a second person must complete it",
            )
            request = request_row(store, str(row["request_code"]))
            if day < str(request["submitted_on"]):
                raise errors.ValidationError(
                    f"completed_on {day} precedes request submission" f" {request['submitted_on']}",
                    code="completed_before_request",
                )
            extra = {"completed_by": actor, "completed_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ix_milestones",
            label="interconnection milestone",
            row=row,
            target=target,
            transitions=MILESTONE_TRANSITIONS,
            audit_action="ixmilestone.status",
            entity="ix_milestone",
            extra=extra,
        )
        return get_milestone(store, code)
