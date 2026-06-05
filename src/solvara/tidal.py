"""Wave and tidal devices, subsea cables/moorings, generation windows.

A tidal device carries its operating envelope as a promise: the
resource (current speed for a tidal turbine, wave height for a wave
device, both exact milli-units) below which it cannot generate, at
which it reaches rated power, and above which it shuts down. Every
derived figure reads that promise back: a generation window whose
predicted or actual resource sits outside the envelope must record
zero energy, predicted and actual energy are capped by nameplate
over the window, and the resource band is derived, never stored.

Devices move planned -> active <-> maintenance -> retired; retiring
is refused while windows are open, inspections are scheduled or
cleanings are unfinished. Cables and mooring lines belong to one
device (mooring lines carry no voltage or burial; cables must carry
both a voltage and, when buried, a stated depth), fault and return
to service, and retire only with no scheduled inspection. Windows
are the tidal cycle made explicit: phase and spring/neap regime,
non-overlapping per device, closed second-person with the actual
resource and energy so forecast error always passes two hands.
"""

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.entity_lifecycle import PLANNED_ACTIVE_LIFECYCLE
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import (
    format_kwh,
    require_non_negative,
    require_positive,
    require_threshold_bp,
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

list_devices = entity.presenting_lister(
    "list_devices",
    _DEVICE_SELECT,
    _DEVICE_SPEC,
    "tidal_devices.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "tidal_devices.status", validate.choice_filter(DEVICE_STATUSES, "status")),
        ("kind", "tidal_devices.kind", validate.choice_filter(DEVICE_KINDS, "kind")),
    ),
    get_device,
)


def add_device(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    kind: str,
    rated_power_w: int,
    dimension_milli_m: int,
    depth_milli_m: int,
    min_resource_milli: int,
    rated_resource_milli: int,
    max_resource_milli: int,
    availability_target_bp: int,
    cleaning_trigger_bp: int,
    asset_code: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, DEVICE_KINDS, "kind")
    require_positive(rated_power_w, "rated_power")
    require_positive(dimension_milli_m, "dimension")
    require_positive(depth_milli_m, "depth")
    require_positive(min_resource_milli, "min_resource")
    if not min_resource_milli < rated_resource_milli <= max_resource_milli:
        raise errors.ValidationError(
            "resource envelope must satisfy min < rated <= max", code="bad_envelope"
        )
    require_threshold_bp(availability_target_bp, "availability_target")
    require_threshold_bp(cleaning_trigger_bp, "cleaning_trigger")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        asset_id = _resolve_asset(store, site, asset_code, rated_power_w)
        return entity.create_row(
            store,
            actor,
            table="tidal_devices",
            label="tidal device",
            values={
                "code": code,
                "site_id": site["id"],
                "asset_id": asset_id,
                "kind": kind,
                "rated_power_w": rated_power_w,
                "dimension_milli_m": dimension_milli_m,
                "depth_milli_m": depth_milli_m,
                "min_resource_milli": min_resource_milli,
                "rated_resource_milli": rated_resource_milli,
                "max_resource_milli": max_resource_milli,
                "availability_target_bp": availability_target_bp,
                "cleaning_trigger_bp": cleaning_trigger_bp,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="tidaldevice.add",
            entity="tidal_device",
            detail=f"{kind} at {site_code} envelope {min_resource_milli}/"
            f"{rated_resource_milli}/{max_resource_milli} milli",
            present_row=lambda s, c: get_device(s, c),
        )


def set_device_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, DEVICE_STATUSES, "status")

    def guard(row: Row) -> None:
        if target == "active":
            site = sites.get_site_row(store, str(row["site_code"]))
            if site["status"] == "decommissioned":
                raise errors.ConflictError(
                    f"site {row['site_code']} is decommissioned", code="site_closed"
                )
        if target == "retired":
            for sql, label, error in (
                (
                    "SELECT code FROM tidal_windows WHERE device_id = ?"
                    " AND status = 'open' ORDER BY code LIMIT 1",
                    "open generation window",
                    "device_windows_open",
                ),
                (
                    "SELECT code FROM subsea_inspections WHERE device_id = ?"
                    " AND status = 'scheduled' ORDER BY code LIMIT 1",
                    "scheduled inspection",
                    "device_inspections_open",
                ),
                (
                    "SELECT code FROM marine_cleanings WHERE device_id = ?"
                    " AND status IN ('planned','approved') ORDER BY code LIMIT 1",
                    "unfinished cleaning",
                    "device_cleanings_open",
                ),
                (
                    "SELECT code FROM tidal_cables WHERE device_id = ?"
                    " AND status = 'faulted' ORDER BY code LIMIT 1",
                    "faulted cable",
                    "device_cables_faulted",
                ),
            ):
                found = store.fetch_one(sql, (row["id"],))
                if found is not None:
                    raise errors.ConflictError(
                        f"tidal device {code} still has {label} {found['code']}", code=error
                    )

    return entity.lifecycle_status(
        store,
        actor,
        table="tidal_devices",
        label="tidal device",
        lookup=device_row,
        code=code,
        target=target,
        transitions=DEVICE_TRANSITIONS,
        audit_action="tidaldevice.status",
        entity="tidal_device",
        present_row=lambda s, c, _row: get_device(s, c),
        guard=guard,
    )


