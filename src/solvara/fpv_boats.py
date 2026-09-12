"""Maintenance boats and their trips on floating-solar reservoirs.

A boat carries a crew capacity and a wave-height limit; a trip is
refused whole past either, never trimmed to fit. Trips run from an
active boat, to an array on the same reservoir, one live trip per
boat per day. A cleaning trip names the biofouling case it was
dispatched for, which must already be in cleaning; completing the
trip second-person clears that case in the same transaction, so
clearance and the trip that earned it cannot disagree.
"""

from __future__ import annotations  # noqa: I001


from solvara import entity, errors, validate
from solvara.fpv_arrays import require_live_array
from solvara.fpv_ops import FOULING_TRANSITIONS, fouling_row
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import require_non_negative, require_positive

from solvara.fpv_boats_records import (
    BOAT_KINDS as BOAT_KINDS,
    TRIP_PURPOSES as TRIP_PURPOSES,
    TRIP_STATUSES as TRIP_STATUSES,
    TRIP_TRANSITIONS as TRIP_TRANSITIONS,
    _BOAT_SELECT as _BOAT_SELECT,
    _BOAT_SPEC as _BOAT_SPEC,
    boat_row as boat_row,
    require_live_boat as require_live_boat,
    require_active_boat as require_active_boat,
    present_boat as present_boat,
    get_boat as get_boat,
    list_boats as list_boats,
    add_boat as add_boat,
    _boat_guard as _boat_guard,
    set_boat_status as set_boat_status,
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
                f"boat {boat_code} already has trip {existing['code']}" f" on {day}",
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
                f"boat trip {code} was planned by {actor};" " a second person must complete it",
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
