"""EV fleet registers: depot chargers and vehicles.

A charger sits at one site with a connector standard, a power rating
and an optional bidirectional (vehicle-to-grid) capability; it is
commissioned, then available for sessions, and may be faulted, taken
into maintenance, or decommissioned for good. A vehicle belongs to a
named fleet/depot, carries a battery capacity with charge and
discharge power limits, and moves active <-> maintenance -> retired.
Discharge power exists exactly when the vehicle is V2G-capable, so a
dispatch can never be promised against a one-way vehicle.

Session, dispatch and fault totals are derived at presentation time
from the child registers, never stored redundantly on the parent.
"""

from __future__ import annotations

from solvara import entity
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import require_open_site
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import format_kwh, format_milliunits, require_non_negative, require_positive
from solvara.validate import (
    choice_filter,
    name_filter,
    optional_code,
    optional_text,
    require_choice,
    require_code,
    require_name,
)

CONNECTOR_TYPES = ("ccs", "chademo", "type2")
CHARGER_STATUSES = ("commissioning", "available", "faulted", "maintenance", "decommissioned")
VEHICLE_STATUSES = ("active", "maintenance", "retired")

CHARGER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "commissioning": ("available", "maintenance", "decommissioned"),
    "available": ("faulted", "maintenance", "decommissioned"),
    "faulted": ("available", "maintenance", "decommissioned"),
    "maintenance": ("available", "faulted", "decommissioned"),
    "decommissioned": (),
}
VEHICLE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("maintenance", "retired"),
    "maintenance": ("active", "retired"),
    "retired": (),
}

_CHARGER_SELECT = (
    "SELECT ev_chargers.*, sites.code AS site_code FROM ev_chargers"
    " JOIN sites ON sites.id = ev_chargers.site_id"
)
_CHARGER_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "connector_type",
    "max_power_w",
    entity.kw_field("max_power_kw", "max_power_w"),
    entity.bool_field("bidirectional"),
    "status",
    "installed_on",
    "created_by",
    *entity.SPEC_TAIL,
)
charger_row = entity.row_lookup(_CHARGER_SELECT, "ev_chargers", "ev charger")


def live_blocker(store: Store, column: str, row_id: object) -> str | None:
    """Code of a live session/dispatch pinning one charger or vehicle.

    ``column`` is a call-site literal naming the foreign key shared by
    both child tables; anything else is refused before it reaches SQL.
    """
    if column not in ("charger_id", "vehicle_id"):
        raise ValidationError(f"unknown commitment column: {column}", code="unknown_column")
    found = store.fetch_one(
        f"SELECT code FROM charging_sessions WHERE {column} = ?"  # noqa: S608
        " AND status = 'active'"
        f" UNION ALL SELECT code FROM v2g_dispatches WHERE {column} = ?"
        " AND status IN ('scheduled','dispatched') ORDER BY code LIMIT 1",
        (row_id, row_id),
    )
    return str(found["code"]) if found is not None else None


def _session_aggregates(store: Store, column: str, row_id: object) -> Row:
    """Counted-session aggregates for one charger or vehicle."""
    if column not in ("charger_id", "vehicle_id"):
        raise ValidationError(f"unknown totals column: {column}", code="unknown_column")
    return entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS sessions,"  # noqa: S608
            " COALESCE(SUM(CASE WHEN status IN ('completed','interrupted')"
            "   THEN energy_delivered_wh ELSE 0 END), 0) AS delivered_wh,"
            " COALESCE(SUM(CASE WHEN status IN ('completed','interrupted')"
            "   THEN energy_exported_wh ELSE 0 END), 0) AS exported_wh,"
            " COALESCE(SUM(CASE WHEN status IN ('completed','interrupted')"
            "   THEN cost_milli_cents ELSE 0 END), 0) AS cost_milli_cents,"
            " COALESCE(SUM(CASE WHEN status = 'active' THEN 1 ELSE 0 END), 0)"
            "   AS active_sessions"
            f" FROM charging_sessions WHERE {column} = ?",
            (row_id,),
        )
    )


def _charger_totals(store: Store, charger_id: object) -> Payload:
    totals = _session_aggregates(store, "charger_id", charger_id)
    faults = entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS faults,"
            " COALESCE(SUM(CASE WHEN status != 'resolved' THEN 1 ELSE 0 END), 0)"
            "   AS open_faults"
            " FROM charger_faults WHERE charger_id = ?",
            (charger_id,),
        )
    )
    delivered = int(totals["delivered_wh"])
    exported = int(totals["exported_wh"])
    return {
        "session_count": int(totals["sessions"]),
        "active_sessions": int(totals["active_sessions"]),
        "energy_delivered_wh": delivered,
        "energy_delivered_kwh": format_kwh(delivered),
        "energy_exported_wh": exported,
        "energy_exported_kwh": format_kwh(exported),
        "net_energy_wh": delivered - exported,
        "fault_count": int(faults["faults"]),
        "open_faults": int(faults["open_faults"]),
    }


