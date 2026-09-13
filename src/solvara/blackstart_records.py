"""Black-start units and their cranking paths.

Split from ``blackstart`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``blackstart``, which
import surface.
"""

from __future__ import annotations

from solvara import assets, entity
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import (
    half_up_div,
    ratio_bp,
)

SOURCE_KINDS = (
    "battery",
    "grid_forming_inverter",
    "diesel_genset",
    "gas_turbine",
    "hydro_turbine",
    "other",
)
FUEL_KINDS = ("none", "diesel", "gas", "hydrogen", "battery_charge")
UNIT_STATUSES = ("registered", "available", "unavailable", "maintenance", "retired")

# Which asset kinds can host each source kind. A battery unit sits on
# a battery, a grid-forming unit on an inverter or battery; rotating
# plant is registered against the inverter that synchronises it.
SOURCE_ASSET_KINDS: dict[str, tuple[str, ...]] = {
    "battery": ("battery",),
    "grid_forming_inverter": ("inverter", "battery"),
    "diesel_genset": ("inverter",),
    "gas_turbine": ("inverter",),
    "hydro_turbine": ("inverter",),
    "other": assets.ASSET_KINDS,
}
SOURCE_FUEL_KINDS: dict[str, tuple[str, ...]] = {
    "battery": ("battery_charge",),
    "grid_forming_inverter": ("battery_charge", "none"),
    "diesel_genset": ("diesel",),
    "gas_turbine": ("gas", "hydrogen"),
    "hydro_turbine": ("none",),
    "other": FUEL_KINDS,
}

UNIT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "registered": ("available", "unavailable", "maintenance", "retired"),
    "available": ("unavailable", "maintenance", "retired"),
    "unavailable": ("available", "maintenance", "retired"),
    "maintenance": ("available", "unavailable", "retired"),
    "retired": (),
}

_UNIT_SELECT = (
    "SELECT blackstart_units.*, sites.code AS site_code,"
    " assets.code AS asset_code, assets.kind AS asset_kind,"
    " assets.rated_power_w AS asset_rated_power_w,"
    " assets.capacity_wh AS asset_capacity_wh,"
    " assets.status AS asset_status FROM blackstart_units"
    " JOIN sites ON sites.id = blackstart_units.site_id"
    " JOIN assets ON assets.id = blackstart_units.asset_id"
)
_UNIT_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    ("asset", "asset_code"),
    "asset_kind",
    "source_kind",
    "cranking_power_w",
    entity.kw_field("cranking_kw", "cranking_power_w"),
    "cranking_energy_wh",
    entity.kwh_field("cranking_kwh", "cranking_energy_wh"),
    "start_time_seconds",
    "fuel_kind",
    "min_reserve_bp",
    entity.bp_field("min_reserve_percent", "min_reserve_bp"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
unit_row = entity.row_lookup(_UNIT_SELECT, "blackstart_units", "black-start unit")


def cranking_minutes(energy_wh: int, power_w: int) -> int:
    """Whole minutes the cranking energy sustains full power."""
    return half_up_div(energy_wh * 60, power_w)


def present_unit(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _UNIT_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM cranking_paths WHERE unit_id = ?)"
            "   AS path_count,"
            " (SELECT COUNT(*) FROM cranking_paths WHERE unit_id = ?"
            "   AND status = 'approved') AS approved_path_count,"
            " (SELECT COUNT(*) FROM readiness_checks WHERE unit_id = ?"
            "   AND status = 'verified') AS verified_check_count,"
            " (SELECT MAX(checked_on) FROM readiness_checks"
            "   WHERE unit_id = ? AND status = 'verified')"
            "   AS latest_verified_check_on,"
            " (SELECT COUNT(*) FROM restoration_steps WHERE unit_id = ?"
            "   AND status IN ('pending','in_progress')) AS open_steps",
            (row["id"],) * 5,
        )
    )
    presented["asset_rated_power_w"] = int(row["asset_rated_power_w"])
    presented["asset_capacity_wh"] = int(row["asset_capacity_wh"])
    presented["asset_status"] = row["asset_status"]
    presented["cranking_share_of_rating_bp"] = ratio_bp(
        int(row["cranking_power_w"]), int(row["asset_rated_power_w"])
    )
    presented["sustained_cranking_minutes"] = cranking_minutes(
        int(row["cranking_energy_wh"]), int(row["cranking_power_w"])
    )
    presented["path_count"] = int(totals["path_count"])
    presented["approved_path_count"] = int(totals["approved_path_count"])
    presented["verified_check_count"] = int(totals["verified_check_count"])
    presented["latest_verified_check_on"] = totals["latest_verified_check_on"]
    presented["open_step_count"] = int(totals["open_steps"])
    presented["has_approved_path"] = int(totals["approved_path_count"]) > 0
    return presented


get_unit = entity.derived_presenter(unit_row, present_unit)
