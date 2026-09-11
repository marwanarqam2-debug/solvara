"""Floating wind units: the platform envelope itself.

Split from ``fwm_units`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``fwm_units``, which
import surface.
"""

from __future__ import annotations

from solvara import entity
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import ratio_bp

UNIT_STATUSES = ("draft", "approved", "operating", "suspended", "retired")
UNIT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "retired"),
    "approved": ("operating", "retired"),
    "operating": ("suspended", "retired"),
    "suspended": ("operating", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "approved", "operating", "suspended")
PLATFORM_KINDS = ("semi_submersible", "spar", "tension_leg", "barge")
ANCHOR_KINDS = ("drag_embedment", "suction_pile", "driven_pile", "gravity", "plate")
MIN_DEPTH_MILLI_M = 10_000
MAX_DEPTH_MILLI_M = 2_000_000
MIN_TIP_CLEARANCE_MILLI_M = 10_000
MIN_PLANNED_LINES = 3
MAX_PLANNED_LINES = 24
DESIGN_SAFETY_FACTOR = 2

_SELECT = (
    "SELECT fwm_units.*, sites.code AS site_code,"
    " sites.status AS site_status FROM fwm_units"
    " JOIN sites ON sites.id = fwm_units.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "status",
    "platform_kind",
    "anchor_kind",
    "array_ref",
    "water_depth_milli_m",
    entity.milli_field("water_depth_m", "water_depth_milli_m"),
    "rated_w",
    entity.kw_field("rated_kw", "rated_w"),
    "rotor_diameter_milli_m",
    entity.milli_field("rotor_diameter_m", "rotor_diameter_milli_m"),
    "hub_height_milli_m",
    entity.milli_field("hub_height_m", "hub_height_milli_m"),
    "design_tension_milli_kn",
    entity.milli_field("design_tension_kn", "design_tension_milli_kn"),
    "watch_circle_milli_m",
    entity.milli_field("watch_circle_m", "watch_circle_milli_m"),
    "planned_lines",
    "starts_on",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
unit_row = entity.row_lookup(_SELECT, "fwm_units", "floating wind unit", "fwm_unit_not_found")


def line_totals(store: Store, unit_id: object) -> Row:
    """Line counts and breaking-load figures from live rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " COALESCE(SUM(status NOT IN ('void','retired')), 0) AS lines,"
            " COALESCE(SUM(status = 'operating'), 0) AS operating_lines,"
            " COALESCE(SUM(status = 'maintenance'), 0)"
            "   AS maintenance_lines,"
            " COALESCE(SUM(CASE WHEN status NOT IN ('void','retired')"
            "   THEN length_milli_m END), 0) AS line_length_milli_m,"
            " COALESCE(MIN(CASE WHEN status NOT IN ('void','retired')"
            "   THEN min_breaking_milli_kn END), 0)"
            "   AS weakest_breaking_milli_kn,"
            " COALESCE(SUM(CASE WHEN status = 'operating'"
            "   THEN pretension_milli_kn END), 0)"
            "   AS operating_pretension_milli_kn"
            " FROM fwm_lines WHERE unit_id = ?",
            (unit_id,),
        )
    )


def present_unit(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    spread = line_totals(store, row["id"])
    counts = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM fwm_surveys WHERE unit_id = ?"
            "   AND status = 'verified') AS verified_surveys,"
            " (SELECT COUNT(*) FROM fwm_surveys WHERE unit_id = ?"
            "   AND status = 'recorded') AS unverified_surveys,"
            " (SELECT COALESCE(MAX(max_tension_milli_kn), 0)"
            "   FROM fwm_surveys WHERE unit_id = ?"
            "   AND status = 'verified') AS peak_tension_milli_kn,"
            " (SELECT COALESCE(MAX(offset_milli_m), 0)"
            "   FROM fwm_surveys WHERE unit_id = ?"
            "   AND status = 'verified') AS peak_offset_milli_m,"
            " (SELECT COUNT(*) FROM fwm_checks WHERE unit_id = ?"
            "   AND status = 'recorded') AS unverified_checks,"
            " (SELECT COUNT(*) FROM fwm_checks WHERE unit_id = ?"
            "   AND status = 'verified' AND result = 'fail')"
            "   AS failed_checks",
            (row["id"],) * 6,
        )
    )
    presented.update(
        entity.int_totals(
            spread,
            "lines",
            "operating_lines",
            "maintenance_lines",
            "line_length_milli_m",
            "weakest_breaking_milli_kn",
            "operating_pretension_milli_kn",
        )
    )
    presented.update(
        entity.int_totals(
            counts,
            "verified_surveys",
            "unverified_surveys",
            "peak_tension_milli_kn",
            "peak_offset_milli_m",
            "unverified_checks",
            "failed_checks",
        )
    )
    design_kn = int(row["design_tension_milli_kn"])
    planned = int(row["planned_lines"])
    presented["tip_clearance_milli_m"] = int(row["hub_height_milli_m"]) - (
        int(row["rotor_diameter_milli_m"]) // 2
    )
    presented["watch_circle_bp_of_depth"] = ratio_bp(
        int(row["watch_circle_milli_m"]), int(row["water_depth_milli_m"])
    )
    presented["line_cover_bp"] = ratio_bp(int(spread["lines"]), planned)
    presented["operating_line_cover_bp"] = ratio_bp(int(spread["operating_lines"]), planned)
    presented["weakest_safety_factor_bp"] = (
        None
        if not int(spread["lines"])
        else ratio_bp(int(spread["weakest_breaking_milli_kn"]), design_kn)
    )
    presented["peak_tension_bp_of_design"] = (
        None
        if not int(counts["verified_surveys"])
        else ratio_bp(int(counts["peak_tension_milli_kn"]), design_kn)
    )
    presented["peak_offset_bp_of_watch"] = (
        None
        if not int(counts["verified_surveys"])
        else ratio_bp(int(counts["peak_offset_milli_m"]), int(row["watch_circle_milli_m"]))
    )
    return presented


get_unit = entity.derived_presenter(unit_row, present_unit)
