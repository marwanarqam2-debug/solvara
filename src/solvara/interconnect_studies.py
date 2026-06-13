"""Interconnection studies and deposits.

Studies run in the queue's fixed order — feasibility, then
system-impact, then facilities — and a later study may only be
opened once its predecessor completed or was waived, so the record
can never show facilities work priced before the impact it prices
was studied. Completion is second-person and dated; a study's
maximum export may not promise more than the request asked for.
Deposits are application, study and security money: due, then paid,
then refunded or forfeited (or waived from due). Waiving,
refunding and forfeiting are second-person decisions; paying is
recorded by whoever received it.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.entity_decisions import second_person_dated_status
from solvara.interconnect_requests import require_live_request
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import require_non_negative, require_positive

STUDY_KINDS = ("feasibility", "system_impact", "facilities")
STUDY_STATUSES = ("planned", "in_progress", "completed", "waived", "cancelled")
STUDY_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("in_progress", "waived", "cancelled"),
    "in_progress": ("completed", "waived", "cancelled"),
    "completed": (),
    "waived": (),
    "cancelled": (),
}
_PREREQUISITE = {"system_impact": "feasibility", "facilities": "system_impact"}

_STUDY_SELECT = (
    "SELECT ix_studies.*, ix_requests.code AS request_code,"
    " ix_requests.status AS request_status,"
    " ix_requests.export_w AS request_export_w FROM ix_studies"
    " JOIN ix_requests ON ix_requests.id = ix_studies.request_id"
)
_STUDY_SPEC: entity.Spec = (
    "code",
    ("request", "request_code"),
    "kind",
    "started_on",
    "due_on",
    "cost_cents",
    entity.cents_field("cost_usd", "cost_cents"),
    "estimated_upgrade_cents",
    entity.cents_field("estimated_upgrade_usd", "estimated_upgrade_cents", optional=True),
    "max_export_w",
    entity.kw_field("max_export_kw", "max_export_w", optional=True),
    "status",
    "created_by",
    "completed_by",
    "completed_on",
    *entity.SPEC_TAIL,
)
study_row = entity.row_lookup(_STUDY_SELECT, "ix_studies", "interconnection study")
get_study = entity.presenter(study_row, _STUDY_SPEC)
list_studies = entity.lister(
    "list_studies",
    _STUDY_SELECT,
    _STUDY_SPEC,
    "ix_studies.started_on, ix_studies.code",
    (
        ("request_code", "ix_requests.code", validate.optional_code),
        ("kind", "ix_studies.kind", validate.choice_filter(STUDY_KINDS, "kind")),
        ("status", "ix_studies.status", validate.choice_filter(STUDY_STATUSES, "status")),
    ),
)


def add_study(
    store: Store,
    actor: str,
    *,
    code: str,
    request_code: str,
    kind: str,
    started_on: str,
    due_on: str,
    cost_cents: int,
    estimated_upgrade_cents: int | None = None,
    max_export_w: int | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, STUDY_KINDS, "kind")
    started = parse_day(started_on, "started_on").isoformat()
    due = parse_day(due_on, "due_on").isoformat()
    if due < started:
        raise errors.ValidationError("due_on precedes started_on", code="due_before_start")
    require_non_negative(cost_cents, "cost")
    if estimated_upgrade_cents is not None:
        require_non_negative(estimated_upgrade_cents, "estimated_upgrade")
    if max_export_w is not None:
        require_positive(max_export_w, "max_export")
    note = validate.optional_text(note, "note")
    with store.transaction():
        request = require_live_request(store, request_code)
        if request["status"] == "draft":
            raise errors.ConflictError(
                f"request {request_code} is still draft; studies need a queued request",
                code="ix_request_draft",
            )
        if max_export_w is not None and max_export_w > int(request["export_w"]):
            raise errors.ValidationError(
                "max_export may not exceed the requested export; refused, not clamped",
                code="max_export_above_request",
            )
        prerequisite = _PREREQUISITE.get(kind)
        if prerequisite is not None:
            done = store.fetch_one(
                "SELECT code FROM ix_studies WHERE request_id = ? AND kind = ?"
                " AND status IN ('completed','waived') LIMIT 1",
                (request["id"], prerequisite),
            )
            if done is None:
                raise errors.ConflictError(
                    f"{kind} study needs a completed or waived {prerequisite}"
                    f" study for {request_code} first",
                    code="ix_study_order",
                )
        clash = store.fetch_one(
            "SELECT code FROM ix_studies WHERE request_id = ? AND kind = ?"
            " AND status IN ('planned','in_progress','completed')",
            (request["id"], kind),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"request {request_code} already has {kind} study {clash['code']}",
                code="ix_study_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="ix_studies",
            label="interconnection study",
            values={
                "code": code,
                "request_id": request["id"],
                "kind": kind,
                "started_on": started,
                "due_on": due,
                "cost_cents": cost_cents,
                "estimated_upgrade_cents": estimated_upgrade_cents,
                "max_export_w": max_export_w,
                "status": "planned",
                "created_by": actor,
                "completed_by": None,
                "completed_on": None,
                "note": note,
            },
            audit_action="ixstudy.add",
            entity="ix_study",
            detail=f"{kind} for {request_code}",
            lookup=study_row,
            spec=_STUDY_SPEC,
        )


_STUDY_DECISION = entity.DatedDecision(
    anchor_column="started_on",
    audit_action="ixstudy.status",
    before_code="completed_before_started",
    by_column="completed_by",
    date_label="completed_on",
    decisive="completed",
    entity="ix_study",
    label="interconnection study",
    message="interconnection study {code} was opened by {actor};"
    " a second person must complete it",
    on_column="completed_on",
    table="ix_studies",
    transitions=STUDY_TRANSITIONS,
)


def set_study_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, STUDY_STATUSES, "status")
    day_or_today(on, "on")
    return second_person_dated_status(
        store,
        actor,
        lookup=study_row,
        get_one=get_study,
        code=code,
        target=target,
        on=on,
        decision=_STUDY_DECISION,
    )


DEPOSIT_KINDS = ("application", "study", "security")
DEPOSIT_STATUSES = ("due", "paid", "refunded", "forfeited", "waived")
DEPOSIT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "due": ("paid", "waived"),
    "paid": ("refunded", "forfeited"),
    "refunded": (),
    "forfeited": (),
    "waived": (),
}

_DEPOSIT_SELECT = (
    "SELECT ix_deposits.*, ix_requests.code AS request_code FROM ix_deposits"
    " JOIN ix_requests ON ix_requests.id = ix_deposits.request_id"
)
_DEPOSIT_SPEC: entity.Spec = (
    "code",
    ("request", "request_code"),
    "kind",
    "amount_cents",
    entity.cents_field("amount_usd", "amount_cents"),
    "due_on",
    "status",
    "created_by",
    "settled_by",
    "settled_on",
    *entity.SPEC_TAIL,
)
deposit_row = entity.row_lookup(_DEPOSIT_SELECT, "ix_deposits", "interconnection deposit")
get_deposit = entity.presenter(deposit_row, _DEPOSIT_SPEC)
list_deposits = entity.lister(
    "list_deposits",
    _DEPOSIT_SELECT,
    _DEPOSIT_SPEC,
    "ix_deposits.due_on, ix_deposits.code",
    (
        ("request_code", "ix_requests.code", validate.optional_code),
        ("kind", "ix_deposits.kind", validate.choice_filter(DEPOSIT_KINDS, "kind")),
        ("status", "ix_deposits.status", validate.choice_filter(DEPOSIT_STATUSES, "status")),
    ),
)


def add_deposit(
    store: Store,
    actor: str,
    *,
    code: str,
    request_code: str,
    kind: str,
    amount_cents: int,
    due_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, DEPOSIT_KINDS, "kind")
    require_positive(amount_cents, "amount")
    due = parse_day(due_on, "due_on").isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        request = require_live_request(store, request_code)
        return entity.create_row(
            store,
            actor,
            table="ix_deposits",
            label="interconnection deposit",
            values={
                "code": code,
                "request_id": request["id"],
                "kind": kind,
                "amount_cents": amount_cents,
                "due_on": due,
                "status": "due",
                "created_by": actor,
                "settled_by": None,
                "settled_on": None,
                "note": note,
            },
            audit_action="ixdeposit.add",
            entity="ix_deposit",
            detail=f"{kind} {amount_cents} cents for {request_code}",
            lookup=deposit_row,
            spec=_DEPOSIT_SPEC,
        )


def set_deposit_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, DEPOSIT_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = deposit_row(store, code)
        entity.check_transition(
            "interconnection deposit", code, str(row["status"]), target, DEPOSIT_TRANSITIONS
        )
        if target in ("waived", "refunded", "forfeited"):
            entity.require_second_person(
                row["created_by"],
                actor,
                f"deposit {code} was raised by {actor}; a second person must {target} it",
            )
        entity.apply_status_change(
            store,
            actor,
            table="ix_deposits",
            label="interconnection deposit",
            row=row,
            target=target,
            transitions=DEPOSIT_TRANSITIONS,
            audit_action="ixdeposit.status",
            entity="ix_deposit",
            extra={"settled_by": actor, "settled_on": day},
        )
        return get_deposit(store, code)


__all__ = [
    "DEPOSIT_KINDS",
    "DEPOSIT_STATUSES",
    "DEPOSIT_TRANSITIONS",
    "STUDY_KINDS",
    "STUDY_STATUSES",
    "STUDY_TRANSITIONS",
    "add_deposit",
    "add_study",
    "deposit_row",
    "get_deposit",
    "get_study",
    "list_deposits",
    "list_studies",
    "set_deposit_status",
    "set_study_status",
    "study_row",
]
