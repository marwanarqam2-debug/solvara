"""Wave and tidal devices, subsea cables/moorings, generation windows.

Split from ``tidal`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``tidal``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.entity_lifecycle import PLANNED_ACTIVE_LIFECYCLE
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import (
    format_kwh,
)

DEVICE_KINDS = (
    "tidal_turbine",
    "wave_point_absorber",
    "wave_oscillating_column",
    "wave_attenuator",
)
DEVICE_STATUSES = entity.PLANNED_STATUSES
DEVICE_TRANSITIONS = PLANNED_ACTIVE_LIFECYCLE
CABLE_KINDS = ("export_cable", "array_cable", "mooring_line", "umbilical")
CABLE_STATUSES = ("planned", "active", "faulted", "retired")
CABLE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("active", "retired"),
    "active": ("faulted", "retired"),
    "faulted": ("active", "retired"),
    "retired": (),
}

_DEVICE_SELECT = (
    "SELECT tidal_devices.*, sites.code AS site_code,"
    " assets.code AS asset_code FROM tidal_devices"
    " JOIN sites ON sites.id = tidal_devices.site_id"
    " LEFT JOIN assets ON assets.id = tidal_devices.asset_id"
)
_DEVICE_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    ("asset", "asset_code"),
    "kind",
    "rated_power_w",
    entity.kw_field("rated_kw", "rated_power_w"),
    "dimension_milli_m",
    entity.milli_field("dimension_m", "dimension_milli_m"),
    "depth_milli_m",
    entity.milli_field("depth_m", "depth_milli_m"),
    "min_resource_milli",
    entity.milli_field("min_resource", "min_resource_milli"),
    "rated_resource_milli",
    entity.milli_field("rated_resource", "rated_resource_milli"),
    "max_resource_milli",
    entity.milli_field("max_resource", "max_resource_milli"),
    "availability_target_bp",
    entity.bp_field("availability_target_percent", "availability_target_bp"),
    "cleaning_trigger_bp",
    entity.bp_field("cleaning_trigger_percent", "cleaning_trigger_bp"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
device_row = entity.row_lookup(_DEVICE_SELECT, "tidal_devices", "tidal device")

_CABLE_SELECT = (
    "SELECT tidal_cables.*, tidal_devices.code AS device_code,"
    " sites.code AS site_code FROM tidal_cables"
    " JOIN tidal_devices ON tidal_devices.id = tidal_cables.device_id"
    " JOIN sites ON sites.id = tidal_devices.site_id"
)
_CABLE_SPEC: entity.Spec = (
    "code",
    ("device", "device_code"),
    ("site", "site_code"),
    "kind",
    "length_milli_m",
    entity.milli_field("length_m", "length_milli_m"),
    "voltage_milli_kv",
    entity.milli_field("voltage_kv", "voltage_milli_kv"),
    "burial_milli_m",
    entity.milli_field("burial_m", "burial_milli_m"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
cable_row = entity.row_lookup(_CABLE_SELECT, "tidal_cables", "tidal cable")


def resource_unit(kind: str) -> str:
    """Current speed drives a turbine; wave height drives the rest."""
    return "m_per_s" if kind == "tidal_turbine" else "m_wave_height"


def resource_band(device: Row, resource_milli: int) -> str:
    """Where a resource figure sits against the device envelope."""
    if resource_milli < int(device["min_resource_milli"]):
        return "below_cut_in"
    if resource_milli < int(device["rated_resource_milli"]):
        return "below_rated"
    if resource_milli <= int(device["max_resource_milli"]):
        return "at_or_above_rated"
    return "above_cut_out"


def require_live_device(store: Store, code: str) -> Row:
    """Device row for new obligations; retired devices take none."""
    device = device_row(store, code)
    if device["status"] == "retired":
        raise errors.ConflictError(f"tidal device {code} is retired", code="device_retired")
    return device


def require_active_device(store: Store, code: str) -> Row:
    """Device row for generation; only active devices generate."""
    device = require_live_device(store, code)
    if device["status"] != "active":
        raise errors.ConflictError(
            f"tidal device {code} is {device['status']}; generation needs an active device",
            code="device_not_active",
        )
    return device


def _resolve_asset(
    store: Store, site: Row, asset_code: str | None, rated_power_w: int
) -> int | None:
    if asset_code is None:
        return None
    asset = store.fetch_one(
        "SELECT id, site_id, status, rated_power_w FROM assets WHERE code = ?",
        (validate.require_code(asset_code, "asset"),),
    )
    if asset is None:
        raise errors.NotFoundError(f"asset not found: {asset_code}", code="asset_not_found")
    if int(asset["site_id"]) != int(site["id"]):
        raise errors.ConflictError(
            f"asset {asset_code} is not at site {site['code']}", code="asset_site_mismatch"
        )
    if asset["status"] == "decommissioned":
        raise errors.ConflictError(
            f"asset {asset_code} is decommissioned", code="asset_decommissioned"
        )
    if int(asset["rated_power_w"]) < rated_power_w:
        raise errors.ConflictError(
            f"device rating exceeds asset {asset_code} rating", code="device_above_asset_rating"
        )
    return int(asset["id"])


def present_device(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _DEVICE_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM tidal_cables WHERE device_id = ?"
            "   AND status = 'faulted') AS faulted_cables,"
            " (SELECT COUNT(*) FROM tidal_windows WHERE device_id = ?"
            "   AND status = 'open') AS open_windows,"
            " (SELECT COUNT(*) FROM subsea_inspections WHERE device_id = ?"
            "   AND status = 'scheduled') AS scheduled_inspections,"
            " (SELECT COUNT(*) FROM marine_cleanings WHERE device_id = ?"
            "   AND status IN ('planned','approved')) AS open_cleanings,"
            " (SELECT COALESCE(SUM(gross_energy_wh - parasitic_energy_wh), 0)"
            "   FROM tidal_output WHERE device_id = ?"
            "   AND status = 'verified') AS verified_net_wh",
            (row["id"],) * 5,
        )
    )
    presented["resource_unit"] = resource_unit(str(row["kind"]))
    presented["faulted_cables"] = int(totals["faulted_cables"])
    presented["open_windows"] = int(totals["open_windows"])
    presented["scheduled_inspections"] = int(totals["scheduled_inspections"])
    presented["open_cleanings"] = int(totals["open_cleanings"])
    presented["verified_net_wh"] = int(totals["verified_net_wh"])
    presented["verified_net_kwh"] = format_kwh(int(totals["verified_net_wh"]))
    return presented


get_device = entity.derived_presenter(device_row, present_device)
