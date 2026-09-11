"""RO trains, membrane sets and membrane cleanings.

Live train capacity may not exceed the plant design capacity and a
train activates only on an active plant. A membrane set's pressure
rating may not exceed its train's, its replacement date derives
from installation plus design life, and it activates only on an
active train. Cleanings move planned to completed second-person
with the measured flux recovery recorded, never assumed.
"""

from __future__ import annotations  # noqa: I001

from collections.abc import Callable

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
from solvara.desal_plants import GEAR_STATUSES, GEAR_TRANSITIONS
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import add_months, parse_day
from solvara.units import require_positive

from solvara.desal_trains_records import (
    TRAIN_KINDS as TRAIN_KINDS,
    MEMBRANE_KINDS as MEMBRANE_KINDS,
    _TRAIN_SELECT as _TRAIN_SELECT,
    _TRAIN_SPEC as _TRAIN_SPEC,
    train_row as train_row,
    require_live_train as require_live_train,
    require_active_train as require_active_train,
    present_train as present_train,
    get_train as get_train,
    list_trains as list_trains,
    add_train as add_train,
)


def _train_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and row["plant_status"] != "active":
            raise errors.ConflictError(
                f"desalination plant {row['plant_code']} is"
                f" {row['plant_status']}; train {code} activates only"
                " on an active plant",
                code="plant_not_active",
            )
        if target == "retired":
            found = store.fetch_one(
                "SELECT code FROM des_membranes WHERE train_id = ?"
                " AND status != 'retired' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if found is not None:
                raise errors.ConflictError(
                    f"desalination train {code} still has live membrane" f" set {found['code']}",
                    code="train_membranes_live",
                )

    return guard


set_train_status = entity.status_setter(
    GEAR_STATUSES,
    table="des_trains",
    label="desalination train",
    lookup=train_row,
    transitions=GEAR_TRANSITIONS,
    audit_action="destrain.status",
    entity="des_train",
    get_one=get_train,
    guard_factory=_train_guard,
)

_MEMBRANE_SELECT = (
    "SELECT des_membranes.*, des_trains.code AS train_code,"
    " des_trains.status AS train_status,"
    " des_trains.max_pressure_milli_bar AS train_pressure_milli_bar,"
    " des_plants.code AS plant_code FROM des_membranes"
    " JOIN des_trains ON des_trains.id = des_membranes.train_id"
    " JOIN des_plants ON des_plants.id = des_trains.plant_id"
)
_MEMBRANE_SPEC: entity.Spec = (
    "code",
    ("train", "train_code"),
    ("plant", "plant_code"),
    "kind",
    "element_count",
    "area_milli_m2",
    entity.milli_field("area_m2", "area_milli_m2"),
    "installed_on",
    "design_life_months",
    "max_pressure_milli_bar",
    entity.milli_field("max_pressure_bar", "max_pressure_milli_bar"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
membrane_row = entity.row_lookup(_MEMBRANE_SELECT, "des_membranes", "membrane set")
require_live_membrane = entity.status_guard(
    membrane_row,
    "membrane set",
    forbidden={"retired": ("membrane_retired", "is retired")},
)


def present_membrane(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _MEMBRANE_SPEC)
    installed = parse_day(str(row["installed_on"]), "installed_on")
    presented["replace_by"] = add_months(installed, int(row["design_life_months"])).isoformat()
    presented["area_per_element_milli_m2"] = int(row["area_milli_m2"]) // int(row["element_count"])
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM des_cleanings WHERE membrane_id = ?"
            "   AND status = 'completed') AS completed_cleanings,"
            " (SELECT COUNT(*) FROM des_cleanings WHERE membrane_id = ?"
            "   AND status IN ('planned','in_progress'))"
            "   AS open_cleanings",
            (row["id"],) * 2,
        )
    )
    presented.update(entity.int_totals(totals, "completed_cleanings", "open_cleanings"))
    latest = store.fetch_one(
        "SELECT flux_recovery_bp, completed_on FROM des_cleanings"
        " WHERE membrane_id = ? AND status = 'completed'"
        " ORDER BY completed_on DESC, code DESC LIMIT 1",
        (row["id"],),
    )
    presented["latest_flux_recovery_bp"] = (
        None if latest is None else int(latest["flux_recovery_bp"])
    )
    presented["latest_cleaning_on"] = None if latest is None else latest["completed_on"]
    return presented


get_membrane = entity.derived_presenter(membrane_row, present_membrane)
list_membranes = entity.presenting_lister(
    "list_membranes",
    _MEMBRANE_SELECT,
    _MEMBRANE_SPEC,
    "des_membranes.code",
    (
        ("train_code", "des_trains.code", validate.optional_code),
        ("plant_code", "des_plants.code", validate.optional_code),
        (
            "status",
            "des_membranes.status",
            validate.choice_filter(GEAR_STATUSES, "status"),
        ),
        ("kind", "des_membranes.kind", validate.choice_filter(MEMBRANE_KINDS, "kind")),
    ),
    get_membrane,
)


def add_membrane(
    store: Store,
    actor: str,
    *,
    code: str,
    train_code: str,
    kind: str,
    element_count: int,
    area_milli_m2: int,
    installed_on: str,
    design_life_months: int,
    max_pressure_milli_bar: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, MEMBRANE_KINDS, "kind")
    require_positive(element_count, "element_count")
    require_positive(area_milli_m2, "area")
    per_element = area_milli_m2 / element_count
    if not 1000 <= per_element <= 100_000:
        raise errors.ValidationError(
            "membrane area per element must be between 1 and 100 m2",
            code="area_per_element_out_of_range",
        )
    day = parse_day(installed_on, "installed_on").isoformat()
    if not 1 <= design_life_months <= 240:
        raise errors.ValidationError(
            "design_life_months must be between 1 and 240",
            code="design_life_out_of_range",
        )
    require_positive(max_pressure_milli_bar, "max_pressure")
    note = validate.optional_text(note, "note")
    with store.transaction():
        train = require_live_train(store, train_code)
        if max_pressure_milli_bar > int(train["max_pressure_milli_bar"]):
            raise errors.ValidationError(
                f"membrane pressure rating exceeds train {train_code}" " pressure rating",
                code="membrane_pressure_exceeds_train",
            )
        return entity.create_row(
            store,
            actor,
            table="des_membranes",
            label="membrane set",
            values={
                "code": code,
                "train_id": train["id"],
                "kind": kind,
                "element_count": element_count,
                "area_milli_m2": area_milli_m2,
                "installed_on": day,
                "design_life_months": design_life_months,
                "max_pressure_milli_bar": max_pressure_milli_bar,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="desmembrane.add",
            entity="des_membrane",
            detail=f"{kind} on {train_code}",
            present_row=lambda s, c: get_membrane(s, c),
        )


def _membrane_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and row["train_status"] != "active":
            raise errors.ConflictError(
                f"desalination train {row['train_code']} is"
                f" {row['train_status']}; membrane set {code} activates"
                " only on an active train",
                code="train_not_active",
            )
        if target == "retired":
            found = store.fetch_one(
                "SELECT code FROM des_cleanings WHERE membrane_id = ?"
                " AND status IN ('planned','in_progress')"
                " ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if found is not None:
                raise errors.ConflictError(
                    f"membrane set {code} still has open cleaning" f" {found['code']}",
                    code="membrane_cleanings_open",
                )

    return guard


set_membrane_status = entity.status_setter(
    GEAR_STATUSES,
    table="des_membranes",
    label="membrane set",
    lookup=membrane_row,
    transitions=GEAR_TRANSITIONS,
    audit_action="desmembrane.status",
    entity="des_membrane",
    get_one=get_membrane,
    guard_factory=_membrane_guard,
)
