"""Maintenance boats and their trips on floating-solar reservoirs.

A boat carries a crew capacity and a wave-height limit; a trip is
refused whole past either, never trimmed to fit. Trips run from an
active boat, to an array on the same reservoir, one live trip per
boat per day. A cleaning trip names the biofouling case it was
dispatched for, which must already be in cleaning; completing the
trip second-person clears that case in the same transaction, so
clearance and the trip that earned it cannot disagree.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, validate
from solvara.fpv_arrays import ARRAY_STATUSES, ARRAY_TRANSITIONS, require_live_array
from solvara.fpv_ops import FOULING_TRANSITIONS, fouling_row
from solvara.fpv_reservoirs import require_live_reservoir
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import require_non_negative, require_positive

BOAT_KINDS = ("workboat", "catamaran", "barge", "rib")
TRIP_PURPOSES = ("inspection", "cleaning", "repair", "survey")
TRIP_STATUSES = ("planned", "completed", "cancelled")
TRIP_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}

_BOAT_SELECT = (
    "SELECT fpv_boats.*, fpv_reservoirs.code AS reservoir_code,"
    " fpv_reservoirs.status AS reservoir_status FROM fpv_boats"
    " JOIN fpv_reservoirs ON fpv_reservoirs.id = fpv_boats.reservoir_id"
)
_BOAT_SPEC: entity.Spec = (
    "code",
    ("reservoir", "reservoir_code"),
    "name",
    "kind",
    "crew_capacity",
    "max_wave_tenths_m",
    entity.tenths_field("max_wave_m", "max_wave_tenths_m"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
boat_row = entity.row_lookup(_BOAT_SELECT, "fpv_boats", "maintenance boat")
require_live_boat = entity.status_guard(
    boat_row,
    "maintenance boat",
    forbidden={"retired": ("boat_retired", "is retired")},
)
require_active_boat = entity.status_guard(
    boat_row,
    "maintenance boat",
    forbidden={"retired": ("boat_retired", "is retired")},
    required=("active", "boat_not_active", "; trips need an active boat"),
)


def present_boat(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _BOAT_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM fpv_boat_trips WHERE boat_id = ?"
            "   AND status = 'planned') AS planned_trips,"
            " (SELECT COUNT(*) FROM fpv_boat_trips WHERE boat_id = ?"
            "   AND status = 'completed') AS completed_trips",
            (row["id"],) * 2,
        )
    )
    presented.update(entity.int_totals(totals, "planned_trips", "completed_trips"))
    latest = store.fetch_one(
        "SELECT trip_on FROM fpv_boat_trips WHERE boat_id = ?"
        " AND status = 'completed' ORDER BY trip_on DESC, code DESC LIMIT 1",
        (row["id"],),
    )
    presented["latest_trip_on"] = None if latest is None else latest["trip_on"]
    return presented


get_boat = entity.derived_presenter(boat_row, present_boat)
list_boats = entity.presenting_lister(
    "list_boats",
    _BOAT_SELECT,
    _BOAT_SPEC,
    "fpv_boats.code",
    (
        ("reservoir_code", "fpv_reservoirs.code", validate.optional_code),
        ("status", "fpv_boats.status", validate.choice_filter(ARRAY_STATUSES, "status")),
        ("kind", "fpv_boats.kind", validate.choice_filter(BOAT_KINDS, "kind")),
    ),
    get_boat,
)


def add_boat(
    store: Store,
    actor: str,
    *,
    code: str,
    reservoir_code: str,
    name: str,
    kind: str,
    crew_capacity: int,
    max_wave_tenths_m: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    kind = validate.require_choice(kind, BOAT_KINDS, "kind")
    require_positive(crew_capacity, "crew_capacity")
    require_non_negative(max_wave_tenths_m, "max_wave")
    note = validate.optional_text(note, "note")
    with store.transaction():
        reservoir = require_live_reservoir(store, reservoir_code)
        return entity.create_row(
            store,
            actor,
            table="fpv_boats",
            label="maintenance boat",
            values={
                "code": code,
                "reservoir_id": reservoir["id"],
                "name": name,
                "kind": kind,
                "crew_capacity": crew_capacity,
                "max_wave_tenths_m": max_wave_tenths_m,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="fpvboat.add",
            entity="fpv_boat",
            detail=f"{name} on {reservoir_code}",
            present_row=lambda s, c: get_boat(s, c),
        )


def _boat_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and row["reservoir_status"] != "active":
            raise errors.ConflictError(
                f"floating reservoir {row['reservoir_code']} is"
                f" {row['reservoir_status']}; boats activate only"
                " on an active reservoir",
                code="reservoir_not_active",
            )
        if target == "retired":
            planned = store.fetch_one(
                "SELECT code FROM fpv_boat_trips WHERE boat_id = ?"
                " AND status = 'planned' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if planned is not None:
                raise errors.ConflictError(
                    f"maintenance boat {code} still has planned trip"
                    f" {planned['code']}",
                    code="boat_trips_planned",
                )

    return guard


set_boat_status = entity.status_setter(
    ARRAY_STATUSES,
    table="fpv_boats",
    label="maintenance boat",
    lookup=boat_row,
    transitions=ARRAY_TRANSITIONS,
    audit_action="fpvboat.status",
    entity="fpv_boat",
    get_one=get_boat,
    guard_factory=_boat_guard,
)

_TRIP_SELECT = (
    "SELECT fpv_boat_trips.*, fpv_boats.code AS boat_code,"
    " fpv_arrays.code AS array_code,"
    " fpv_biofouling.code AS biofouling_code FROM fpv_boat_trips"
    " JOIN fpv_boats ON fpv_boats.id = fpv_boat_trips.boat_id"
    " LEFT JOIN fpv_arrays ON fpv_arrays.id = fpv_boat_trips.array_id"
    " LEFT JOIN fpv_biofouling"
    "   ON fpv_biofouling.id = fpv_boat_trips.biofouling_id"
)
_TRIP_SPEC: entity.Spec = (
    "code",
    ("boat", "boat_code"),
    ("array", "array_code"),
    ("biofouling", "biofouling_code"),
    "purpose",
    "trip_on",
    "crew_count",
    "wave_tenths_m",
    entity.tenths_field("wave_m", "wave_tenths_m"),
    "status",
    "created_by",
    "completed_by",
    "completed_on",
    *entity.SPEC_TAIL,
)
trip_row = entity.row_lookup(_TRIP_SELECT, "fpv_boat_trips", "boat trip")
get_trip = entity.presenter(trip_row, _TRIP_SPEC)
list_trips = entity.lister(
    "list_trips",
    _TRIP_SELECT,
    _TRIP_SPEC,
    "fpv_boat_trips.trip_on, fpv_boat_trips.code",
    (
        ("boat_code", "fpv_boats.code", validate.optional_code),
        ("array_code", "fpv_arrays.code", validate.optional_code),
        ("status", "fpv_boat_trips.status", validate.choice_filter(TRIP_STATUSES, "status")),
        (
            "purpose",
            "fpv_boat_trips.purpose",
            validate.choice_filter(TRIP_PURPOSES, "purpose"),
        ),
    ),
)


def add_trip(
    store: Store,
    actor: str,
    *,
    code: str,
    boat_code: str,
    array_code: str | None = None,
    biofouling_code: str | None = None,
    purpose: str,
    trip_on: str,
    crew_count: int,
    wave_tenths_m: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    purpose = validate.require_choice(purpose, TRIP_PURPOSES, "purpose")
    day = parse_day(trip_on, "trip_on").isoformat()
    require_positive(crew_count, "crew_count")
    require_non_negative(wave_tenths_m, "wave")
    if biofouling_code is not None and purpose != "cleaning":
        raise errors.ValidationError(
            "only a cleaning trip names a biofouling case",
            code="trip_fouling_needs_cleaning",
        )
    if biofouling_code is not None and array_code is None:
        raise errors.ValidationError(
            "a cleaning trip names the array it cleans",
            code="trip_fouling_needs_array",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        boat = require_active_boat(store, boat_code)
        if crew_count > int(boat["crew_capacity"]):
            raise errors.ValidationError(
                f"crew_count {crew_count} exceeds boat {boat_code}"
                f" capacity {boat['crew_capacity']}",
                code="crew_exceeds_capacity",
            )
        if wave_tenths_m > int(boat["max_wave_tenths_m"]):
            raise errors.ValidationError(
                f"wave {wave_tenths_m} tenths-m exceeds boat {boat_code}"
                f" limit {boat['max_wave_tenths_m']} tenths-m",
                code="wave_exceeds_boat_limit",
            )
        array = require_live_array(store, array_code) if array_code else None
        if array is not None and int(array["reservoir_id"]) != int(boat["reservoir_id"]):
            raise errors.ValidationError(
                f"array {array_code} is on reservoir"
                f" {array['reservoir_code']}, not {boat['reservoir_code']}",
                code="array_reservoir_mismatch",
            )
        fouling = fouling_row(store, biofouling_code) if biofouling_code else None
        if fouling is not None:
            if array is None or int(fouling["array_id"]) != int(array["id"]):
                raise errors.ValidationError(
                    f"biofouling case {biofouling_code} is on array"
                    f" {fouling['array_code']}, not {array_code}",
                    code="fouling_array_mismatch",
                )
            if fouling["status"] != "cleaning":
                raise errors.ConflictError(
                    f"biofouling case {biofouling_code} is"
                    f" {fouling['status']}; cleaning trips dispatch"
                    " only to a case in cleaning",
                    code="fouling_not_cleaning",
                )
        existing = store.fetch_one(
            "SELECT code FROM fpv_boat_trips WHERE boat_id = ?"
            " AND trip_on = ? AND status != 'cancelled'",
            (boat["id"], day),
        )
        if existing is not None:
            raise errors.ConflictError(
                f"boat {boat_code} already has trip {existing['code']}"
                f" on {day}",
                code="trip_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="fpv_boat_trips",
            label="boat trip",
            values={
                "code": code,
                "boat_id": boat["id"],
                "array_id": array["id"] if array else None,
                "biofouling_id": fouling["id"] if fouling else None,
                "purpose": purpose,
                "trip_on": day,
                "crew_count": crew_count,
                "wave_tenths_m": wave_tenths_m,
                "status": "planned",
                "created_by": actor,
                "completed_by": None,
                "completed_on": None,
                "note": note,
            },
            audit_action="fpvtrip.add",
            entity="fpv_boat_trip",
            detail=f"{purpose} by {boat_code} on {day}",
            present_row=lambda s, c: get_trip(s, c),
        )


def set_trip_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, TRIP_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = trip_row(store, code)
        entity.check_transition("boat trip", code, str(row["status"]), target, TRIP_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "completed":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"boat trip {code} was planned by {actor};"
                " a second person must complete it",
            )
            if day < str(row["trip_on"]):
                raise errors.ValidationError(
                    f"completed_on {day} precedes trip_on {row['trip_on']}",
                    code="completed_before_trip",
                )
            extra = {"completed_by": actor, "completed_on": day}
            if row["biofouling_id"] is not None:
                fouling = fouling_row(store, str(row["biofouling_code"]))
                if fouling["status"] != "cleaning":
                    raise errors.ConflictError(
                        f"biofouling case {row['biofouling_code']} is"
                        f" {fouling['status']}; the trip cannot clear it",
                        code="fouling_not_cleaning",
                    )
                entity.apply_status_change(
                    store,
                    actor,
                    table="fpv_biofouling",
                    label="biofouling case",
                    row=fouling,
                    target="cleared",
                    transitions=FOULING_TRANSITIONS,
                    audit_action="fpvfouling.status",
                    entity="fpv_biofouling",
                    audit_detail=f"cleaning->cleared via trip {code}",
                )
        entity.apply_status_change(
            store,
            actor,
            table="fpv_boat_trips",
            label="boat trip",
            row=row,
            target=target,
            transitions=TRIP_TRANSITIONS,
            audit_action="fpvtrip.status",
            entity="fpv_boat_trip",
            extra=extra,
        )
        return get_trip(store, code)