def get_charger(store: Store, code: str) -> Payload:
    row = charger_row(store, code)
    return {**entity.present(row, _CHARGER_SPEC), **_charger_totals(store, row["id"])}


list_chargers = entity.presenting_lister(
    "list_chargers",
    _CHARGER_SELECT,
    _CHARGER_SPEC,
    "ev_chargers.code",
    (
        ("site_code", "sites.code", optional_code),
        ("status", "ev_chargers.status", choice_filter(CHARGER_STATUSES, "status")),
        (
            "connector_type",
            "ev_chargers.connector_type",
            choice_filter(CONNECTOR_TYPES, "connector_type"),
        ),
    ),
    get_charger,
)


def add_charger(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    connector_type: str,
    max_power_w: int,
    bidirectional: bool = False,
    installed_on: str | None = None,
    note: str = "",
) -> Payload:
    code = require_code(code)
    connector = require_choice(connector_type, CONNECTOR_TYPES, "connector_type")
    require_positive(max_power_w, "max_power")
    installed = parse_day(installed_on, "installed_on").isoformat() if installed_on else None
    with store.transaction():
        site = require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="ev_chargers",
            label="ev charger",
            values={
                "code": code,
                "site_id": site["id"],
                "connector_type": connector,
                "max_power_w": max_power_w,
                "bidirectional": 1 if bidirectional else 0,
                "status": "commissioning",
                "installed_on": installed,
                "created_by": actor,
                "note": optional_text(note, "note"),
            },
            audit_action="evcharger.add",
            entity="ev_charger",
            detail=(
                f"{connector} {max_power_w} W"
                f"{' bidirectional' if bidirectional else ''} at {site_code}"
            ),
            present_row=lambda s, c: get_charger(s, c),
        )


def set_charger_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = require_choice(status, CHARGER_STATUSES, "status")

    def guard(row: Row) -> None:
        if target == "available" and not row["installed_on"]:
            raise ConflictError(
                f"ev charger {code} has no installation date; it cannot serve sessions",
                code="installed_date_required",
            )
        if target == "available":
            open_fault = store.fetch_one(
                "SELECT code FROM charger_faults WHERE charger_id = ?"
                " AND status != 'resolved' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if open_fault is not None:
                raise ConflictError(
                    f"ev charger {code} still has open fault {open_fault['code']};"
                    " resolve it before returning to service",
                    code="open_fault_blocks",
                )
        if target in ("maintenance", "decommissioned"):
            blocker = live_blocker(store, "charger_id", row["id"])
            if blocker is not None:
                raise ConflictError(
                    f"ev charger {code} is pinned by live commitment {blocker}",
                    code="charger_busy",
                )

    return entity.lifecycle_status(
        store,
        actor,
        table="ev_chargers",
        label="ev charger",
        lookup=charger_row,
        code=code,
        target=target,
        transitions=CHARGER_TRANSITIONS,
        audit_action="evcharger.status",
        entity="ev_charger",
        present_row=lambda s, c, _row: get_charger(s, c),
        guard=guard,
    )


_VEHICLE_SPEC: entity.Spec = (
    "code",
    "fleet_name",
    "battery_capacity_wh",
    entity.kwh_field("battery_capacity_kwh", "battery_capacity_wh"),
    "max_charge_w",
    entity.kw_field("max_charge_kw", "max_charge_w"),
    "max_discharge_w",
    entity.kw_field("max_discharge_kw", "max_discharge_w"),
    entity.bool_field("v2g_capable"),
    "status",
    "odometer_milli_km",
    entity.milli_field("odometer_km", "odometer_milli_km"),
    "created_by",
    *entity.SPEC_TAIL,
)
vehicle_row = entity.row_lookup("SELECT * FROM ev_vehicles", "ev_vehicles", "ev vehicle")


def _vehicle_totals(store: Store, vehicle_id: object) -> Payload:
    sessions = _session_aggregates(store, "vehicle_id", vehicle_id)
    dispatches = entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS dispatches,"
            " COALESCE(SUM(CASE WHEN status = 'completed'"
            "   THEN delivered_wh ELSE 0 END), 0) AS v2g_wh,"
            " COALESCE(SUM(CASE WHEN status = 'completed'"
            "   THEN revenue_milli_cents ELSE 0 END), 0) AS revenue_milli_cents"
            " FROM v2g_dispatches WHERE vehicle_id = ?",
            (vehicle_id,),
        )
    )
    delivered = int(sessions["delivered_wh"])
    return {
        "session_count": int(sessions["sessions"]),
        "energy_delivered_wh": delivered,
        "energy_delivered_kwh": format_kwh(delivered),
        "energy_exported_wh": int(sessions["exported_wh"]),
        "charging_cost_milli_cents": int(sessions["cost_milli_cents"]),
        "dispatch_count": int(dispatches["dispatches"]),
        "v2g_delivered_wh": int(dispatches["v2g_wh"]),
        "v2g_revenue_milli_cents": int(dispatches["revenue_milli_cents"]),
    }


