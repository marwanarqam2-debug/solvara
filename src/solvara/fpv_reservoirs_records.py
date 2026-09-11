"""Floating-solar reservoirs and water-level monitoring.

Split from ``fpv_reservoirs`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``fpv_reservoirs``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.entity_lifecycle import DRAFT_ACTIVE_LIFECYCLE
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import ratio_bp

RESERVOIR_KINDS = (
    "reservoir",
    "lake",
    "pond",
    "quarry",
    "tailings_dam",
    "irrigation",
)
RESERVOIR_STATUSES = entity.DRAFT_ACTIVE_STATUSES
RESERVOIR_TRANSITIONS = DRAFT_ACTIVE_LIFECYCLE
LEVEL_STATUSES = entity.RECORDED_VERIFIED_STATUSES
LEVEL_TRANSITIONS = entity.RECORDED_VERIFIED_LIFECYCLE

_RESERVOIR_SELECT = (
    "SELECT fpv_reservoirs.*, sites.code AS site_code,"
    " sites.status AS site_status FROM fpv_reservoirs"
    " JOIN sites ON sites.id = fpv_reservoirs.site_id"
)
_RESERVOIR_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "kind",
    "surface_area_m2",
    "max_coverage_bp",
    entity.bp_field("max_coverage_percent", "max_coverage_bp"),
    "min_level_milli_m",
    entity.milli_field("min_level_m", "min_level_milli_m"),
    "max_level_milli_m",
    entity.milli_field("max_level_m", "max_level_milli_m"),
    "max_depth_milli_m",
    entity.milli_field("max_depth_m", "max_depth_milli_m"),
    "status",
    "commissioned_on",
    "created_by",
    *entity.SPEC_TAIL,
)
reservoir_row = entity.row_lookup(_RESERVOIR_SELECT, "fpv_reservoirs", "floating reservoir")
require_live_reservoir = entity.status_guard(
    reservoir_row,
    "floating reservoir",
    forbidden={"retired": ("reservoir_retired", "is retired")},
)
require_active_reservoir = entity.status_guard(
    reservoir_row,
    "floating reservoir",
    forbidden={"retired": ("reservoir_retired", "is retired")},
    required=("active", "reservoir_not_active", "; this needs an active reservoir"),
)


def coverage_limit_m2(row: Row) -> int:
    """Footprint cap in m2: the coverage share of the surface, floored."""
    return int(row["surface_area_m2"]) * int(row["max_coverage_bp"]) // 10000


def present_reservoir(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _RESERVOIR_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM fpv_arrays WHERE reservoir_id = ?"
            "   AND status != 'retired') AS arrays,"
            " (SELECT COUNT(*) FROM fpv_arrays WHERE reservoir_id = ?"
            "   AND status = 'active') AS active_arrays,"
            " (SELECT COALESCE(SUM(footprint_m2), 0) FROM fpv_arrays"
            "   WHERE reservoir_id = ? AND status != 'retired') AS footprint,"
            " (SELECT COALESCE(SUM(module_count * module_rated_w), 0)"
            "   FROM fpv_arrays WHERE reservoir_id = ?"
            "   AND status = 'active') AS rated_w,"
            " (SELECT COUNT(*) FROM fpv_boats WHERE reservoir_id = ?"
            "   AND status = 'active') AS active_boats,"
            " (SELECT COUNT(*) FROM fpv_biofouling JOIN fpv_arrays"
            "   ON fpv_arrays.id = fpv_biofouling.array_id"
            "   WHERE fpv_arrays.reservoir_id = ?"
            "   AND fpv_biofouling.status != 'closed') AS open_fouling,"
            " (SELECT COUNT(*) FROM fpv_biofouling JOIN fpv_arrays"
            "   ON fpv_arrays.id = fpv_biofouling.array_id"
            "   WHERE fpv_arrays.reservoir_id = ?"
            "   AND fpv_biofouling.status != 'closed'"
            "   AND fpv_biofouling.severity IN ('major','critical'))"
            "   AS serious_fouling",
            (row["id"],) * 7,
        )
    )
    presented.update(
        entity.int_totals(
            totals,
            "arrays",
            "active_arrays",
            "active_boats",
            "open_fouling",
            "serious_fouling",
        )
    )
    footprint = int(totals["footprint"])
    presented["footprint_m2"] = footprint
    presented["coverage_bp"] = ratio_bp(footprint, int(row["surface_area_m2"]))
    presented["coverage_limit_m2"] = coverage_limit_m2(row)
    presented["coverage_headroom_m2"] = coverage_limit_m2(row) - footprint
    presented["rated_power_w"] = int(totals["rated_w"])
    latest = store.fetch_one(
        "SELECT level_milli_m, recorded_on FROM fpv_water_levels"
        " WHERE reservoir_id = ? AND status = 'verified'"
        " ORDER BY recorded_on DESC, code DESC LIMIT 1",
        (row["id"],),
    )
    if latest is None:
        presented["latest_level_milli_m"] = None
        presented["latest_level_on"] = None
        presented["level_within_band"] = None
    else:
        level = int(latest["level_milli_m"])
        presented["latest_level_milli_m"] = level
        presented["latest_level_on"] = latest["recorded_on"]
        presented["level_within_band"] = (
            int(row["min_level_milli_m"]) <= level <= int(row["max_level_milli_m"])
        )
    return presented


get_reservoir = entity.derived_presenter(reservoir_row, present_reservoir)
list_reservoirs = entity.presenting_lister(
    "list_reservoirs",
    _RESERVOIR_SELECT,
    _RESERVOIR_SPEC,
    "fpv_reservoirs.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "fpv_reservoirs.status",
            validate.choice_filter(RESERVOIR_STATUSES, "status"),
        ),
        ("kind", "fpv_reservoirs.kind", validate.choice_filter(RESERVOIR_KINDS, "kind")),
    ),
    get_reservoir,
)
