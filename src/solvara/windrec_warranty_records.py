"""Blade warranties and warranty claims.

Split from ``windrec_warranty`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``windrec_warranty``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.entity_lifecycle import (
    DRAFT_LIFECYCLE,
    DRAFT_STATUSES,
)
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive
from solvara.windrec_blades import require_live_blade

WARRANTY_KINDS = ("blade", "leading_edge", "repair", "full_service")
WARRANTY_STATUSES = DRAFT_STATUSES
WARRANTY_TRANSITIONS = DRAFT_LIFECYCLE
CLAIM_STATUSES = ("reported", "submitted", "approved", "rejected", "settled", "withdrawn")
CLAIM_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "reported": ("submitted", "withdrawn"),
    "submitted": ("approved", "rejected", "withdrawn"),
    "approved": ("settled",),
    "rejected": (),
    "settled": (),
    "withdrawn": (),
}

_WARRANTY_SELECT = (
    "SELECT wr_warranties.*, wr_blades.code AS blade_code,"
    " assets.code AS asset_code FROM wr_warranties"
    " JOIN wr_blades ON wr_blades.id = wr_warranties.blade_id"
    " JOIN assets ON assets.id = wr_blades.asset_id"
)
_WARRANTY_SPEC: entity.Spec = (
    "code",
    ("blade", "blade_code"),
    ("asset", "asset_code"),
    "provider",
    "kind",
    "starts_on",
    "ends_on",
    "limit_cents",
    entity.cents_field("limit", "limit_cents"),
    "deductible_cents",
    entity.cents_field("deductible", "deductible_cents"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
warranty_row = entity.row_lookup(_WARRANTY_SELECT, "wr_warranties", "blade warranty")


def _settled_cents(store: Store, warranty_id: object) -> int:
    row = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(settled_cents), 0) AS settled"
            " FROM wr_warranty_claims WHERE warranty_id = ?"
            " AND status = 'settled'",
            (warranty_id,),
        )
    )
    return int(row["settled"])


def present_warranty(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _WARRANTY_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS claims,"
            " COALESCE(SUM(CASE WHEN status IN"
            "   ('reported','submitted','approved') THEN 1 ELSE 0 END), 0)"
            "   AS open_claims,"
            " COALESCE(SUM(CASE WHEN status = 'settled'"
            "   THEN settled_cents END), 0) AS settled"
            " FROM wr_warranty_claims WHERE warranty_id = ?",
            (row["id"],),
        )
    )
    presented.update(entity.int_totals(totals, "claims", "open_claims"))
    settled = int(totals["settled"])
    presented["settled_cents"] = settled
    presented["remaining_limit_cents"] = int(row["limit_cents"]) - settled
    presented["limit_used_bp"] = ratio_bp(settled, int(row["limit_cents"]))
    return presented


get_warranty = entity.derived_presenter(warranty_row, present_warranty)
list_warranties = entity.presenting_lister(
    "list_warranties",
    _WARRANTY_SELECT,
    _WARRANTY_SPEC,
    "wr_warranties.starts_on, wr_warranties.code",
    (
        ("blade_code", "wr_blades.code", validate.optional_code),
        ("kind", "wr_warranties.kind", validate.choice_filter(WARRANTY_KINDS, "kind")),
        (
            "status",
            "wr_warranties.status",
            validate.choice_filter(WARRANTY_STATUSES, "status"),
        ),
    ),
    get_warranty,
)


def add_warranty(
    store: Store,
    actor: str,
    *,
    code: str,
    blade_code: str,
    provider: str,
    kind: str,
    starts_on: str,
    ends_on: str,
    limit_cents: int,
    deductible_cents: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    provider = validate.require_name(provider, "provider")
    kind = validate.require_choice(kind, WARRANTY_KINDS, "kind")
    starts = parse_day(starts_on, "starts_on").isoformat()
    ends = parse_day(ends_on, "ends_on").isoformat()
    if ends <= starts:
        raise errors.ValidationError(
            "ends_on must be after starts_on", code="warranty_window_inverted"
        )
    require_positive(limit_cents, "limit")
    require_non_negative(deductible_cents, "deductible")
    if deductible_cents >= limit_cents:
        raise errors.ValidationError(
            "deductible must be below the warranty limit",
            code="deductible_past_limit",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        blade = require_live_blade(store, blade_code)
        clash = store.fetch_one(
            "SELECT code FROM wr_warranties WHERE blade_id = ? AND kind = ?"
            " AND status IN ('draft','active','suspended')"
            " AND starts_on < ? AND ? < ends_on ORDER BY code LIMIT 1",
            (blade["id"], kind, ends, starts),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"blade {blade_code} already has live {kind} warranty"
                f" {clash['code']} overlapping {starts}..{ends}",
                code="warranty_overlap",
            )
        return entity.create_row(
            store,
            actor,
            table="wr_warranties",
            label="blade warranty",
            values={
                "code": code,
                "blade_id": blade["id"],
                "provider": provider,
                "kind": kind,
                "starts_on": starts,
                "ends_on": ends,
                "limit_cents": limit_cents,
                "deductible_cents": deductible_cents,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="bladewarranty.add",
            entity="blade_warranty",
            detail=f"{kind} from {provider} on {blade_code}",
            present_row=lambda s, c: get_warranty(s, c),
        )
