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

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.interconnect_requests import request_row, require_live_request
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import half_up_div, require_bp, require_non_negative, require_positive

UPGRADE_KINDS = ("network", "distribution", "protection", "metering", "communications")
UPGRADE_STATUSES = ("planned", "in_progress", "completed", "cancelled")
UPGRADE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("in_progress", "cancelled"),
    "in_progress": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
RESPONSIBLE_PARTIES = ("applicant", "utility", "shared")

_UPGRADE_SELECT = (
    "SELECT ix_upgrades.*, ix_requests.code AS request_code FROM ix_upgrades"
    " JOIN ix_requests ON ix_requests.id = ix_upgrades.request_id"
)
_UPGRADE_SPEC: entity.Spec = (
    "code",
    ("request", "request_code"),
    "kind",
    "name",
    "estimated_cents",
    entity.cents_field("estimated_usd", "estimated_cents"),
    "actual_cents",
    entity.cents_field("actual_usd", "actual_cents", optional=True),
    "share_bp",
    entity.bp_field("share_percent", "share_bp"),
    "responsible",
    "status",
    "created_by",
    "completed_on",
    *entity.SPEC_TAIL,
)
upgrade_row = entity.row_lookup(_UPGRADE_SELECT, "ix_upgrades", "network upgrade")


def present_upgrade(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _UPGRADE_SPEC)
    presented["applicant_estimated_cents"] = half_up_div(
        int(row["estimated_cents"]) * int(row["share_bp"]), 10000
    )
    presented["applicant_actual_cents"] = (
        None
        if row["actual_cents"] is None
        else half_up_div(int(row["actual_cents"]) * int(row["share_bp"]), 10000)
    )
    presented["over_estimate"] = bool(
        row["actual_cents"] is not None and int(row["actual_cents"]) > int(row["estimated_cents"])
    )
    return presented


get_upgrade = entity.derived_presenter(upgrade_row, present_upgrade)
list_upgrades = entity.presenting_lister(
    "list_upgrades",
    _UPGRADE_SELECT,
    _UPGRADE_SPEC,
    "ix_upgrades.code",
    (
        ("request_code", "ix_requests.code", validate.optional_code),
        ("kind", "ix_upgrades.kind", validate.choice_filter(UPGRADE_KINDS, "kind")),
        ("status", "ix_upgrades.status", validate.choice_filter(UPGRADE_STATUSES, "status")),
    ),
    get_upgrade,
)


def add_upgrade(
    store: Store,
    actor: str,
    *,
    code: str,
    request_code: str,
    kind: str,
    name: str,
    estimated_cents: int,
    share_bp: int,
    responsible: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, UPGRADE_KINDS, "kind")
    name = validate.require_name(name, "name")
    require_non_negative(estimated_cents, "estimated")
    require_bp(share_bp, "share")
    responsible = validate.require_choice(responsible, RESPONSIBLE_PARTIES, "responsible")
    if (responsible == "applicant") != (share_bp == 10000) or (responsible == "utility") != (
        share_bp == 0
    ):
        raise errors.ValidationError(
            "responsible party and share must agree: applicant 100%," " utility 0%, shared between",
            code="share_responsible_mismatch",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        request = require_live_request(store, request_code)
        if request["status"] == "draft":
            raise errors.ConflictError(
                f"request {request_code} is still draft; upgrades follow studies",
                code="ix_request_draft",
            )
        return entity.create_row(
            store,
            actor,
            table="ix_upgrades",
            label="network upgrade",
            values={
                "code": code,
                "request_id": request["id"],
                "kind": kind,
                "name": name,
                "estimated_cents": estimated_cents,
                "actual_cents": None,
                "share_bp": share_bp,
                "responsible": responsible,
                "status": "planned",
                "created_by": actor,
                "completed_on": None,
                "note": note,
            },
            audit_action="ixupgrade.add",
            entity="ix_upgrade",
            detail=f"{kind} {name} for {request_code}",
            present_row=lambda s, c: get_upgrade(s, c),
        )


def set_upgrade_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    actual_cents: int | None = None,
) -> Payload:
    target = validate.require_choice(status, UPGRADE_STATUSES, "status")
    day = day_or_today(on, "on")
    if actual_cents is not None:
        require_non_negative(actual_cents, "actual")
    with store.transaction():
        row = upgrade_row(store, code)
        entity.check_transition(
            "network upgrade", code, str(row["status"]), target, UPGRADE_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "completed":
            if actual_cents is None:
                raise errors.ValidationError(
                    "completing an upgrade records its actual cost",
                    code="actual_required",
                )
            extra = {"actual_cents": actual_cents, "completed_on": day}
        elif actual_cents is not None:
            raise errors.ValidationError(
                "actual cost is recorded only on completion", code="actual_not_on_complete"
            )
        entity.apply_status_change(
            store,
            actor,
            table="ix_upgrades",
            label="network upgrade",
            row=row,
            target=target,
            transitions=UPGRADE_TRANSITIONS,
            audit_action="ixupgrade.status",
            entity="ix_upgrade",
            extra=extra,
        )
        return get_upgrade(store, code)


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
