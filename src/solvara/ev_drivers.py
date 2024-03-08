"""Fleet drivers, vehicle assignments and charge cards.

A driver belongs to a named fleet, carries a licence reference with
an expiry date, and moves active <-> suspended -> retired. An
assignment binds one driver to one vehicle over a date window: the
driver must be active with a licence covering the window start, the
vehicle must not be retired, and neither side may hold an overlapping
live assignment, so a vehicle never has two accountable drivers and a
driver is never promised to two vehicles at once. Closing an
assignment is dated and cannot precede its start.

A charge card is the driver's charging credential: its token
reference is unique while live, it expires on its own date, and
revocation is terminal. Suspending or retiring a driver refuses
while they hold a live assignment, so accountability is handed over
explicitly rather than vanishing.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity
from solvara.errors import ConflictError, ValidationError
from solvara.ev_vehicles import vehicle_row
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.validate import (
    choice_filter,
    name_filter,
    optional_code,
    optional_text,
    require_choice,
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
list_assignments = entity.lister(
    "list_assignments",
    _ASSIGNMENT_SELECT,
    _ASSIGNMENT_SPEC,
    "ev_driver_assignments.starts_on, ev_driver_assignments.code",
    (
        ("driver_code", "ev_drivers.code", optional_code),
        ("vehicle_code", "ev_vehicles.code", optional_code),
        (
            "status",
            "ev_driver_assignments.status",
            choice_filter(ASSIGNMENT_STATUSES, "status"),
        ),
    ),
)


def _overlap(
    store: Store, column: str, row_id: object, starts: str, ends: str | None
) -> str | None:
    """Live assignment overlapping [starts, ends) on one side."""
    if column not in ("driver_id", "vehicle_id"):
        raise ValidationError(f"unknown assignment column: {column}", code="unknown_column")
    found = store.fetch_one(
        f"SELECT code FROM ev_driver_assignments WHERE {column} = ?"  # noqa: S608
        " AND status = 'assigned'"
        " AND starts_on < COALESCE(?, '9999-12-31')"
        " AND ? < COALESCE(ends_on, '9999-12-31')"
        " ORDER BY code LIMIT 1",
        (row_id, ends, starts),
    )
    return str(found["code"]) if found is not None else None


def add_assignment(
    store: Store,
    actor: str,
    *,
    code: str,
    driver_code: str,
    vehicle_code: str,
    starts_on: str,
    ends_on: str | None = None,
    note: str = "",
) -> Payload:
    code = require_code(code)
    start = parse_day(starts_on, "starts_on")
    end = parse_day(ends_on, "ends_on") if ends_on else None
    if end is not None and end <= start:
        raise ValidationError("ends_on must be after starts_on", code="bad_period")
    with store.transaction():
        driver = driver_row(store, driver_code)
        vehicle = vehicle_row(store, vehicle_code)
        if driver["status"] != "active":
            raise ConflictError(
                f"ev driver {driver_code} is {driver['status']};"
                " only active drivers take assignments",
                code="driver_not_active",
            )
        if str(driver["licence_expires_on"]) < start.isoformat():
            raise ConflictError(
                f"ev driver {driver_code} licence expired"
                f" {driver['licence_expires_on']} before {start.isoformat()}",
                code="licence_expired",
            )
        if end is not None and str(driver["licence_expires_on"]) < end.isoformat():
            raise ConflictError(
                f"ev driver {driver_code} licence expires"
                f" {driver['licence_expires_on']} inside the assignment window",
                code="licence_expires_in_window",
            )
        if vehicle["status"] == "retired":
            raise ConflictError(f"ev vehicle {vehicle_code} is retired", code="vehicle_retired")
        for column, row, label in (
            ("driver_id", driver, "driver"),
            ("vehicle_id", vehicle, "vehicle"),
        ):
            clash = _overlap(
                store, column, row["id"], start.isoformat(), end.isoformat() if end else None
            )
            if clash is not None:
                raise ConflictError(
                    f"{label} already holds overlapping live assignment {clash}",
                    code="assignment_overlap",
                )
        return entity.create_row(
            store,
            actor,
            table="ev_driver_assignments",
            label="driver assignment",
            values={
                "code": code,
                "driver_id": driver["id"],
                "vehicle_id": vehicle["id"],
                "starts_on": start.isoformat(),
                "ends_on": end.isoformat() if end else None,
                "status": "assigned",
                "created_by": actor,
                "note": optional_text(note, "note"),
            },
            audit_action="evdriver.assign",
            entity="driver_assignment",
            detail=f"{driver_code} -> {vehicle_code} from {start.isoformat()}",
            present_row=lambda s, c: get_assignment(s, c),
        )


def set_assignment_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """Complete or cancel an assignment, dated not before its start."""
    target = require_choice(status, ASSIGNMENT_STATUSES, "status")
    day = parse_day(on, "closed_on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = assignment_row(store, code)
        entity.check_transition(
            "driver assignment", code, str(row["status"]), target, ASSIGNMENT_TRANSITIONS
        )
        if day < str(row["starts_on"]):
            raise ValidationError(
                f"closed_on {day} precedes starts_on {row['starts_on']}",
                code="closed_before_start",
            )
        entity.apply_status_change(
            store,
            actor,
            table="ev_driver_assignments",
            label="driver assignment",
            row=row,
            target=target,
            transitions=ASSIGNMENT_TRANSITIONS,
            audit_action="evdriver.assignment_status",
            entity="driver_assignment",
            extra={"closed_by": actor, "closed_on": day},
        )
        return get_assignment(store, code)


_CARD_SELECT = (
    "SELECT ev_charge_cards.*, ev_drivers.code AS driver_code,"
    " ev_drivers.name AS driver_name FROM ev_charge_cards"
    " JOIN ev_drivers ON ev_drivers.id = ev_charge_cards.driver_id"
)
_CARD_SPEC: entity.Spec = (
    "code",
    ("driver", "driver_code"),
    "driver_name",
    "token_ref",
    "issued_on",
    "expires_on",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
card_row = entity.row_lookup(_CARD_SELECT, "ev_charge_cards", "charge card")
get_card = entity.presenter(card_row, _CARD_SPEC)
list_cards = entity.lister(
    "list_cards",
    _CARD_SELECT,
    _CARD_SPEC,
    "ev_charge_cards.code",
    (
        ("driver_code", "ev_drivers.code", optional_code),
        ("status", "ev_charge_cards.status", choice_filter(CARD_STATUSES, "status")),
    ),
)


def add_card(
    store: Store,
    actor: str,
    *,
    code: str,
    driver_code: str,
    token_ref: str,
    issued_on: str,
    expires_on: str | None = None,
    note: str = "",
) -> Payload:
    code = require_code(code)
    token = require_name(token_ref, "token_ref")
    issued = parse_day(issued_on, "issued_on")
    expires = parse_day(expires_on, "expires_on") if expires_on else None
    if expires is not None and expires <= issued:
        raise ValidationError("expires_on must be after issued_on", code="bad_period")
    with store.transaction():
        driver = driver_row(store, driver_code)
        if driver["status"] == "retired":
            raise ConflictError(f"ev driver {driver_code} is retired", code="driver_retired")
        duplicate = store.fetch_one(
            "SELECT code FROM ev_charge_cards WHERE token_ref = ?"
            " AND status IN ('active','suspended') ORDER BY code LIMIT 1",
            (token,),
        )
        if duplicate is not None:
            raise ConflictError(
                f"token reference {token} is already live on card {duplicate['code']}",
                code="duplicate_token_ref",
            )
        return entity.create_row(
            store,
            actor,
            table="ev_charge_cards",
            label="charge card",
            values={
                "code": code,
                "driver_id": driver["id"],
                "token_ref": token,
                "issued_on": issued.isoformat(),
                "expires_on": expires.isoformat() if expires else None,
                "status": "active",
                "created_by": actor,
                "note": optional_text(note, "note"),
            },
            audit_action="evdriver.card_add",
            entity="charge_card",
            detail=f"card for {driver_code} issued {issued.isoformat()}",
            present_row=lambda s, c: get_card(s, c),
        )


set_card_status = entity.status_setter(
    CARD_STATUSES,
    table="ev_charge_cards",
    label="charge card",
    lookup=card_row,
    transitions=CARD_TRANSITIONS,
    audit_action="evdriver.card_status",
    entity="charge_card",
    get_one=get_card,
)
