"""Fleet drivers, vehicle assignments and charge cards.

Split from ``ev_drivers`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``ev_drivers``, which
import surface.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity
from solvara.errors import ConflictError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.validate import (
    choice_filter,
    name_filter,
    optional_text,
    require_code,
    require_name,
)

DRIVER_STATUSES = ("active", "suspended", "retired")
ASSIGNMENT_STATUSES = ("assigned", "completed", "cancelled")
CARD_STATUSES = ("active", "suspended", "revoked", "expired")

DRIVER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
ASSIGNMENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "assigned": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
CARD_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "revoked", "expired"),
    "suspended": ("active", "revoked", "expired"),
    "revoked": (),
    "expired": (),
}

_DRIVER_SPEC: entity.Spec = (
    "code",
    "name",
    "licence_ref",
    "licence_expires_on",
    "fleet_name",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
driver_row = entity.row_lookup("SELECT * FROM ev_drivers", "ev_drivers", "ev driver")


def _driver_totals(store: Store, driver_id: object) -> Payload:
    counts = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM ev_driver_assignments WHERE driver_id = ?"
            "   AND status = 'assigned') AS live_assignments,"
            " (SELECT COUNT(*) FROM ev_driver_assignments"
            "   WHERE driver_id = ?) AS assignments,"
            " (SELECT COUNT(*) FROM ev_charge_cards WHERE driver_id = ?"
            "   AND status = 'active') AS active_cards",
            (driver_id,) * 3,
        )
    )
    return {
        "live_assignments": int(counts["live_assignments"]),
        "assignment_count": int(counts["assignments"]),
        "active_cards": int(counts["active_cards"]),
    }


def get_driver(store: Store, code: str) -> Payload:
    row = driver_row(store, code)
    return {**entity.present(row, _DRIVER_SPEC), **_driver_totals(store, row["id"])}


list_drivers = entity.presenting_lister(
    "list_drivers",
    "SELECT * FROM ev_drivers",
    _DRIVER_SPEC,
    "ev_drivers.code",
    (
        ("fleet_name", "ev_drivers.fleet_name", name_filter("fleet_name")),
        ("status", "ev_drivers.status", choice_filter(DRIVER_STATUSES, "status")),
    ),
    get_driver,
)


def add_driver(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    licence_ref: str,
    licence_expires_on: str,
    fleet_name: str,
    note: str = "",
) -> Payload:
    code = require_code(code)
    name = require_name(name)
    licence = require_name(licence_ref, "licence_ref")
    fleet = require_name(fleet_name, "fleet_name")
    expires = parse_day(licence_expires_on, "licence_expires_on")
    with store.transaction():
        return entity.create_row(
            store,
            actor,
            table="ev_drivers",
            label="ev driver",
            values={
                "code": code,
                "name": name,
                "licence_ref": licence,
                "licence_expires_on": expires.isoformat(),
                "fleet_name": fleet,
                "status": "active",
                "created_by": actor,
                "note": optional_text(note, "note"),
            },
            audit_action="evdriver.add",
            entity="ev_driver",
            detail=f"{name} {fleet} licence to {expires.isoformat()}",
            present_row=lambda s, c: get_driver(s, c),
        )


def _driver_status_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target in ("suspended", "retired"):
            live = store.fetch_one(
                "SELECT code FROM ev_driver_assignments WHERE driver_id = ?"
                " AND status = 'assigned' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if live is not None:
                raise ConflictError(
                    f"ev driver {code} holds live assignment {live['code']}",
                    code="driver_assigned",
                )

    return guard


set_driver_status = entity.status_setter(
    DRIVER_STATUSES,
    table="ev_drivers",
    label="ev driver",
    lookup=driver_row,
    transitions=DRIVER_TRANSITIONS,
    audit_action="evdriver.status",
    entity="ev_driver",
    get_one=get_driver,
    guard_factory=_driver_status_guard,
)


_ASSIGNMENT_SELECT = (
    "SELECT ev_driver_assignments.*, ev_drivers.code AS driver_code,"
    " ev_drivers.name AS driver_name, ev_vehicles.code AS vehicle_code,"
    " ev_vehicles.fleet_name AS fleet_name FROM ev_driver_assignments"
    " JOIN ev_drivers ON ev_drivers.id = ev_driver_assignments.driver_id"
    " JOIN ev_vehicles ON ev_vehicles.id = ev_driver_assignments.vehicle_id"
)
_ASSIGNMENT_SPEC: entity.Spec = (
    "code",
    ("driver", "driver_code"),
    "driver_name",
    ("vehicle", "vehicle_code"),
    "fleet_name",
    "starts_on",
    "ends_on",
    "status",
    "created_by",
    "closed_by",
    "closed_on",
    *entity.SPEC_TAIL,
)
assignment_row = entity.row_lookup(_ASSIGNMENT_SELECT, "ev_driver_assignments", "driver assignment")
get_assignment = entity.presenter(assignment_row, _ASSIGNMENT_SPEC)
