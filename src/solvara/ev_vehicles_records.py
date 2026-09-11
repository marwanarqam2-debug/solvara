"""EV fleet vehicles.

Split from ``ev_vehicles`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``ev_vehicles``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, ev_fleet
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.store import Store
from solvara.units import (
    format_kwh,
    require_non_negative,
    require_positive,
)
from solvara.validate import (
    choice_filter,
    name_filter,
    optional_text,
    require_choice,
    require_code,
    require_name,
)

VEHICLE_STATUSES = ("active", "maintenance", "retired")
VEHICLE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("maintenance", "retired"),
    "maintenance": ("active", "retired"),
    "retired": (),
}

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
    "connector_type",
    "status",
    "odometer_milli_km",
    entity.milli_field("odometer_km", "odometer_milli_km"),
    "created_by",
    *entity.SPEC_TAIL,
)
vehicle_row = entity.row_lookup("SELECT * FROM ev_vehicles", "ev_vehicles", "ev vehicle")


def _vehicle_totals(store: Store, vehicle_id: object) -> Payload:
    sessions = ev_fleet.session_aggregates(store, "vehicle_id", vehicle_id)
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
        (
            "connector_type",
            "ev_vehicles.connector_type",
            choice_filter(("ccs", "chademo", "type2", "type1", "nacs"), "connector_type"),
        ),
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
    connector_type: str | None = None,
    odometer_milli_km: int = 0,
    note: str = "",
) -> Payload:
    code = require_code(code)
    fleet = require_name(fleet_name, "fleet_name")
    require_positive(battery_capacity_wh, "battery_capacity")
    require_positive(max_charge_w, "max_charge")
    require_non_negative(max_discharge_w, "max_discharge")
    require_non_negative(odometer_milli_km, "odometer")
    inlet = (
        require_choice(
            connector_type, ("ccs", "chademo", "type2", "type1", "nacs"), "connector_type"
        )
        if connector_type is not None
        else None
    )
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
                "connector_type": inlet,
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
