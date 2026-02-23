"""Water storage tanks and moves, split from desal_water.

Tank levels change only when a fill/draw move confirms
second-person in the same transaction, refused whole past
capacity or below empty; a tank retires only empty with no
draft moves outstanding.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, validate
from solvara.desal_plants import GEAR_STATUSES, GEAR_TRANSITIONS, require_live_plant
from solvara.entity_lifecycle import CONFIRMED_VOID_LIFECYCLE, CONFIRMED_VOID_STATUSES
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp, require_positive

TANK_KINDS = ("product", "permeate", "feed", "brine")
MOVE_KINDS = ("fill", "draw")
MOVE_STATUSES = CONFIRMED_VOID_STATUSES
MOVE_TRANSITIONS = CONFIRMED_VOID_LIFECYCLE

_TANK_SELECT = (
    "SELECT des_tanks.*, des_plants.code AS plant_code,"
    " des_plants.status AS plant_status FROM des_tanks"
    " JOIN des_plants ON des_plants.id = des_tanks.plant_id"
)
_TANK_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    "name",
    "kind",
    "capacity_milli_m3",
    entity.milli_field("capacity_m3", "capacity_milli_m3"),
    "level_milli_m3",
    entity.milli_field("level_m3", "level_milli_m3"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
tank_row = entity.row_lookup(_TANK_SELECT, "des_tanks", "storage tank")
require_live_tank = entity.status_guard(
    tank_row,
    "storage tank",
    forbidden={"retired": ("tank_retired", "is retired")},
)


def present_tank(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _TANK_SPEC)
    presented["fill_bp"] = ratio_bp(int(row["level_milli_m3"]), int(row["capacity_milli_m3"]))
    presented["headroom_milli_m3"] = int(row["capacity_milli_m3"]) - int(row["level_milli_m3"])
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM des_tank_moves WHERE tank_id = ?"
            "   AND status = 'draft') AS draft_moves,"
            " (SELECT COUNT(*) FROM des_tank_moves WHERE tank_id = ?"
            "   AND status = 'confirmed') AS confirmed_moves",
            (row["id"],) * 2,
        )
    )
    presented.update(entity.int_totals(totals, "draft_moves", "confirmed_moves"))
    return presented


get_tank = entity.derived_presenter(tank_row, present_tank)
list_tanks = entity.presenting_lister(
    "list_tanks",
    _TANK_SELECT,
    _TANK_SPEC,
    "des_tanks.code",
    (
        ("plant_code", "des_plants.code", validate.optional_code),
        ("status", "des_tanks.status", validate.choice_filter(GEAR_STATUSES, "status")),
        ("kind", "des_tanks.kind", validate.choice_filter(TANK_KINDS, "kind")),
    ),
    get_tank,
)


def add_tank(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    name: str,
    kind: str,
    capacity_milli_m3: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    kind = validate.require_choice(kind, TANK_KINDS, "kind")
    require_positive(capacity_milli_m3, "capacity")
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = require_live_plant(store, plant_code)
        return entity.create_row(
            store,
            actor,
            table="des_tanks",
            label="storage tank",
            values={
                "code": code,
                "plant_id": plant["id"],
                "name": name,
                "kind": kind,
                "capacity_milli_m3": capacity_milli_m3,
                "level_milli_m3": 0,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="destank.add",
            entity="des_tank",
            detail=f"{name} on {plant_code}",
            present_row=lambda s, c: get_tank(s, c),
        )


def _tank_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and row["plant_status"] != "active":
            raise errors.ConflictError(
                f"desalination plant {row['plant_code']} is"
                f" {row['plant_status']}; tank {code} activates only"
                " on an active plant",
                code="plant_not_active",
            )
        if target == "retired" and int(row["level_milli_m3"]) > 0:
            raise errors.ConflictError(
                f"storage tank {code} still holds" f" {row['level_milli_m3']} milli-m3",
                code="tank_not_empty",
            )
        if target == "retired":
            found = store.fetch_one(
                "SELECT code FROM des_tank_moves WHERE tank_id = ?"
                " AND status = 'draft' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if found is not None:
                raise errors.ConflictError(
                    f"storage tank {code} still has draft move {found['code']}",
                    code="tank_moves_draft",
                )

    return guard


set_tank_status = entity.status_setter(
    GEAR_STATUSES,
    table="des_tanks",
    label="storage tank",
    lookup=tank_row,
    transitions=GEAR_TRANSITIONS,
    audit_action="destank.status",
    entity="des_tank",
    get_one=get_tank,
    guard_factory=_tank_guard,
)

_MOVE_SELECT = (
    "SELECT des_tank_moves.*, des_tanks.code AS tank_code,"
    " des_tanks.level_milli_m3 AS tank_level_milli_m3,"
    " des_tanks.capacity_milli_m3 AS tank_capacity_milli_m3,"
    " des_plants.code AS plant_code FROM des_tank_moves"
    " JOIN des_tanks ON des_tanks.id = des_tank_moves.tank_id"
    " JOIN des_plants ON des_plants.id = des_tanks.plant_id"
)
_MOVE_SPEC: entity.Spec = (
    "code",
    ("tank", "tank_code"),
    ("plant", "plant_code"),
    "kind",
    "quantity_milli_m3",
    entity.milli_field("quantity_m3", "quantity_milli_m3"),
    "occurred_on",
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
move_row = entity.row_lookup(_MOVE_SELECT, "des_tank_moves", "tank move")
get_move = entity.presenter(move_row, _MOVE_SPEC)
list_moves = entity.lister(
    "list_moves",
    _MOVE_SELECT,
    _MOVE_SPEC,
    "des_tank_moves.occurred_on, des_tank_moves.code",
    (
        ("tank_code", "des_tanks.code", validate.optional_code),
        ("plant_code", "des_plants.code", validate.optional_code),
        ("status", "des_tank_moves.status", validate.choice_filter(MOVE_STATUSES, "status")),
        ("kind", "des_tank_moves.kind", validate.choice_filter(MOVE_KINDS, "kind")),
    ),
)


def add_move(
    store: Store,
    actor: str,
    *,
    code: str,
    tank_code: str,
    kind: str,
    quantity_milli_m3: int,
    occurred_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, MOVE_KINDS, "kind")
    require_positive(quantity_milli_m3, "quantity")
    day = parse_day(occurred_on, "occurred_on").isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        tank = require_live_tank(store, tank_code)
        return entity.create_row(
            store,
            actor,
            table="des_tank_moves",
            label="tank move",
            values={
                "code": code,
                "tank_id": tank["id"],
                "kind": kind,
                "quantity_milli_m3": quantity_milli_m3,
                "occurred_on": day,
                "status": "draft",
                "created_by": actor,
                "confirmed_by": None,
                "confirmed_on": None,
                "note": note,
            },
            audit_action="destankmove.add",
            entity="des_tank_move",
            detail=f"{kind} {quantity_milli_m3} milli-m3 on {tank_code}",
            lookup=move_row,
            spec=_MOVE_SPEC,
        )


def set_move_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, MOVE_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = move_row(store, code)
        entity.check_transition("tank move", code, str(row["status"]), target, MOVE_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "confirmed":
            entity.second_person(
                row,
                "created_by",
                actor,
                "tank move",
                code,
                "recorded",
                "confirm it",
            )
            if day < str(row["occurred_on"]):
                raise errors.ValidationError(
                    f"confirmed_on {day} precedes occurred_on" f" {row['occurred_on']}",
                    code="confirmed_before_occurred",
                )
            level = int(row["tank_level_milli_m3"])
            quantity = int(row["quantity_milli_m3"])
            new_level = level + quantity if row["kind"] == "fill" else level - quantity
            if new_level > int(row["tank_capacity_milli_m3"]):
                raise errors.ConflictError(
                    f"tank {row['tank_code']} would hold {new_level}"
                    f" milli-m3 past capacity"
                    f" {row['tank_capacity_milli_m3']} milli-m3",
                    code="tank_overfill",
                )
            if new_level < 0:
                raise errors.ConflictError(
                    f"tank {row['tank_code']} holds only {level} milli-m3;"
                    f" draw of {quantity} milli-m3 refused whole",
                    code="tank_underflow",
                )
            store.execute(
                "UPDATE des_tanks SET level_milli_m3 = ? WHERE id = ?",
                (new_level, row["tank_id"]),
            )
            extra = {"confirmed_by": actor, "confirmed_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="des_tank_moves",
            label="tank move",
            row=row,
            target=target,
            transitions=MOVE_TRANSITIONS,
            audit_action="destankmove.status",
            entity="des_tank_move",
            extra=extra,
        )
        return get_move(store, code)
