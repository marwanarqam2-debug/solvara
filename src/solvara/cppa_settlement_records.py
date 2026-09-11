"""REC tracking/retirement and PPA settlement.

Split from ``cppa_settlement`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``cppa_settlement``, which
import surface.
"""

from __future__ import annotations

from solvara import cppa, entity, errors, validate
from solvara.entity_lifecycle import (
    CONFIRMED_SETTLED_LIFECYCLE,
    CONFIRMED_SETTLED_STATUSES,
)
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day

REGISTRIES = ("wreg", "nrets", "irec", "go", "mrets", "other")
REC_STATUSES = ("issued", "held", "retired", "cancelled", "expired")
REC_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "issued": ("held", "cancelled", "expired"),
    "held": ("retired", "cancelled", "expired"),
    "retired": (),
    "cancelled": (),
    "expired": (),
}
SETTLEMENT_STATUSES = CONFIRMED_SETTLED_STATUSES
SETTLEMENT_TRANSITIONS = CONFIRMED_SETTLED_LIFECYCLE

_REC_SELECT = (
    "SELECT cpp_recs.*, cpp_contracts.code AS contract_code,"
    " cpp_buyers.code AS buyer_code FROM cpp_recs"
    " JOIN cpp_contracts ON cpp_contracts.id = cpp_recs.contract_id"
    " JOIN cpp_buyers ON cpp_buyers.id = cpp_contracts.buyer_id"
)
_REC_SPEC: entity.Spec = (
    "code",
    ("contract", "contract_code"),
    ("buyer", "buyer_code"),
    "registry",
    "serial_start",
    "serial_end",
    "vintage_year",
    "issued_on",
    "status",
    "created_by",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
rec_row = entity.row_lookup(_REC_SELECT, "cpp_recs", "REC block")


def rec_quantity(row: Row) -> int:
    """Certificates in the block; one REC is one megawatt-hour."""
    return int(row["serial_end"]) - int(row["serial_start"]) + 1


def present_rec(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _REC_SPEC)
    presented["quantity"] = rec_quantity(row)
    presented["energy_mwh"] = rec_quantity(row)
    presented["energy_wh"] = rec_quantity(row) * 1_000_000
    return presented


get_rec = entity.derived_presenter(rec_row, present_rec)
list_recs = entity.presenting_lister(
    "list_recs",
    _REC_SELECT,
    _REC_SPEC,
    "cpp_recs.code",
    (
        ("contract_code", "cpp_contracts.code", validate.optional_code),
        ("status", "cpp_recs.status", validate.choice_filter(REC_STATUSES, "status")),
        ("registry", "cpp_recs.registry", validate.choice_filter(REGISTRIES, "registry")),
    ),
    get_rec,
)


def add_rec(
    store: Store,
    actor: str,
    *,
    code: str,
    contract_code: str,
    registry: str,
    serial_start: int,
    serial_end: int,
    vintage_year: int,
    issued_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    registry = validate.require_choice(registry, REGISTRIES, "registry")
    if serial_start <= 0 or serial_end < serial_start:
        raise errors.ValidationError(
            "serial range must be positive and ordered", code="bad_serial_range"
        )
    issued = parse_day(issued_on, "issued_on")
    if vintage_year != issued.year:
        raise errors.ValidationError(
            f"vintage_year {vintage_year} must match issued_on year {issued.year}",
            code="vintage_mismatch",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        contract = cppa.require_live_contract(store, contract_code)
        if not contract["rec_included"]:
            raise errors.ConflictError(
                f"contract {contract_code} does not include RECs", code="rec_not_included"
            )
        if not str(contract["starts_on"]) <= issued.isoformat() < str(contract["ends_on"]):
            raise errors.ValidationError(
                f"issued_on {issued} lies outside contract {contract_code} term",
                code="rec_outside_term",
            )
        overlap = store.fetch_one(
            "SELECT code FROM cpp_recs WHERE registry = ?"
            " AND status IN ('issued','held','retired')"
            " AND serial_start <= ? AND ? <= serial_end ORDER BY code LIMIT 1",
            (registry, serial_end, serial_start),
        )
        if overlap is not None:
            raise errors.ConflictError(
                f"serials {serial_start}-{serial_end} overlap REC block"
                f" {overlap['code']} in {registry}",
                code="rec_serial_overlap",
            )
        return entity.create_row(
            store,
            actor,
            table="cpp_recs",
            label="REC block",
            values={
                "code": code,
                "contract_id": contract["id"],
                "registry": registry,
                "serial_start": serial_start,
                "serial_end": serial_end,
                "vintage_year": vintage_year,
                "issued_on": issued.isoformat(),
                "status": "issued",
                "created_by": actor,
                "note": note,
            },
            audit_action="cpparec.add",
            entity="cpp_rec",
            detail=f"{registry} serials {serial_start}-{serial_end}",
            present_row=lambda s, c: get_rec(s, c),
        )
