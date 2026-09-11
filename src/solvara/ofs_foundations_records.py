"""Offshore foundations: the scour allowance every record obeys.

Split from ``ofs_foundations`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``ofs_foundations``, which
import surface.
"""

from __future__ import annotations

from solvara import entity
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import ratio_bp

FOUNDATION_KINDS = ("monopile", "jacket", "tripod", "gravity")
FOUNDATION_STATUSES = ("draft", "active", "suspended", "retired")
FOUNDATION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "active", "suspended")

_SELECT = (
    "SELECT ofs_foundations.*, sites.code AS site_code"
    " FROM ofs_foundations"
    " JOIN sites ON sites.id = ofs_foundations.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "turbine_ref",
    "kind",
    "status",
    "installed_on",
    "water_depth_milli_m",
    entity.milli_field("water_depth_m", "water_depth_milli_m"),
    "pile_diameter_milli_m",
    entity.milli_field("pile_diameter_m", "pile_diameter_milli_m"),
    "embedment_milli_m",
    entity.milli_field("embedment_m", "embedment_milli_m"),
    "design_scour_milli_m",
    entity.milli_field("design_scour_m", "design_scour_milli_m"),
    "protection_radius_milli_m",
    entity.milli_field("protection_radius_m", "protection_radius_milli_m"),
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
foundation_row = entity.row_lookup(
    _SELECT, "ofs_foundations", "offshore foundation", "ofs_foundation_not_found"
)


def protection_area_milli_m2(radius_milli_m: int) -> int:
    """Protected bed area for a radius, milli-m2 (pi to 355/113)."""
    return 355 * radius_milli_m * radius_milli_m // 113_000


def embedment_ratio_bp(embedment_milli_m: int, water_depth_milli_m: int) -> int | None:
    """Embedment as a share of water depth, basis points."""
    return ratio_bp(embedment_milli_m, water_depth_milli_m)


def design_scour_share_bp(design_scour_milli_m: int, water_depth_milli_m: int) -> int | None:
    """Design scour allowance as a share of water depth, bp."""
    return ratio_bp(design_scour_milli_m, water_depth_milli_m)


def pile_slenderness_bp(embedment_milli_m: int, pile_diameter_milli_m: int) -> int | None:
    """Embedment over pile diameter in bp; None for gravity bases."""
    if pile_diameter_milli_m == 0:
        return None
    return ratio_bp(embedment_milli_m, pile_diameter_milli_m)


def radius_multiple_bp(protection_radius_milli_m: int, pile_diameter_milli_m: int) -> int | None:
    """Protection radius as a multiple of pile diameter, bp."""
    if pile_diameter_milli_m == 0:
        return None
    return ratio_bp(protection_radius_milli_m, pile_diameter_milli_m)


def foundation_totals(store: Store, foundation_id: object) -> Row:
    """Child-record figures derived from survey/rock/cable rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM ofs_surveys"
            "   WHERE foundation_id = ? AND status <> 'void')"
            "   AS surveys,"
            " (SELECT COUNT(*) FROM ofs_surveys"
            "   WHERE foundation_id = ? AND status = 'verified')"
            "   AS verified_surveys,"
            " (SELECT COUNT(*) FROM ofs_surveys"
            "   WHERE foundation_id = ? AND status = 'recorded')"
            "   AS unverified_surveys,"
            " (SELECT MAX(max_scour_milli_m) FROM ofs_surveys"
            "   WHERE foundation_id = ? AND status <> 'void')"
            "   AS deepest_scour_milli_m,"
            " (SELECT max_scour_milli_m FROM ofs_surveys"
            "   WHERE foundation_id = ? AND status = 'verified'"
            "   ORDER BY surveyed_on DESC, id DESC LIMIT 1)"
            "   AS latest_scour_milli_m,"
            " (SELECT coverage_bp FROM ofs_surveys"
            "   WHERE foundation_id = ? AND status = 'verified'"
            "   ORDER BY surveyed_on DESC, id DESC LIMIT 1)"
            "   AS latest_coverage_bp,"
            " (SELECT MAX(surveyed_on) FROM ofs_surveys"
            "   WHERE foundation_id = ? AND status = 'verified')"
            "   AS latest_surveyed_on,"
            " (SELECT COUNT(*) FROM ofs_rock_placements"
            "   WHERE foundation_id = ? AND status <> 'void')"
            "   AS placements,"
            " (SELECT COUNT(*) FROM ofs_rock_placements"
            "   WHERE foundation_id = ? AND status = 'completed')"
            "   AS completed_placements,"
            " (SELECT COUNT(*) FROM ofs_rock_placements"
            "   WHERE foundation_id = ? AND status = 'placing')"
            "   AS placing_placements,"
            " (SELECT COALESCE(SUM(mass_kg), 0)"
            "   FROM ofs_rock_placements"
            "   WHERE foundation_id = ?"
            "   AND status = 'completed') AS rock_kg_total,"
            " (SELECT COUNT(*) FROM ofs_cable_protections"
            "   WHERE foundation_id = ?"
            "   AND status NOT IN ('removed','void'))"
            "   AS cable_protections,"
            " (SELECT COUNT(*) FROM ofs_cable_protections"
            "   WHERE foundation_id = ? AND status = 'verified')"
            "   AS verified_cables,"
            " (SELECT COUNT(*) FROM ofs_cable_protections"
            "   WHERE foundation_id = ? AND status = 'installed')"
            "   AS unverified_cables",
            (foundation_id,) * 14,
        )
    )


def present_foundation(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = foundation_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "surveys",
            "verified_surveys",
            "unverified_surveys",
            "placements",
            "completed_placements",
            "placing_placements",
            "rock_kg_total",
            "cable_protections",
            "verified_cables",
            "unverified_cables",
        )
    )
    presented["deepest_scour_milli_m"] = totals["deepest_scour_milli_m"]
    presented["latest_scour_milli_m"] = totals["latest_scour_milli_m"]
    presented["latest_coverage_bp"] = totals["latest_coverage_bp"]
    presented["latest_surveyed_on"] = totals["latest_surveyed_on"]
    presented["protection_area_milli_m2"] = protection_area_milli_m2(
        int(row["protection_radius_milli_m"])
    )
    presented["embedment_ratio_bp"] = embedment_ratio_bp(
        int(row["embedment_milli_m"]), int(row["water_depth_milli_m"])
    )
    presented["design_scour_share_bp"] = design_scour_share_bp(
        int(row["design_scour_milli_m"]), int(row["water_depth_milli_m"])
    )
    presented["pile_slenderness_bp"] = pile_slenderness_bp(
        int(row["embedment_milli_m"]), int(row["pile_diameter_milli_m"])
    )
    presented["radius_multiple_bp"] = radius_multiple_bp(
        int(row["protection_radius_milli_m"]),
        int(row["pile_diameter_milli_m"]),
    )
    return presented


get_foundation = entity.derived_presenter(foundation_row, present_foundation)
