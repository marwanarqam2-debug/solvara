"""Reduction shafts: the envelope burden is reduced in.

Split from ``dri_shafts`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``dri_shafts``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import ratio_bp

FEED_KINDS = ("pellet", "lump", "fines", "blend")
SHAFT_STATUSES = ("draft", "active", "suspended", "retired")
SHAFT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "active", "suspended")
# Highest burden temperature each feed tolerates before softening
# and clustering, milli-degrees C.
MAX_TEMP_MILLI_C = {
    "pellet": 1_050_000,
    "lump": 1_000_000,
    "fines": 950_000,
    "blend": 1_025_000,
}
# A reducing gas below this hydrogen share cannot hold
# metallization; the window floor may not be registered under it.
MIN_H2_FRACTION_BP = 5_000

_SELECT = (
    "SELECT dri_shafts.*, sites.code AS site_code"
    " FROM dri_shafts"
    " JOIN sites ON sites.id = dri_shafts.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "line_ref",
    "shaft_ref",
    "feed_kind",
    "status",
    "commissioned_on",
    "capacity_kg_day",
    "max_temp_milli_c",
    entity.milli_field("max_temp_c", "max_temp_milli_c"),
    "max_pressure_milli_bar",
    entity.milli_field("max_pressure_bar", "max_pressure_milli_bar"),
    "min_h2_fraction_bp",
    "max_h2_fraction_bp",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
shaft_row = entity.row_lookup(_SELECT, "dri_shafts", "reduction shaft", "dri_shaft_not_found")


require_range = validate.range_checker("dri")


def temp_ceiling_milli_c(feed_kind: str) -> int:
    """Highest burden temperature the feed kind tolerates."""
    return MAX_TEMP_MILLI_C[validate.require_choice(feed_kind, FEED_KINDS, "feed_kind")]


def h2_window_bp(min_h2_fraction_bp: int, max_h2_fraction_bp: int) -> int:
    """Width of the registered hydrogen-fraction window, in bp."""
    return max_h2_fraction_bp - min_h2_fraction_bp


def capacity_tonnes_day(capacity_kg_day: int) -> int:
    """Daily capacity in whole tonnes, for headline reporting."""
    return capacity_kg_day // 1_000


def shaft_totals(store: Store, shaft_id: object) -> Row:
    """Child-record figures derived from lot and safety rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM dri_lots"
            "   WHERE shaft_id = ? AND status <> 'void') AS lots,"
            " (SELECT COUNT(*) FROM dri_lots"
            "   WHERE shaft_id = ? AND status = 'verified')"
            "   AS verified_lots,"
            " (SELECT COUNT(*) FROM dri_lots"
            "   WHERE shaft_id = ? AND status = 'recorded')"
            "   AS unverified_lots,"
            " (SELECT COALESCE(SUM(output_kg), 0) FROM dri_lots"
            "   WHERE shaft_id = ? AND status = 'verified')"
            "   AS verified_output_kg,"
            " (SELECT COALESCE(SUM(output_kg), 0) FROM dri_lots"
            "   WHERE shaft_id = ? AND status = 'verified'"
            "   AND grade IN ('prime', 'standard')) AS prime_output_kg,"
            " (SELECT COALESCE(SUM(output_kg), 0) FROM dri_lots"
            "   WHERE shaft_id = ? AND status = 'verified'"
            "   AND grade = 'reject') AS reject_output_kg,"
            " (SELECT COALESCE(SUM(h2_consumed_nm3), 0)"
            "   FROM dri_lots"
            "   WHERE shaft_id = ? AND status = 'verified')"
            "   AS verified_h2_nm3,"
            " (SELECT COUNT(*) FROM dri_safety_checks"
            "   WHERE shaft_id = ? AND status <> 'void')"
            "   AS safety_checks,"
            " (SELECT COUNT(*) FROM dri_safety_checks"
            "   WHERE shaft_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_checks,"
            " (SELECT COUNT(*) FROM dri_safety_checks"
            "   WHERE shaft_id = ? AND status = 'recorded')"
            "   AS unverified_checks,"
            " (SELECT MAX(checked_on) FROM dri_safety_checks"
            "   WHERE shaft_id = ? AND status <> 'void')"
            "   AS last_checked_on",
            (shaft_id,) * 11,
        )
    )


def present_shaft(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = shaft_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "lots",
            "verified_lots",
            "unverified_lots",
            "verified_output_kg",
            "prime_output_kg",
            "reject_output_kg",
            "verified_h2_nm3",
            "safety_checks",
            "failed_checks",
            "unverified_checks",
        )
    )
    presented["last_checked_on"] = totals["last_checked_on"]
    presented["h2_window_bp"] = h2_window_bp(
        int(row["min_h2_fraction_bp"]), int(row["max_h2_fraction_bp"])
    )
    presented["temp_headroom_milli_c"] = temp_ceiling_milli_c(str(row["feed_kind"])) - int(
        row["max_temp_milli_c"]
    )
    presented["capacity_tonnes_day"] = capacity_tonnes_day(int(row["capacity_kg_day"]))
    presented["prime_share_bp"] = ratio_bp(
        int(totals["prime_output_kg"]), int(totals["verified_output_kg"])
    )
    presented["reject_bp"] = ratio_bp(
        int(totals["reject_output_kg"]), int(totals["verified_output_kg"])
    )
    output = int(totals["verified_output_kg"])
    presented["specific_h2_milli_nm3_per_kg"] = (
        int(totals["verified_h2_nm3"]) * 1_000 // output if output else None
    )
    return presented