def get_vehicle(store: Store, code: str) -> Payload:
    row = vehicle_row(store, code)
    presented = entity.present(row, _VEHICLE_SPEC)
    presented["usable_soc_window_wh"] = int(row["battery_capacity_wh"])
    presented["charge_hours_milli_full"] = (
        int(row["battery_capacity_wh"]) * 1000 // int(row["max_charge_w"])
    )
    return {**presented, **_vehicle_totals(store, row["id"])}


list_vehicles = entity.presenting_lister(
    "list_vehicles",
    "SELECT * FROM ev_vehicles",
    _VEHICLE_SPEC,
    "ev_vehicles.code",
    (
        ("fleet_name", "ev_vehicles.fleet_name", name_filter("fleet_name")),
        ("status", "ev_vehicles.status", choice_filter(VEHICLE_STATUSES, "status")),
    ),
    get_vehicle,
)


def add_vehicle(
    store: Store,
    actor: str,
    *,
    code: str,
    fleet_name: str,
    battery_capacity_wh: int,
    max_charge_w: int,
    max_discharge_w: int = 0,
    v2g_capable: bool = False,
    odometer_milli_km: int = 0,
    note: str = "",
) -> Payload:
    code = require_code(code)
    fleet = require_name(fleet_name, "fleet_name")
    require_positive(battery_capacity_wh, "battery_capacity")
    require_positive(max_charge_w, "max_charge")
    require_non_negative(max_discharge_w, "max_discharge")
    require_non_negative(odometer_milli_km, "odometer")
    if v2g_capable and max_discharge_w == 0:
        raise ValidationError(
            "a v2g-capable vehicle needs a positive max discharge power",
            code="discharge_power_required",
        )
    if max_discharge_w > 0 and not v2g_capable:
        raise ValidationError(
            "max discharge power is only meaningful for a v2g-capable vehicle",
            code="discharge_without_v2g",
        )
    with store.transaction():
        return entity.create_row(
            store,
            actor,
            table="ev_vehicles",
            label="ev vehicle",
            values={
                "code": code,
                "fleet_name": fleet,
                "battery_capacity_wh": battery_capacity_wh,
                "max_charge_w": max_charge_w,
                "max_discharge_w": max_discharge_w,
                "v2g_capable": 1 if v2g_capable else 0,
                "status": "active",
                "odometer_milli_km": odometer_milli_km,
                "created_by": actor,
                "note": optional_text(note, "note"),
            },
            audit_action="evvehicle.add",
            entity="ev_vehicle",
            detail=f"{fleet} {format_kwh(battery_capacity_wh)} kWh",
            present_row=lambda s, c: get_vehicle(s, c),
        )


def set_vehicle_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = require_choice(status, VEHICLE_STATUSES, "status")

    def guard(row: Row) -> None:
        if target in ("maintenance", "retired"):
            blocker = live_blocker(store, "vehicle_id", row["id"])
            if blocker is not None:
                raise ConflictError(
                    f"ev vehicle {code} is pinned by live commitment {blocker}",
                    code="vehicle_busy",
                )

    return entity.lifecycle_status(
        store,
        actor,
        table="ev_vehicles",
        label="ev vehicle",
        lookup=vehicle_row,
        code=code,
        target=target,
        transitions=VEHICLE_TRANSITIONS,
        audit_action="evvehicle.status",
        entity="ev_vehicle",
        present_row=lambda s, c, _row: get_vehicle(s, c),
        guard=guard,
    )


def record_odometer(store: Store, actor: str, code: str, *, odometer_milli_km: int) -> Payload:
    """Advance the odometer; readings never run backwards."""
    require_non_negative(odometer_milli_km, "odometer")
    with store.transaction():
        row = vehicle_row(store, code)
        if row["status"] == "retired":
            raise ConflictError(
                f"ev vehicle {code} is retired; its odometer is final",
                code="vehicle_retired",
            )
        if odometer_milli_km < int(row["odometer_milli_km"]):
            raise ValidationError(
                f"odometer {format_milliunits(odometer_milli_km)} km is below the"
                f" recorded {format_milliunits(int(row['odometer_milli_km']))} km",
                code="odometer_backwards",
            )
        entity.update_row(store, "ev_vehicles", row["id"], {"odometer_milli_km": odometer_milli_km})
        store.audit(
            actor,
            "evvehicle.odometer",
            "ev_vehicle",
            code,
            f"{format_milliunits(int(row['odometer_milli_km']))}"
            f"->{format_milliunits(odometer_milli_km)} km",
        )
        return get_vehicle(store, code)


# Charger faults, split into ev_faults.py; re-exported so callers
# keep the single ``ev_fleet`` import surface they already use.
from solvara.ev_faults import (  # noqa: E402
    FAULT_SEVERITIES,
    FAULT_STATUSES,
    FAULT_TRANSITIONS,
    fault_row,
    get_fault,
    list_faults,
    report_fault,
    set_fault_status,
)

__all__ = [
    "FAULT_SEVERITIES",
    "FAULT_STATUSES",
    "FAULT_TRANSITIONS",
    "fault_row",
    "get_fault",
    "list_faults",
    "report_fault",
    "set_fault_status",
]
