"""Interconnection milestones and withdrawals.

Milestones are the dated promises between agreement and connection
— site control, permits, equipment, construction, commissioning,
commercial operation — one live promise per kind per request.
Completion is second-person and dated; a milestone may instead be
missed or waived, and either blocks connection until replaced.
A withdrawal is requested with its refund figure, decided
second-person, and approval withdraws the request itself in the
same transaction, freeing its queue position at once. The refund
may not exceed deposits actually paid and still held.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.interconnect_requests import REQUEST_TRANSITIONS, request_row, require_live_request
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import require_non_negative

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


WITHDRAWAL_STATUSES = ("requested", "approved", "rejected", "processed")
WITHDRAWAL_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "requested": ("approved", "rejected"),
    "approved": ("processed",),
    "rejected": (),
    "processed": (),
}

_WITHDRAWAL_SELECT = (
    "SELECT ix_withdrawals.*, ix_requests.code AS request_code,"
    " ix_requests.status AS request_status FROM ix_withdrawals"
    " JOIN ix_requests ON ix_requests.id = ix_withdrawals.request_id"
)
_WITHDRAWAL_SPEC: entity.Spec = (
    "code",
    ("request", "request_code"),
    "requested_on",
    "reason",
    "refund_cents",
    entity.cents_field("refund_usd", "refund_cents"),
    "status",
    "created_by",
    "decided_by",
    "decided_on",
    *entity.SPEC_TAIL,
)
withdrawal_row = entity.row_lookup(
    _WITHDRAWAL_SELECT, "ix_withdrawals", "interconnection withdrawal"
)
get_withdrawal = entity.presenter(withdrawal_row, _WITHDRAWAL_SPEC)
list_withdrawals = entity.lister(
    "list_withdrawals",
    _WITHDRAWAL_SELECT,
    _WITHDRAWAL_SPEC,
    "ix_withdrawals.requested_on, ix_withdrawals.code",
    (
        ("request_code", "ix_requests.code", validate.optional_code),
        ("status", "ix_withdrawals.status", validate.choice_filter(WITHDRAWAL_STATUSES, "status")),
    ),
)


def _paid_deposits_cents(store: Store, request_id: object) -> int:
    row = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(amount_cents), 0) AS total FROM ix_deposits"
            " WHERE request_id = ? AND status = 'paid'",
            (request_id,),
        )
    )
    return int(row["total"])


def add_withdrawal(
    store: Store,
    actor: str,
    *,
    code: str,
    request_code: str,
    requested_on: str,
    reason: str,
    refund_cents: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    requested = parse_day(requested_on, "requested_on").isoformat()
    reason = validate.require_name(reason, "reason")
    require_non_negative(refund_cents, "refund")
    note = validate.optional_text(note, "note")
    with store.transaction():
        request = require_live_request(store, request_code)
        if requested < str(request["submitted_on"]):
            raise errors.ValidationError(
                "requested_on precedes the request submission",
                code="withdrawal_before_request",
            )
        held = _paid_deposits_cents(store, request["id"])
        if refund_cents > held:
            raise errors.ValidationError(
                f"refund {refund_cents} exceeds paid deposits held {held};" " refused, not clamped",
                code="refund_above_deposits",
            )
        clash = store.fetch_one(
            "SELECT code FROM ix_withdrawals WHERE request_id = ?"
            " AND status IN ('requested','approved')",
            (request["id"],),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"request {request_code} already has withdrawal {clash['code']} open",
                code="ix_withdrawal_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="ix_withdrawals",
            label="interconnection withdrawal",
            values={
                "code": code,
                "request_id": request["id"],
                "requested_on": requested,
                "reason": reason,
                "refund_cents": refund_cents,
                "status": "requested",
                "created_by": actor,
                "decided_by": None,
                "decided_on": None,
                "note": note,
            },
            audit_action="ixwithdrawal.add",
            entity="ix_withdrawal",
            detail=f"withdraw {request_code}: {reason}",
            lookup=withdrawal_row,
            spec=_WITHDRAWAL_SPEC,
        )


def set_withdrawal_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, WITHDRAWAL_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = withdrawal_row(store, code)
        entity.check_transition(
            "interconnection withdrawal",
            code,
            str(row["status"]),
            target,
            WITHDRAWAL_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target in ("approved", "rejected"):
            entity.require_second_person(
                row["created_by"],
                actor,
                f"withdrawal {code} was requested by {actor};" " a second person must decide it",
            )
            if day < str(row["requested_on"]):
                raise errors.ValidationError(
                    f"decided_on {day} precedes requested_on {row['requested_on']}",
                    code="decided_before_requested",
                )
            extra = {"decided_by": actor, "decided_on": day}
        if target == "approved":
            request = request_row(store, str(row["request_code"]))
            held = _paid_deposits_cents(store, request["id"])
            if int(row["refund_cents"]) > held:
                raise errors.ConflictError(
                    f"refund {row['refund_cents']} now exceeds paid deposits" f" held {held}",
                    code="refund_above_deposits",
                )
            transitions = {
                state: (*targets, "withdrawn") if state != "connected" else targets
                for state, targets in REQUEST_TRANSITIONS.items()
            }
            entity.apply_status_change(
                store,
                actor,
                table="ix_requests",
                label="interconnection request",
                row=request,
                target="withdrawn",
                transitions=transitions,
                audit_action="ixrequest.status",
                entity="ix_request",
                audit_detail=f"withdrawal {code} approved",
            )
        entity.apply_status_change(
            store,
            actor,
            table="ix_withdrawals",
            label="interconnection withdrawal",
            row=row,
            target=target,
            transitions=WITHDRAWAL_TRANSITIONS,
            audit_action="ixwithdrawal.status",
            entity="ix_withdrawal",
            extra=extra,
        )
        return get_withdrawal(store, code)
