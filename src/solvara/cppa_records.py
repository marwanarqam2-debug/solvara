"""Corporate renewable PPA procurement: buyers and contracts.

Split from ``cppa`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``cppa``, which
import surface.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, validate
from solvara.entity_lifecycle import (
    DRAFT_ACTIVE_LIFECYCLE,
    DRAFT_LIFECYCLE,
    DRAFT_STATUSES,
)
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import ratio_bp, require_positive

SECTORS = ("technology", "manufacturing", "retail", "finance", "healthcare", "public", "other")
BUYER_STATUSES = entity.DRAFT_ACTIVE_STATUSES
BUYER_TRANSITIONS = DRAFT_ACTIVE_LIFECYCLE
CONTRACT_KINDS = ("physical", "virtual")
TECHNOLOGIES = ("solar", "wind", "hydro", "geothermal", "storage_hybrid")
CONTRACT_STATUSES = DRAFT_STATUSES
CONTRACT_TRANSITIONS = DRAFT_LIFECYCLE
MIN_TERM_DAYS = 365


def require_region(text: str, field: str = "region") -> str:
    """Grid/market region label, normalised upper-case (e.g. ERCOT)."""
    region = validate.require_name(text, field, max_len=40).upper()
    if any(not (char.isalnum() or char in "-_") for char in region):
        raise errors.ValidationError(
            f"{field} must be letters, digits, '-' or '_': {text!r}", code="bad_region"
        )
    return region


_BUYER_SELECT = "SELECT cpp_buyers.* FROM cpp_buyers"
_BUYER_SPEC: entity.Spec = (
    "code",
    "name",
    "sector",
    "region",
    "annual_load_wh",
    entity.kwh_field("annual_load_kwh", "annual_load_wh"),
    "target_cfe_bp",
    entity.bp_field("target_cfe_percent", "target_cfe_bp"),
    "target_year",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
buyer_row = entity.row_lookup(_BUYER_SELECT, "cpp_buyers", "corporate buyer")
require_live_buyer = entity.status_guard(
    buyer_row, "corporate buyer", forbidden={"retired": ("buyer_retired", "is retired")}
)


def verified_totals(store: Store, contract_id: object) -> Row:
    """Verified hourly load/generation/matched for one contract."""
    return entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS hours,"
            " COALESCE(SUM(load_wh), 0) AS load_wh,"
            " COALESCE(SUM(generation_wh), 0) AS generation_wh,"
            " COALESCE(SUM(MIN(load_wh, generation_wh)), 0) AS matched_wh"
            " FROM cpp_hours WHERE contract_id = ? AND status = 'verified'",
            (contract_id,),
        )
    )


def present_buyer(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _BUYER_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM cpp_contracts WHERE buyer_id = ?"
            "   AND status IN ('draft','active','suspended')) AS live_contracts,"
            " (SELECT COUNT(*) FROM cpp_contracts WHERE buyer_id = ?"
            "   AND status = 'active') AS active_contracts,"
            " (SELECT COALESCE(SUM(capacity_w), 0) FROM cpp_contracts"
            "   WHERE buyer_id = ? AND status = 'active') AS capacity_w,"
            " (SELECT COALESCE(SUM(annual_volume_wh), 0) FROM cpp_contracts"
            "   WHERE buyer_id = ? AND status = 'active') AS annual_volume_wh,"
            " (SELECT COALESCE(SUM(MIN(h.load_wh, h.generation_wh)), 0)"
            "   FROM cpp_hours h JOIN cpp_contracts c ON c.id = h.contract_id"
            "   WHERE c.buyer_id = ? AND h.status = 'verified') AS matched_wh,"
            " (SELECT COALESCE(SUM(h.load_wh), 0)"
            "   FROM cpp_hours h JOIN cpp_contracts c ON c.id = h.contract_id"
            "   WHERE c.buyer_id = ? AND h.status = 'verified') AS load_wh,"
            " (SELECT COALESCE(SUM(r.serial_end - r.serial_start + 1), 0)"
            "   FROM cpp_recs r JOIN cpp_contracts c ON c.id = r.contract_id"
            "   WHERE c.buyer_id = ? AND r.status = 'retired') AS recs_retired",
            (row["id"],) * 7,
        )
    )
    presented.update(
        entity.int_totals(totals, "live_contracts", "active_contracts", "recs_retired")
    )
    presented["active_capacity_w"] = int(totals["capacity_w"])
    presented["active_annual_volume_wh"] = int(totals["annual_volume_wh"])
    presented["verified_load_wh"] = int(totals["load_wh"])
    presented["verified_matched_wh"] = int(totals["matched_wh"])
    cfe_bp = ratio_bp(int(totals["matched_wh"]), int(totals["load_wh"]))
    presented["cfe_bp"] = cfe_bp
    presented["cfe_gap_bp"] = None if cfe_bp is None else int(row["target_cfe_bp"]) - cfe_bp
    presented["annual_cover_bp"] = ratio_bp(
        int(totals["annual_volume_wh"]), int(row["annual_load_wh"])
    )
    return presented


get_buyer = entity.derived_presenter(buyer_row, present_buyer)
list_buyers = entity.presenting_lister(
    "list_buyers",
    _BUYER_SELECT,
    _BUYER_SPEC,
    "cpp_buyers.code",
    (
        ("status", "cpp_buyers.status", validate.choice_filter(BUYER_STATUSES, "status")),
        ("sector", "cpp_buyers.sector", validate.choice_filter(SECTORS, "sector")),
    ),
    get_buyer,
)


def add_buyer(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    sector: str,
    region: str,
    annual_load_wh: int,
    target_cfe_bp: int,
    target_year: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    sector = validate.require_choice(sector, SECTORS, "sector")
    region = require_region(region)
    require_positive(annual_load_wh, "annual_load")
    if not 1 <= target_cfe_bp <= 10_000:
        raise errors.ValidationError(
            "target_cfe must be between 0.01% and 100%", code="target_cfe_out_of_range"
        )
    if not 2024 <= target_year <= 2100:
        raise errors.ValidationError(
            "target_year must be between 2024 and 2100", code="target_year_out_of_range"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        return entity.create_row(
            store,
            actor,
            table="cpp_buyers",
            label="corporate buyer",
            values={
                "code": code,
                "name": name,
                "sector": sector,
                "region": region,
                "annual_load_wh": annual_load_wh,
                "target_cfe_bp": target_cfe_bp,
                "target_year": target_year,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="cppabuyer.add",
            entity="cpp_buyer",
            detail=f"{sector} buyer in {region}",
            present_row=lambda s, c: get_buyer(s, c),
        )


def _buyer_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "retired":
            live = store.fetch_one(
                "SELECT code FROM cpp_contracts WHERE buyer_id = ?"
                " AND status IN ('draft','active','suspended') ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if live is not None:
                raise errors.ConflictError(
                    f"corporate buyer {code} still has live contract {live['code']}",
                    code="buyer_contracts_live",
                )

    return guard


set_buyer_status = entity.status_setter(
    BUYER_STATUSES,
    table="cpp_buyers",
    label="corporate buyer",
    lookup=buyer_row,
    transitions=BUYER_TRANSITIONS,
    audit_action="cppabuyer.status",
    entity="cpp_buyer",
    get_one=get_buyer,
    guard_factory=_buyer_guard,
)
