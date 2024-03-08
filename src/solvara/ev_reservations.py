"""Connector reservations for fleet vehicles.

A reservation books one connector for one vehicle (optionally under
one driver) over a window. The connector must be available, the
vehicle active, and neither side may hold an overlapping live
reservation, so a booked charge point is a promise the hub can keep.
Check-in marks arrival; completion, cancellation and no-show close
the booking with who closed it and when, never before its window
opens. A charging session may name its reservation, which checks it
in as part of starting and refuses a session outside the booked
window or on a different connector or vehicle.
"""

from __future__ import annotations

from solvara import entity
from solvara.errors import ConflictError, ValidationError
from solvara.ev_connectors import connector_row
from solvara.ev_drivers import driver_row
from solvara.ev_vehicles import vehicle_row
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import format_instant, now_stamp, parse_instant
from solvara.validate import (
    choice_filter,
    optional_code,
    optional_text,
    require_choice,
    require_code,
)

RESERVATION_STATUSES = ("reserved", "checked_in", "completed", "cancelled", "no_show")
LIVE_STATUSES = ("reserved", "checked_in")

RESERVATION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "reserved": ("checked_in", "completed", "cancelled", "no_show"),
    "checked_in": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
    "no_show": (),
}

_SELECT = (
    "SELECT ev_reservations.*, ev_connectors.code AS connector_code,"
    " ev_chargers.code AS charger_code, sites.code AS site_code,"
    " ev_hubs.code AS hub_code, ev_vehicles.code AS vehicle_code,"
    " ev_drivers.code AS driver_code FROM ev_reservations"
    " JOIN ev_connectors ON ev_connectors.id = ev_reservations.connector_id"
    " JOIN ev_chargers ON ev_chargers.id = ev_connectors.charger_id"
    " JOIN sites ON sites.id = ev_chargers.site_id"
    " LEFT JOIN ev_hubs ON ev_hubs.id = ev_chargers.hub_id"
    " JOIN ev_vehicles ON ev_vehicles.id = ev_reservations.vehicle_id"
    " LEFT JOIN ev_drivers ON ev_drivers.id = ev_reservations.driver_id"
)
_SPEC: entity.Spec = (
    "code",
    ("connector", "connector_code"),
    ("charger", "charger_code"),
    ("site", "site_code"),
    ("hub", "hub_code"),
    ("vehicle", "vehicle_code"),
    ("driver", "driver_code"),
    "starts_at",
    "ends_at",
    "status",
    "created_by",
    "closed_by",
    "closed_at",
    *entity.SPEC_TAIL,
)
reservation_row = entity.row_lookup(_SELECT, "ev_reservations", "ev reservation")
get_reservation = entity.presenter(reservation_row, _SPEC)
list_reservations = entity.lister(
    "list_reservations",
    _SELECT,
    _SPEC,
    "ev_reservations.starts_at, ev_reservations.code",
    (
        ("connector_code", "ev_connectors.code", optional_code),
        ("vehicle_code", "ev_vehicles.code", optional_code),
        ("driver_code", "ev_drivers.code", optional_code),
        ("site_code", "sites.code", optional_code),
        ("status", "ev_reservations.status", choice_filter(RESERVATION_STATUSES, "status")),
    ),
)


def _overlap(store: Store, column: str, row_id: object, starts: str, ends: str) -> str | None:
    if column not in ("connector_id", "vehicle_id"):
        raise ValidationError(f"unknown reservation column: {column}", code="unknown_column")
    found = store.fetch_one(
        f"SELECT code FROM ev_reservations WHERE {column} = ?"  # noqa: S608
        " AND status IN ('reserved','checked_in')"
        " AND starts_at < ? AND ? < ends_at ORDER BY code LIMIT 1",
        (row_id, ends, starts),
    )
    return str(found["code"]) if found is not None else None


