"""EV fleet vehicles.

Split from ``ev_fleet`` at the vehicle seam: a vehicle belongs to a
named fleet/depot, carries a battery capacity with charge and
discharge power limits, and moves active <-> maintenance -> retired.
Discharge power exists exactly when the vehicle is V2G-capable, so a
dispatch can never be promised against a one-way vehicle. Session
and dispatch totals are derived at presentation time.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, ev_fleet
from solvara.entity_lifecycle import update_row
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import (
    format_kwh,
    format_milliunits,
    ratio_bp,
    require_non_negative,
    require_positive,
)
from solvara.validate import (
    choice_filter,
    name_filter,
    optional_code,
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


def _set_vehicle_status_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target in ("maintenance", "retired"):
            blocker = ev_fleet.live_blocker(store, "vehicle_id", row["id"])
            if blocker is not None:
                raise ConflictError(
                    f"ev vehicle {code} is pinned by live commitment {blocker}",
                    code="vehicle_busy",
                )

    return guard


set_vehicle_status = entity.status_setter(
    VEHICLE_STATUSES,
    table="ev_vehicles",
    label="ev vehicle",
    lookup=vehicle_row,
    transitions=VEHICLE_TRANSITIONS,
    audit_action="evvehicle.status",
    entity="ev_vehicle",
    get_one=get_vehicle,
    guard_factory=_set_vehicle_status_guard,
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
        update_row(store, "ev_vehicles", row["id"], {"odometer_milli_km": odometer_milli_km})
        store.audit(
            actor,
            "evvehicle.odometer",
            "ev_vehicle",
            code,
            f"{format_milliunits(int(row['odometer_milli_km']))}"
            f"->{format_milliunits(odometer_milli_km)} km",
        )
        return get_vehicle(store, code)


# Battery-health readings: measured usable capacity against the
# nameplate, verified second-person. State of health is derived,
# never stored, and a verified reading above nameplate is refused
# rather than clamped to 100%.
HEALTH_STATUSES = entity.RECORDED_VERIFIED_STATUSES
HEALTH_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}

_HEALTH_SELECT = (
    "SELECT ev_battery_health.*, ev_vehicles.code AS vehicle_code,"
    " ev_vehicles.battery_capacity_wh AS nameplate_wh FROM ev_battery_health"
    " JOIN ev_vehicles ON ev_vehicles.id = ev_battery_health.vehicle_id"
)
_HEALTH_SPEC: entity.Spec = (
    "code",
    ("vehicle", "vehicle_code"),
    "measured_on",
    "capacity_wh",
    entity.kwh_field("capacity_kwh", "capacity_wh"),
    "nameplate_wh",
    ("soh_bp", lambda row: ratio_bp(int(row["capacity_wh"]), int(row["nameplate_wh"]))),
    "cycle_count",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
health_row = entity.row_lookup(_HEALTH_SELECT, "ev_battery_health", "battery health")
get_health = entity.presenter(health_row, _HEALTH_SPEC)
list_health = entity.lister(
    "list_health",
    _HEALTH_SELECT,
    _HEALTH_SPEC,
    "ev_battery_health.measured_on, ev_battery_health.code",
    (
        ("vehicle_code", "ev_vehicles.code", optional_code),
        ("status", "ev_battery_health.status", choice_filter(HEALTH_STATUSES, "status")),
    ),
)


def add_health(
    store: Store,
    actor: str,
    *,
    code: str,
    vehicle_code: str,
    measured_on: str,
    capacity_wh: int,
    cycle_count: int = 0,
    note: str = "",
) -> Payload:
    code = require_code(code)
    require_positive(capacity_wh, "capacity")
    require_non_negative(cycle_count, "cycle_count")
    measured = parse_day(measured_on, "measured_on")
    with store.transaction():
        vehicle = vehicle_row(store, vehicle_code)
        if capacity_wh > int(vehicle["battery_capacity_wh"]):
            raise ValidationError(
                f"measured capacity {format_kwh(capacity_wh)} kWh exceeds vehicle"
                f" {vehicle_code} nameplate"
                f" {format_kwh(int(vehicle['battery_capacity_wh']))} kWh",
                code="capacity_above_nameplate",
            )
        latest = store.fetch_one(
            "SELECT cycle_count FROM ev_battery_health WHERE vehicle_id = ?"
            " AND status != 'void' ORDER BY measured_on DESC, code DESC LIMIT 1",
            (vehicle["id"],),
        )
        if latest is not None and cycle_count < int(latest["cycle_count"]):
            raise ValidationError(
                f"cycle count {cycle_count} is below the last recorded"
                f" {latest['cycle_count']}; cycles never run backwards",
                code="cycles_backwards",
            )
        return entity.create_row(
            store,
            actor,
            table="ev_battery_health",
            label="battery health",
            values={
                "code": code,
                "vehicle_id": vehicle["id"],
                "measured_on": measured.isoformat(),
                "capacity_wh": capacity_wh,
                "cycle_count": cycle_count,
                "status": "recorded",
                "created_by": actor,
                "note": optional_text(note, "note"),
            },
            audit_action="evvehicle.health_add",
            entity="battery_health",
            detail=f"{vehicle_code} {capacity_wh} Wh on {measured.isoformat()}",
            present_row=lambda s, c: get_health(s, c),
        )


def set_health_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """Verify a health reading second-person, or void it."""
    target = require_choice(status, HEALTH_STATUSES, "status")
    day = parse_day(on, "verified_on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = health_row(store, code)
        entity.check_transition(
            "battery health", code, str(row["status"]), target, HEALTH_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"battery health {code} was recorded by {actor};" " a second person must verify it",
            )
            if day < str(row["measured_on"]):
                raise ValidationError(
                    f"verified_on {day} precedes measured_on {row['measured_on']}",
                    code="verified_before_measured",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ev_battery_health",
            label="battery health",
            row=row,
            target=target,
            transitions=HEALTH_TRANSITIONS,
            audit_action="evvehicle.health_status",
            entity="battery_health",
            extra=extra,
        )
        return get_health(store, code)
