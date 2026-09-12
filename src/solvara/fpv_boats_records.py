"""Maintenance boats and their trips on floating-solar reservoirs.

Split from ``fpv_boats`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``fpv_boats``, which
import surface.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, validate
from solvara.fpv_arrays import ARRAY_STATUSES, ARRAY_TRANSITIONS
from solvara.fpv_reservoirs import require_live_reservoir
from solvara.render import Payload
from solvara.store import Row, Store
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
                    f"maintenance boat {code} still has planned trip" f" {planned['code']}",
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