def present_cable(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _CABLE_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM subsea_inspections WHERE cable_id = ?"
            "   AND status = 'scheduled') AS scheduled_inspections,"
            " (SELECT COUNT(*) FROM subsea_inspections WHERE cable_id = ?"
            "   AND status = 'completed' AND result = 'fail') AS failed_inspections",
            (row["id"],) * 2,
        )
    )
    presented["scheduled_inspections"] = int(totals["scheduled_inspections"])
    presented["failed_inspections"] = int(totals["failed_inspections"])
    return presented


get_cable = entity.derived_presenter(cable_row, present_cable)

list_cables = entity.presenting_lister(
    "list_cables",
    _CABLE_SELECT,
    _CABLE_SPEC,
    "tidal_cables.code",
    (
        ("device_code", "tidal_devices.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "tidal_cables.status", validate.choice_filter(CABLE_STATUSES, "status")),
        ("kind", "tidal_cables.kind", validate.choice_filter(CABLE_KINDS, "kind")),
    ),
    get_cable,
)


def add_cable(
    store: Store,
    actor: str,
    *,
    code: str,
    device_code: str,
    kind: str,
    length_milli_m: int,
    voltage_milli_kv: int,
    burial_milli_m: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, CABLE_KINDS, "kind")
    require_positive(length_milli_m, "length")
    require_non_negative(voltage_milli_kv, "voltage")
    require_non_negative(burial_milli_m, "burial")
    if kind == "mooring_line" and (voltage_milli_kv or burial_milli_m):
        raise errors.ValidationError(
            "a mooring line carries no voltage and is not buried", code="mooring_electrical"
        )
    if kind != "mooring_line" and not voltage_milli_kv:
        raise errors.ValidationError(f"a {kind} must state its voltage", code="cable_no_voltage")
    note = validate.optional_text(note, "note")
    with store.transaction():
        device = require_live_device(store, device_code)
        return entity.create_row(
            store,
            actor,
            table="tidal_cables",
            label="tidal cable",
            values={
                "code": code,
                "device_id": device["id"],
                "kind": kind,
                "length_milli_m": length_milli_m,
                "voltage_milli_kv": voltage_milli_kv,
                "burial_milli_m": burial_milli_m,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="tidalcable.add",
            entity="tidal_cable",
            detail=f"{kind} for {device_code} length {length_milli_m} milli-m",
            present_row=lambda s, c: get_cable(s, c),
        )


def set_cable_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, CABLE_STATUSES, "status")

    def guard(row: Row) -> None:
        if target in ("active", "faulted"):
            require_live_device(store, str(row["device_code"]))
        if target == "retired":
            found = store.fetch_one(
                "SELECT code FROM subsea_inspections WHERE cable_id = ?"
                " AND status = 'scheduled' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if found is not None:
                raise errors.ConflictError(
                    f"tidal cable {code} still has scheduled inspection {found['code']}",
                    code="cable_inspections_open",
                )

    return entity.lifecycle_status(
        store,
        actor,
        table="tidal_cables",
        label="tidal cable",
        lookup=cable_row,
        code=code,
        target=target,
        transitions=CABLE_TRANSITIONS,
        audit_action="tidalcable.status",
        entity="tidal_cable",
        present_row=lambda s, c, _row: get_cable(s, c),
        guard=guard,
    )
