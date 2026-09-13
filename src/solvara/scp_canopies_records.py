"""Solar canopies: the generating roof over a car park.

Split from ``scp_canopies`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``scp_canopies``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import half_up_div, ratio_bp

STRUCTURES = ("single_post", "double_post", "long_span", "pergola")
DRAINAGES = ("gutter", "soakaway", "rain_garden", "direct")
CANOPY_STATUSES = ("draft", "active", "suspended", "retired")
CANOPY_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "suspended", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
# Module density over covered area, W/m2: below the floor the
# capacity is mistyped, above the ceiling it is not modules.
MIN_DENSITY_W_M2 = 60
MAX_DENSITY_W_M2 = 260
# Covered area per bay, m2, aisle share included.
MIN_AREA_PER_BAY_M2 = 12
MAX_AREA_PER_BAY_M2 = 45
MIN_CLEARANCE_MILLI_M = 2_200
MAX_CLEARANCE_MILLI_M = 6_000
MAX_TILT_MILLI_DEG = 35_000
# Design loads a parking canopy is built to, Pa.
MIN_SNOW_LOAD_PA = 300
MAX_SNOW_LOAD_PA = 5_000
MIN_WIND_LOAD_PA = 300
MAX_WIND_LOAD_PA = 3_000

_SELECT = (
    "SELECT scp_canopies.*, sites.code AS site_code FROM scp_canopies"
    " JOIN sites ON sites.id = scp_canopies.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "structure",
    "bay_capacity",
    "canopy_area_m2",
    "capacity_w",
    entity.kw_field("capacity_kw", "capacity_w"),
    "clearance_milli_m",
    entity.milli_field("clearance_m", "clearance_milli_m"),
    "tilt_milli_deg",
    entity.milli_field("tilt_deg", "tilt_milli_deg"),
    "azimuth_milli_deg",
    entity.milli_field("azimuth_deg", "azimuth_milli_deg"),
    "snow_load_pa",
    "wind_load_pa",
    "drainage",
    "status",
    "commissioned_on",
    "created_by",
    *entity.SPEC_TAIL,
)
canopy_row = entity.row_lookup(_SELECT, "scp_canopies", "solar canopy", "scp_canopy_not_found")


def present_canopy(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    counts = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM scp_bays WHERE canopy_id = ?"
            "   AND status <> 'retired') AS bays,"
            " (SELECT COUNT(*) FROM scp_bays WHERE canopy_id = ?"
            "   AND status = 'available') AS available_bays,"
            " (SELECT COUNT(*) FROM scp_bays WHERE canopy_id = ?"
            "   AND kind = 'ev' AND status <> 'retired') AS ev_bays,"
            " (SELECT COALESCE(SUM(charger_power_w), 0) FROM scp_bays"
            "   WHERE canopy_id = ? AND status = 'available')"
            "   AS charger_power_w,"
            " (SELECT COUNT(*) FROM scp_sessions"
            "   JOIN scp_bays ON scp_bays.id = scp_sessions.bay_id"
            "   WHERE scp_bays.canopy_id = ?"
            "   AND scp_sessions.status = 'confirmed') AS sessions,"
            " (SELECT COALESCE(SUM(scp_sessions.energy_wh), 0)"
            "   FROM scp_sessions"
            "   JOIN scp_bays ON scp_bays.id = scp_sessions.bay_id"
            "   WHERE scp_bays.canopy_id = ?"
            "   AND scp_sessions.status = 'confirmed') AS energy_wh,"
            " (SELECT COALESCE(SUM(scp_sessions.solar_wh), 0)"
            "   FROM scp_sessions"
            "   JOIN scp_bays ON scp_bays.id = scp_sessions.bay_id"
            "   WHERE scp_bays.canopy_id = ?"
            "   AND scp_sessions.status = 'confirmed') AS solar_wh,"
            " (SELECT COUNT(*) FROM scp_inspections"
            "   WHERE canopy_id = ? AND status = 'recorded')"
            "   AS unverified_inspections",
            (row["id"],) * 8,
        )
    )
    presented.update(
        entity.int_totals(
            counts,
            "bays",
            "available_bays",
            "ev_bays",
            "charger_power_w",
            "sessions",
            "energy_wh",
            "solar_wh",
            "unverified_inspections",
        )
    )
    area = int(row["canopy_area_m2"])
    capacity = int(row["capacity_w"])
    presented["density_w_m2"] = half_up_div(capacity, area)
    presented["area_per_bay_m2"] = half_up_div(area, int(row["bay_capacity"]))
    presented["capacity_per_bay_w"] = half_up_div(capacity, int(row["bay_capacity"]))
    presented["bay_fill_bp"] = ratio_bp(int(counts["bays"]), int(row["bay_capacity"]))
    presented["solar_share_bp"] = ratio_bp(int(counts["solar_wh"]), int(counts["energy_wh"]))
    # Snow load over the whole roof, as a mass equivalent.
    presented["snow_load_kg"] = half_up_div(int(row["snow_load_pa"]) * area, 10)
    return presented


get_canopy = entity.derived_presenter(canopy_row, present_canopy)
list_canopies = entity.presenting_lister(
    "list_canopies",
    _SELECT,
    _SPEC,
    "scp_canopies.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "scp_canopies.status", validate.choice_filter(CANOPY_STATUSES, "status")),
        ("structure", "scp_canopies.structure", validate.choice_filter(STRUCTURES, "structure")),
        ("drainage", "scp_canopies.drainage", validate.choice_filter(DRAINAGES, "drainage")),
    ),
    get_canopy,
)
