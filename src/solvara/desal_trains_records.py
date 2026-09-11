"""RO trains, membrane sets and membrane cleanings.

Split from ``desal_trains`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``desal_trains``, which
import surface.
"""

from __future__ import annotations  # noqa: I001


from solvara import entity, errors, validate
from solvara.desal_cleanings import (
    CLEANING_KINDS as CLEANING_KINDS,
    CLEANING_STATUSES as CLEANING_STATUSES,
    CLEANING_TRANSITIONS as CLEANING_TRANSITIONS,
    add_cleaning as add_cleaning,
    cleaning_row as cleaning_row,
    get_cleaning as get_cleaning,
    list_cleanings as list_cleanings,
    set_cleaning_status as set_cleaning_status,
)
from solvara.desal_plants import GEAR_STATUSES, require_live_plant
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import require_positive

TRAIN_KINDS = ("ro", "nf", "med", "msf", "edr")
MEMBRANE_KINDS = ("spiral_wound", "hollow_fiber", "plate_frame", "tubular")

_TRAIN_SELECT = (
    "SELECT des_trains.*, des_plants.code AS plant_code,"
    " des_plants.status AS plant_status,"
    " des_plants.design_capacity_m3_day AS design_capacity_m3_day"
    " FROM des_trains"
    " JOIN des_plants ON des_plants.id = des_trains.plant_id"
)
_TRAIN_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    "name",
    "kind",
    "capacity_m3_day",
    "vessel_count",
    "max_pressure_milli_bar",
    entity.milli_field("max_pressure_bar", "max_pressure_milli_bar"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
train_row = entity.row_lookup(_TRAIN_SELECT, "des_trains", "desalination train")
require_live_train = entity.status_guard(
    train_row,
    "desalination train",
    forbidden={"retired": ("train_retired", "is retired")},
)
require_active_train = entity.status_guard(
    train_row,
    "desalination train",
    forbidden={"retired": ("train_retired", "is retired")},
    required=("active", "train_not_active", "; this needs an active train"),
)


def present_train(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _TRAIN_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM des_membranes WHERE train_id = ?"
            "   AND status = 'active') AS active_membranes,"
            " (SELECT COALESCE(SUM(area_milli_m2), 0) FROM des_membranes"
            "   WHERE train_id = ? AND status = 'active') AS area,"
            " (SELECT COUNT(*) FROM des_cleanings JOIN des_membranes"
            "   ON des_membranes.id = des_cleanings.membrane_id"
            "   WHERE des_membranes.train_id = ?"
            "   AND des_cleanings.status IN ('planned','in_progress'))"
            "   AS open_cleanings,"
            " (SELECT COALESCE(SUM(permeate_milli_m3), 0)"
            "   FROM des_production WHERE train_id = ?"
            "   AND status IN ('confirmed','locked')) AS permeate",
            (row["id"],) * 4,
        )
    )
    presented.update(entity.int_totals(totals, "active_membranes", "open_cleanings"))
    presented["active_membrane_area_milli_m2"] = int(totals["area"])
    presented["confirmed_permeate_milli_m3"] = int(totals["permeate"])
    return presented


get_train = entity.derived_presenter(train_row, present_train)
list_trains = entity.presenting_lister(
    "list_trains",
    _TRAIN_SELECT,
    _TRAIN_SPEC,
    "des_trains.code",
    (
        ("plant_code", "des_plants.code", validate.optional_code),
        ("status", "des_trains.status", validate.choice_filter(GEAR_STATUSES, "status")),
        ("kind", "des_trains.kind", validate.choice_filter(TRAIN_KINDS, "kind")),
    ),
    get_train,
)


def add_train(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    name: str,
    kind: str,
    capacity_m3_day: int,
    vessel_count: int,
    max_pressure_milli_bar: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    kind = validate.require_choice(kind, TRAIN_KINDS, "kind")
    require_positive(capacity_m3_day, "capacity")
    require_positive(vessel_count, "vessel_count")
    require_positive(max_pressure_milli_bar, "max_pressure")
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = require_live_plant(store, plant_code)
        used = entity.require_written(
            store.fetch_one(
                "SELECT COALESCE(SUM(capacity_m3_day), 0) AS capacity"
                " FROM des_trains WHERE plant_id = ?"
                " AND status != 'retired'",
                (plant["id"],),
            )
        )
        if int(used["capacity"]) + capacity_m3_day > int(plant["design_capacity_m3_day"]):
            raise errors.ValidationError(
                f"train capacity {int(used['capacity']) + capacity_m3_day}"
                f" m3/day exceeds plant {plant_code} design"
                f" {plant['design_capacity_m3_day']} m3/day",
                code="train_capacity_exceeds_plant",
            )
        return entity.create_row(
            store,
            actor,
            table="des_trains",
            label="desalination train",
            values={
                "code": code,
                "plant_id": plant["id"],
                "name": name,
                "kind": kind,
                "capacity_m3_day": capacity_m3_day,
                "vessel_count": vessel_count,
                "max_pressure_milli_bar": max_pressure_milli_bar,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="destrain.add",
            entity="des_train",
            detail=f"{name} on {plant_code}",
            present_row=lambda s, c: get_train(s, c),
        )
