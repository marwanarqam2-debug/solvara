"""Network upgrades and interconnection agreements.

Split from ``interconnect_agreements`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``interconnect_agreements``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.interconnect_requests import require_live_request
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today
from solvara.units import half_up_div, require_bp, require_non_negative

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
