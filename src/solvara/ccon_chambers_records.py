"""Curing chambers: where concrete mineralises injected CO2.

Split from ``ccon_chambers`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``ccon_chambers``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.render import Payload
from solvara.store import Row, Store

PRODUCT_KINDS = ("precast", "masonry_block", "paver")
CHAMBER_MODES = ("sealed", "tunnel", "drum")
CHAMBER_STATUSES = ("draft", "active", "suspended", "retired")
CHAMBER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "active", "suspended")
# Largest batch each mode credibly holds, milli-m3: a drum is
# tens of cubic metres, a tunnel a thousand.
MAX_CAPACITY_M3_MILLI = {"sealed": 200_000, "tunnel": 1_000_000, "drum": 50_000}
# Highest CO2 concentration each mode credibly holds, bp: only
# a sealed chamber holds near-pure CO2.
MAX_CONC_BP = {"sealed": 10_000, "tunnel": 8_000, "drum": 6_000}
# Purity floor a chamber must demand per product, bp: precast
# structural work is the least tolerant of a dirty supply.
MIN_PURITY_FLOOR_BP = {"precast": 9_900, "masonry_block": 9_800, "paver": 9_800}
# Credible promise ceilings: uptake above 60 kg/m3 or strength
# above 80 MPa is not carbonation curing, it is marketing.
MAX_UPTAKE_PROMISE_KG_M3_MILLI = 60_000
MAX_STRENGTH_PROMISE_MPA_MILLI = 80_000

require_range = validate.range_checker("ccon")

_SELECT = (
    "SELECT ccon_chambers.*, sites.code AS site_code"
    " FROM ccon_chambers"
    " JOIN sites ON sites.id = ccon_chambers.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "plant_ref",
    "chamber_ref",
    "product_kind",
    "chamber_mode",
    "status",
    "commissioned_on",
    "capacity_m3_milli",
    "max_co2_conc_bp",
    "min_purity_bp",
    "min_uptake_kg_m3_milli",
    "min_strength_mpa_milli",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
chamber_row = entity.row_lookup(
    _SELECT, "ccon_chambers", "curing chamber", "ccon_chamber_not_found"
)


def capacity_cap_m3_milli(chamber_mode: str) -> int:
    """Largest batch the chamber mode credibly holds."""
    return MAX_CAPACITY_M3_MILLI[
        validate.require_choice(chamber_mode, CHAMBER_MODES, "chamber_mode")
    ]


def conc_cap_bp(chamber_mode: str) -> int:
    """Highest CO2 concentration the chamber mode credibly holds."""
    return MAX_CONC_BP[validate.require_choice(chamber_mode, CHAMBER_MODES, "chamber_mode")]


def chamber_totals(store: Store, chamber_id: object) -> Row:
    """Child-record figures derived from lot, batch, check rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM ccon_co2_lots"
            "   WHERE chamber_id = ? AND status = 'approved')"
            "   AS approved_lots,"
            " (SELECT COUNT(*) FROM ccon_co2_lots"
            "   WHERE chamber_id = ? AND status <> 'rejected')"
            "   AS lots,"
            " (SELECT COUNT(*) FROM ccon_batches"
            "   WHERE chamber_id = ? AND status <> 'void')"
            "   AS batches,"
            " (SELECT COUNT(*) FROM ccon_batches"
            "   WHERE chamber_id = ? AND status = 'verified')"
            "   AS verified_batches,"
            " (SELECT COUNT(*) FROM ccon_batches"
            "   WHERE chamber_id = ? AND status = 'recorded')"
            "   AS unverified_batches,"
            " (SELECT COALESCE(SUM(uptake_kg_milli), 0)"
            "   FROM ccon_batches"
            "   WHERE chamber_id = ? AND status = 'verified')"
            "   AS verified_uptake_kg_milli,"
            " (SELECT COALESCE(SUM(concrete_m3_milli), 0)"
            "   FROM ccon_batches"
            "   WHERE chamber_id = ? AND status = 'verified')"
            "   AS verified_concrete_m3_milli,"
            " (SELECT COUNT(*) FROM ccon_batches"
            "   WHERE chamber_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_batches,"
            " (SELECT MAX(cured_on) FROM ccon_batches"
            "   WHERE chamber_id = ? AND status <> 'void')"
            "   AS last_batch_on,"
            " (SELECT COUNT(*) FROM ccon_checks"
            "   WHERE chamber_id = ? AND status <> 'void')"
            "   AS checks,"
            " (SELECT COUNT(*) FROM ccon_checks"
            "   WHERE chamber_id = ? AND status = 'recorded')"
            "   AS unverified_checks,"
            " (SELECT COUNT(*) FROM ccon_checks"
            "   WHERE chamber_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_checks",
            (chamber_id,) * 12,
        )
    )


def present_chamber(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = chamber_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "approved_lots",
            "lots",
            "batches",
            "verified_batches",
            "unverified_batches",
            "verified_uptake_kg_milli",
            "verified_concrete_m3_milli",
            "failed_batches",
            "checks",
            "unverified_checks",
            "failed_checks",
        )
    )
    presented["last_batch_on"] = totals["last_batch_on"]
    presented["unverified_count"] = int(totals["unverified_batches"]) + int(
        totals["unverified_checks"]
    )
    return presented


get_chamber = entity.derived_presenter(chamber_row, present_chamber)
