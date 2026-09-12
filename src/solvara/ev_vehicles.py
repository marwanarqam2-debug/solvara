"""EV fleet vehicles.

Split from ``ev_fleet`` at the vehicle seam: a vehicle belongs to a
named fleet/depot, carries a battery capacity with charge and
discharge power limits, and moves active <-> maintenance -> retired.
Discharge power exists exactly when the vehicle is V2G-capable, so a
dispatch can never be promised against a one-way vehicle. Session
and dispatch totals are derived at presentation time.
"""

from __future__ import annotations  # noqa: I001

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
    optional_code,
    optional_text,
    require_choice,
    require_code,
)

from solvara.ev_vehicles_records import (
    VEHICLE_STATUSES as VEHICLE_STATUSES,
    VEHICLE_TRANSITIONS as VEHICLE_TRANSITIONS,
    _VEHICLE_SPEC as _VEHICLE_SPEC,
    vehicle_row as vehicle_row,
    _vehicle_totals as _vehicle_totals,
    get_vehicle as get_vehicle,
    list_vehicles as list_vehicles,
    add_vehicle as add_vehicle,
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