def add_reservation(
    store: Store,
    actor: str,
    *,
    code: str,
    connector_code: str,
    vehicle_code: str,
    starts_at: str,
    ends_at: str,
    driver_code: str | None = None,
    note: str = "",
) -> Payload:
    code = require_code(code)
    starts = parse_instant(starts_at, "starts_at")
    ends = parse_instant(ends_at, "ends_at")
    if ends <= starts:
        raise ValidationError("ends_at must be after starts_at", code="bad_period")
    starts_stamp, ends_stamp = format_instant(starts), format_instant(ends)
    with store.transaction():
        connector = connector_row(store, connector_code)
        vehicle = vehicle_row(store, vehicle_code)
        if connector["status"] != "available":
            raise ConflictError(
                f"ev connector {connector_code} is {connector['status']};"
                " only available connectors take reservations",
                code="connector_not_available",
            )
        if vehicle["status"] != "active":
            raise ConflictError(
                f"ev vehicle {vehicle_code} is {vehicle['status']};"
                " only active vehicles reserve connectors",
                code="vehicle_not_active",
            )
        inlet = vehicle["connector_type"]
        if inlet and inlet != connector["connector_type"]:
            raise ValidationError(
                f"ev vehicle {vehicle_code} inlet is {inlet},"
                f" connector {connector_code} is {connector['connector_type']}",
                code="connector_type_mismatch",
            )
        driver_id = None
        if driver_code is not None:
            driver = driver_row(store, driver_code)
            if driver["status"] != "active":
                raise ConflictError(
                    f"ev driver {driver_code} is {driver['status']}",
                    code="driver_not_active",
                )
            driver_id = driver["id"]
        for column, row, label in (
            ("connector_id", connector, "connector"),
            ("vehicle_id", vehicle, "vehicle"),
        ):
            clash = _overlap(store, column, row["id"], starts_stamp, ends_stamp)
            if clash is not None:
                raise ConflictError(
                    f"{label} already holds overlapping live reservation {clash}",
                    code="reservation_overlap",
                )
        return entity.create_row(
            store,
            actor,
            table="ev_reservations",
            label="ev reservation",
            values={
                "code": code,
                "connector_id": connector["id"],
                "vehicle_id": vehicle["id"],
                "driver_id": driver_id,
                "starts_at": starts_stamp,
                "ends_at": ends_stamp,
                "status": "reserved",
                "created_by": actor,
                "note": optional_text(note, "note"),
            },
            audit_action="evreservation.add",
            entity="ev_reservation",
            detail=f"{vehicle_code} on {connector_code} {starts_stamp}..{ends_stamp}",
            present_row=lambda s, c: get_reservation(s, c),
        )


def set_reservation_status(
    store: Store, actor: str, code: str, status: str, *, at: str | None = None
) -> Payload:
    """Check in, or close a reservation dated inside its window."""
    target = require_choice(status, RESERVATION_STATUSES, "status")
    stamp = format_instant(parse_instant(at, "at")) if at else now_stamp()
    with store.transaction():
        row = reservation_row(store, code)
        entity.check_transition(
            "ev reservation", code, str(row["status"]), target, RESERVATION_TRANSITIONS
        )
        if target == "checked_in":
            if not str(row["starts_at"]) <= stamp < str(row["ends_at"]):
                raise ValidationError(
                    f"check-in {stamp} is outside the booked window"
                    f" {row['starts_at']}..{row['ends_at']}",
                    code="outside_reservation_window",
                )
            extra: dict[str, object] = {}
        else:
            if stamp < str(row["starts_at"]):
                raise ValidationError(
                    f"close time {stamp} precedes starts_at {row['starts_at']}",
                    code="closed_before_start",
                )
            extra = {"closed_by": actor, "closed_at": stamp}
        entity.apply_status_change(
            store,
            actor,
            table="ev_reservations",
            label="ev reservation",
            row=row,
            target=target,
            transitions=RESERVATION_TRANSITIONS,
            audit_action="evreservation.status",
            entity="ev_reservation",
            extra=extra,
        )
        return get_reservation(store, code)
