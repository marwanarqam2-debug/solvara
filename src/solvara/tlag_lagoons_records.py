"""Tidal lagoons: the impoundment envelope itself.

Split from ``tlag_lagoons`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``tlag_lagoons``, which
import surface.
"""

from __future__ import annotations

from solvara import entity
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import half_up_div, ratio_bp

LAGOON_STATUSES = ("draft", "approved", "operating", "decommissioned", "cancelled")
LAGOON_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "cancelled"),
    "approved": ("operating", "cancelled"),
    "operating": ("decommissioned",),
    "decommissioned": (),
    "cancelled": (),
}
OPEN_STATUSES = ("draft", "approved", "operating")
HOURS_PER_YEAR = 8760
CYCLES_PER_YEAR = 705  # semidiurnal tides
MIN_RANGE_MILLI_M = 1000
MAX_RANGE_MILLI_M = 15_000
# Half a semidiurnal cycle: the prism must exchange inside it.
MAX_EXCHANGE_SECONDS = 22_500

_SELECT = (
    "SELECT tlag_lagoons.*, sites.code AS site_code,"
    " sites.status AS site_status FROM tlag_lagoons"
    " JOIN sites ON sites.id = tlag_lagoons.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "status",
    "basin_area_milli_km2",
    entity.milli_field("basin_area_km2", "basin_area_milli_km2"),
    "wall_length_milli_m",
    entity.milli_field("wall_length_m", "wall_length_milli_m"),
    "mean_range_milli_m",
    entity.milli_field("mean_range_m", "mean_range_milli_m"),
    "min_level_milli_m",
    entity.milli_field("min_level_m", "min_level_milli_m"),
    "max_level_milli_m",
    entity.milli_field("max_level_m", "max_level_milli_m"),
    "grid_export_cap_w",
    entity.kw_field("grid_export_cap_kw", "grid_export_cap_w"),
    "design_annual_wh",
    entity.kwh_field("design_annual_kwh", "design_annual_wh"),
    "consent_ref",
    "target_operating_on",
    "created_by",
    "approved_by",
    "approved_on",
    "operating_by",
    "operating_on",
    *entity.SPEC_TAIL,
)
lagoon_row = entity.row_lookup(_SELECT, "tlag_lagoons", "tidal lagoon", "tlag_lagoon_not_found")


def prism_volume_m3(basin_area_milli_km2: int, range_milli_m: int) -> int:
    """Water exchanged over one range: area (m2) times range (m)."""
    return basin_area_milli_km2 * range_milli_m


def theoretical_wh(basin_area_milli_km2: int, high_milli_m: int, low_milli_m: int) -> int:
    """Potential energy between two levels above the basin floor.

    E = 1/2 * rho * g * A * (high^2 - low^2) with seawater at
    1025 kg/m3; exact integer arithmetic, half-up to the Wh.
    """
    squares = high_milli_m**2 - low_milli_m**2
    if squares <= 0:
        return 0
    return half_up_div(5_027_625 * basin_area_milli_km2 * squares, 3_600_000_000)


def exchange_seconds(volume_m3: int, discharge_milli_m3s: int) -> int | None:
    """Seconds to exchange the prism at a discharge; None if none."""
    if discharge_milli_m3s <= 0:
        return None
    return half_up_div(volume_m3 * 1000, discharge_milli_m3s)


def fleet_totals(store: Store, lagoon_id: object) -> Row:
    """Turbine, sluice and cycle totals from the live child rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM tlag_turbines WHERE lagoon_id = ?"
            "   AND status <> 'void') AS turbines,"
            " (SELECT COALESCE(SUM(rated_w), 0) FROM tlag_turbines"
            "   WHERE lagoon_id = ? AND status <> 'void')"
            "   AS turbine_capacity_w,"
            " (SELECT COUNT(*) FROM tlag_turbines WHERE lagoon_id = ?"
            "   AND status = 'commissioned') AS commissioned_turbines,"
            " (SELECT COALESCE(SUM(rated_w), 0) FROM tlag_turbines"
            "   WHERE lagoon_id = ? AND status = 'commissioned')"
            "   AS commissioned_capacity_w,"
            " (SELECT COUNT(*) FROM tlag_sluices WHERE lagoon_id = ?"
            "   AND kind = 'sluice' AND status = 'active')"
            "   AS active_sluices,"
            " (SELECT COALESCE(SUM(discharge_milli_m3s), 0)"
            "   FROM tlag_sluices WHERE lagoon_id = ?"
            "   AND kind = 'sluice' AND status = 'active')"
            "   AS active_discharge_milli_m3s,"
            " (SELECT COUNT(*) FROM tlag_sluices WHERE lagoon_id = ?"
            "   AND status = 'maintenance') AS sluices_in_maintenance,"
            " (SELECT COUNT(*) FROM tlag_cycles WHERE lagoon_id = ?"
            "   AND status = 'open') AS open_cycles,"
            " (SELECT COUNT(*) FROM tlag_cycles WHERE lagoon_id = ?"
            "   AND status = 'closed') AS closed_cycles,"
            " (SELECT COALESCE(SUM(actual_wh), 0) FROM tlag_cycles"
            "   WHERE lagoon_id = ? AND status = 'closed')"
            "   AS actual_wh_total",
            (lagoon_id,) * 10,
        )
    )


def present_lagoon(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = fleet_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "turbines",
            "turbine_capacity_w",
            "commissioned_turbines",
            "commissioned_capacity_w",
            "active_sluices",
            "active_discharge_milli_m3s",
            "sluices_in_maintenance",
            "open_cycles",
            "closed_cycles",
            "actual_wh_total",
        )
    )
    area = int(row["basin_area_milli_km2"])
    span = int(row["max_level_milli_m"]) - int(row["min_level_milli_m"])
    prism = prism_volume_m3(area, int(row["mean_range_milli_m"]))
    cycle_wh = theoretical_wh(area, int(row["mean_range_milli_m"]), 0)
    presented["level_span_milli_m"] = span
    presented["prism_volume_m3"] = prism
    presented["theoretical_cycle_wh"] = cycle_wh
    presented["theoretical_annual_wh"] = cycle_wh * CYCLES_PER_YEAR
    presented["design_share_of_theoretical_bp"] = ratio_bp(
        int(row["design_annual_wh"]), cycle_wh * CYCLES_PER_YEAR
    )
    presented["grid_headroom_w"] = int(row["grid_export_cap_w"]) - int(totals["turbine_capacity_w"])
    presented["grid_claimed_bp"] = ratio_bp(
        int(totals["turbine_capacity_w"]), int(row["grid_export_cap_w"])
    )
    presented["exchange_seconds"] = exchange_seconds(
        prism, int(totals["active_discharge_milli_m3s"])
    )
    presented["design_cf_bp"] = ratio_bp(
        int(row["design_annual_wh"]),
        int(totals["turbine_capacity_w"]) * HOURS_PER_YEAR,
    )
    return presented
