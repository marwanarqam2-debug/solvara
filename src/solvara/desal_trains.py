"""RO trains, membrane sets and membrane cleanings.

Live train capacity may not exceed the plant design capacity and a
train activates only on an active plant. A membrane set's pressure
rating may not exceed its train's, its replacement date derives
from installation plus design life, and it activates only on an
active train. Cleanings move planned to completed second-person
with the measured flux recovery recorded, never assumed.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, validate
from solvara.desal_plants import GEAR_STATUSES, GEAR_TRANSITIONS, require_live_plant
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import add_months, day_or_today, parse_day
from solvara.units import require_positive

TRAIN_KINDS = ("ro", "nf", "med", "msf", "edr")
MEMBRANE_KINDS = ("spiral_wound", "hollow_fiber", "plate_frame", "tubular")
CLEANING_KINDS = ("cip", "backwash", "chemical", "flush")
CLEANING_STATUSES = ("planned", "in_progress", "completed", "cancelled")
CLEANING_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("in_progress", "cancelled"),
    "in_progress": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}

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

_CLEANING_SELECT = (
    "SELECT des_cleanings.*, des_membranes.code AS membrane_code,"
    " des_membranes.installed_on AS installed_on,"
    " des_trains.code AS train_code FROM des_cleanings"
    " JOIN des_membranes ON des_membranes.id = des_cleanings.membrane_id"
    " JOIN des_trains ON des_trains.id = des_membranes.train_id"
)
_CLEANING_SPEC: entity.Spec = (
    "code",
    ("membrane", "membrane_code"),
    ("train", "train_code"),
    "kind",
    "planned_on",
    "chemical",
    "flux_recovery_bp",
    entity.bp_field("flux_recovery_percent", "flux_recovery_bp", optional=True),
    "status",
    "created_by",
    "completed_by",
    "completed_on",
    *entity.SPEC_TAIL,
)
cleaning_row = entity.row_lookup(_CLEANING_SELECT, "des_cleanings", "membrane cleaning")
get_cleaning = entity.presenter(cleaning_row, _CLEANING_SPEC)
list_cleanings = entity.lister(
    "list_cleanings",
    _CLEANING_SELECT,
    _CLEANING_SPEC,
    "des_cleanings.planned_on, des_cleanings.code",
    (
        ("membrane_code", "des_membranes.code", validate.optional_code),
        ("train_code", "des_trains.code", validate.optional_code),
        (
            "status",
            "des_cleanings.status",
            validate.choice_filter(CLEANING_STATUSES, "status"),
        ),
        ("kind", "des_cleanings.kind", validate.choice_filter(CLEANING_KINDS, "kind")),
    ),
)


def add_cleaning(
    store: Store,
    actor: str,
    *,
    code: str,
    membrane_code: str,
    kind: str,
    planned_on: str,
    chemical: str = "",
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, CLEANING_KINDS, "kind")
    day = parse_day(planned_on, "planned_on").isoformat()
    chemical = validate.optional_text(chemical, "chemical", max_len=120)
    if kind in ("cip", "chemical") and not chemical:
        raise errors.ValidationError(
            f"{kind} cleaning needs the chemical named",
            code="chemical_required",
        )
    if kind in ("backwash", "flush") and chemical:
        raise errors.ValidationError(
            f"{kind} cleaning takes no chemical",
            code="chemical_not_applicable",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        membrane = require_live_membrane(store, membrane_code)
        if day < str(membrane["installed_on"]):
            raise errors.ValidationError(
                f"planned_on {day} precedes membrane installation" f" {membrane['installed_on']}",
                code="cleaning_before_installation",
            )
        return entity.create_row(
            store,
            actor,
            table="des_cleanings",
            label="membrane cleaning",
            values={
                "code": code,
                "membrane_id": membrane["id"],
                "kind": kind,
                "planned_on": day,
                "chemical": chemical,
                "flux_recovery_bp": None,
                "status": "planned",
                "created_by": actor,
                "completed_by": None,
                "completed_on": None,
                "note": note,
            },
            audit_action="desclean.add",
            entity="des_cleaning",
            detail=f"{kind} on {membrane_code} at {day}",
            lookup=cleaning_row,
            spec=_CLEANING_SPEC,
        )


def set_cleaning_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    flux_recovery_bp: int | None = None,
) -> Payload:
    target = validate.require_choice(status, CLEANING_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = cleaning_row(store, code)
        entity.check_transition(
            "membrane cleaning", code, str(row["status"]), target, CLEANING_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "completed":
            entity.second_person(
                row,
                "created_by",
                actor,
                "membrane cleaning",
                code,
                "planned",
                "complete it",
            )
            if flux_recovery_bp is None or not 0 <= flux_recovery_bp <= 10000:
                raise errors.ValidationError(
                    "completing a cleaning needs flux_recovery" " between 0% and 100%",
                    code="flux_recovery_required",
                )
            if day < str(row["planned_on"]):
                raise errors.ValidationError(
                    f"completed_on {day} precedes planned_on" f" {row['planned_on']}",
                    code="completed_before_planned",
                )
            extra = {
                "completed_by": actor,
                "completed_on": day,
                "flux_recovery_bp": flux_recovery_bp,
            }
        elif flux_recovery_bp is not None:
            raise errors.ValidationError(
                "flux_recovery is recorded only on completion",
                code="flux_recovery_not_applicable",
            )
        entity.apply_status_change(
            store,
            actor,
            table="des_cleanings",
            label="membrane cleaning",
            row=row,
            target=target,
            transitions=CLEANING_TRANSITIONS,
            audit_action="desclean.status",
            entity="des_cleaning",
            extra=extra,
        )
        return get_cleaning(store, code)
