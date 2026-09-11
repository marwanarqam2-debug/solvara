"""Network upgrades and interconnection agreements.

An upgrade is network, distribution, protection, metering or
communications work the studies priced: an estimate, the share the
applicant bears (all of it, none of it, or a stated split — the
responsible party and the share must agree, in the schema too), and
an actual recorded when the work completes, never before. An
agreement may only execute once the facilities study completed,
earlier studies completed or were waived, and no deposit is still
due; executing it moves the request into the agreement state in
the same transaction, and one request carries at most one executed
agreement. Its export limit may not exceed what was requested.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, validate
from solvara.interconnect_requests import request_row, require_live_request
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import require_positive

from solvara.interconnect_agreements_records import (
    UPGRADE_KINDS as UPGRADE_KINDS,
    UPGRADE_STATUSES as UPGRADE_STATUSES,
    UPGRADE_TRANSITIONS as UPGRADE_TRANSITIONS,
    RESPONSIBLE_PARTIES as RESPONSIBLE_PARTIES,
    _UPGRADE_SELECT as _UPGRADE_SELECT,
    _UPGRADE_SPEC as _UPGRADE_SPEC,
    upgrade_row as upgrade_row,
    present_upgrade as present_upgrade,
    get_upgrade as get_upgrade,
    list_upgrades as list_upgrades,
    add_upgrade as add_upgrade,
    set_upgrade_status as set_upgrade_status,
)


AGREEMENT_KINDS = ("interconnection", "facilities_service", "engineering_procurement")
AGREEMENT_STATUSES = ("draft", "executed", "suspended", "expired", "terminated")
AGREEMENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("executed", "terminated"),
    "executed": ("suspended", "expired", "terminated"),
    "suspended": ("executed", "terminated"),
    "expired": (),
    "terminated": (),
}

_AGREEMENT_SELECT = (
    "SELECT ix_agreements.*, ix_requests.code AS request_code,"
    " ix_requests.status AS request_status FROM ix_agreements"
    " JOIN ix_requests ON ix_requests.id = ix_agreements.request_id"
)
_AGREEMENT_SPEC: entity.Spec = (
    "code",
    ("request", "request_code"),
    "kind",
    "signed_on",
    "effective_on",
    "expires_on",
    "export_limit_w",
    entity.kw_field("export_limit_kw", "export_limit_w"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
agreement_row = entity.row_lookup(_AGREEMENT_SELECT, "ix_agreements", "interconnection agreement")
get_agreement = entity.presenter(agreement_row, _AGREEMENT_SPEC)
list_agreements = entity.lister(
    "list_agreements",
    _AGREEMENT_SELECT,
    _AGREEMENT_SPEC,
    "ix_agreements.signed_on, ix_agreements.code",
    (
        ("request_code", "ix_requests.code", validate.optional_code),
        ("kind", "ix_agreements.kind", validate.choice_filter(AGREEMENT_KINDS, "kind")),
        ("status", "ix_agreements.status", validate.choice_filter(AGREEMENT_STATUSES, "status")),
    ),
)


def add_agreement(
    store: Store,
    actor: str,
    *,
    code: str,
    request_code: str,
    kind: str,
    signed_on: str,
    effective_on: str,
    expires_on: str,
    export_limit_w: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, AGREEMENT_KINDS, "kind")
    signed = parse_day(signed_on, "signed_on").isoformat()
    effective = parse_day(effective_on, "effective_on").isoformat()
    expires = parse_day(expires_on, "expires_on").isoformat()
    if effective < signed or expires <= effective:
        raise errors.ValidationError(
            "agreement dates must run signed <= effective < expires",
            code="agreement_dates_out_of_order",
        )
    require_positive(export_limit_w, "export_limit")
    note = validate.optional_text(note, "note")
    with store.transaction():
        request = require_live_request(store, request_code)
        if export_limit_w > int(request["export_w"]):
            raise errors.ValidationError(
                "export limit may not exceed the requested export; refused, not clamped",
                code="export_limit_above_request",
            )
        return entity.create_row(
            store,
            actor,
            table="ix_agreements",
            label="interconnection agreement",
            values={
                "code": code,
                "request_id": request["id"],
                "kind": kind,
                "signed_on": signed,
                "effective_on": effective,
                "expires_on": expires,
                "export_limit_w": export_limit_w,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="ixagreement.add",
            entity="ix_agreement",
            detail=f"{kind} for {request_code}",
            lookup=agreement_row,
            spec=_AGREEMENT_SPEC,
        )


def _execution_guard(store: Store, row: Row) -> None:
    request = request_row(store, str(row["request_code"]))
    if request["status"] not in ("in_study", "agreement"):
        raise errors.ConflictError(
            f"request {row['request_code']} is {request['status']};" " execution needs it in study",
            code="ix_request_not_in_study",
        )
    facilities = store.fetch_one(
        "SELECT code FROM ix_studies WHERE request_id = ? AND kind = 'facilities'"
        " AND status = 'completed' LIMIT 1",
        (request["id"],),
    )
    if facilities is None:
        raise errors.ConflictError(
            f"request {row['request_code']} has no completed facilities study",
            code="ix_facilities_incomplete",
        )
    open_study = store.fetch_one(
        "SELECT code FROM ix_studies WHERE request_id = ?"
        " AND status IN ('planned','in_progress') ORDER BY code LIMIT 1",
        (request["id"],),
    )
    if open_study is not None:
        raise errors.ConflictError(
            f"study {open_study['code']} is still open", code="ix_studies_open"
        )
    due = store.fetch_one(
        "SELECT code FROM ix_deposits WHERE request_id = ? AND status = 'due'"
        " ORDER BY code LIMIT 1",
        (request["id"],),
    )
    if due is not None:
        raise errors.ConflictError(f"deposit {due['code']} is still due", code="ix_deposit_unpaid")
    executed = store.fetch_one(
        "SELECT code FROM ix_agreements WHERE request_id = ? AND status = 'executed'"
        " AND id != ? LIMIT 1",
        (request["id"], row["id"]),
    )
    if executed is not None:
        raise errors.ConflictError(
            f"request {row['request_code']} already executed {executed['code']}",
            code="ix_agreement_exists",
        )


def set_agreement_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, AGREEMENT_STATUSES, "status")
    with store.transaction():
        row = agreement_row(store, code)
        entity.check_transition(
            "interconnection agreement",
            code,
            str(row["status"]),
            target,
            AGREEMENT_TRANSITIONS,
        )
        if target == "executed" and row["status"] == "draft":
            _execution_guard(store, row)
        entity.apply_status_change(
            store,
            actor,
            table="ix_agreements",
            label="interconnection agreement",
            row=row,
            target=target,
            transitions=AGREEMENT_TRANSITIONS,
            audit_action="ixagreement.status",
            entity="ix_agreement",
            expires_on=str(row["expires_on"]) if target == "expired" else None,
        )
        if target == "executed" and row["request_status"] == "in_study":
            request = request_row(store, str(row["request_code"]))
            entity.apply_status_change(
                store,
                actor,
                table="ix_requests",
                label="interconnection request",
                row=request,
                target="agreement",
                transitions={"in_study": ("agreement",)},
                audit_action="ixrequest.status",
                entity="ix_request",
                audit_detail=f"agreement {code} executed",
            )
        return get_agreement(store, code)
