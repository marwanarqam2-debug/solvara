"""Product storage tanks and their fill/draw movements.

A tank holds one plant's product — refrigerated or pressurised
ammonia, cryogenic or ambient e-fuels — with a capacity and an
unusable heel that can never be drawn. Inventory moves only
through second-person verified fill and draw movements, or a
shipment loading draw, in the same transaction as the status
change: an overfill past capacity or a draw below the heel is
refused whole, never clamped to the tank bounds. Presentation
derives fill share, available tonnes above the heel, headroom,
and the tonnes already promised to open shipments, so offtake
planning reads the same numbers the guards enforce.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import ef_plants, entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive

TANK_KINDS = ("refrigerated", "pressurised", "cryogenic", "ambient")
TANK_STATUSES = ("planned", "active", "maintenance", "retired")
TANK_TRANSITIONS = entity.PLANNED_ACTIVE_LIFECYCLE
MOVE_KINDS = ("fill", "draw")
MOVE_STATUSES = ("recorded", "verified", "void")
MOVE_TRANSITIONS = entity.RECORDED_VERIFIED_LIFECYCLE
# Shipment states that promise tonnes against tank availability.
PROMISED_SHIPMENT_STATUSES = ("planned", "loading")

_TANK_SELECT = (
    "SELECT ef_tanks.*, ef_plants.code AS plant_code,"
    " ef_plants.product AS product, sites.code AS site_code FROM ef_tanks"
    " JOIN ef_plants ON ef_plants.id = ef_tanks.plant_id"
    " JOIN sites ON sites.id = ef_plants.site_id"
)
_TANK_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    ("site", "site_code"),
    "product",
    "name",
    "kind",
    "capacity_tonnes",
    "heel_tonnes",
    "inventory_tonnes",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
tank_row = entity.row_lookup(_TANK_SELECT, "ef_tanks", "storage tank")

require_active_tank = entity.status_guard(
    tank_row,
    "storage tank",
    forbidden={"retired": ("tank_retired", "is retired")},
    required=("active", "tank_not_active", "; inventory moves need an active tank"),
)

_MOVE_SELECT = (
    "SELECT ef_tank_moves.*, ef_tanks.code AS tank_code,"
    " ef_plants.code AS plant_code FROM ef_tank_moves"
    " JOIN ef_tanks ON ef_tanks.id = ef_tank_moves.tank_id"
    " JOIN ef_plants ON ef_plants.id = ef_tanks.plant_id"
)
_MOVE_SPEC: entity.Spec = (
    "code",
    ("tank", "tank_code"),
    ("plant", "plant_code"),
    "kind",
    "quantity_tonnes",
    "occurred_on",
    "status",
    "verified_by",
    "verified_on",
    "created_by",
    *entity.SPEC_TAIL,
)
move_row = entity.row_lookup(_MOVE_SELECT, "ef_tank_moves", "tank movement")


def promised_tonnes(store: Store, tank_id: int) -> int:
    """Tonnes promised to planned or loading shipments from a tank."""
    row = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(quantity_tonnes), 0) AS tonnes"
            " FROM ef_shipments WHERE tank_id = ? AND status IN"
            " ('planned','loading')",
            (tank_id,),
        )
    )
    return int(row["tonnes"])


def available_tonnes(row: Row) -> int:
    """Inventory above the heel; negative while below the heel."""
    return int(row["inventory_tonnes"]) - int(row["heel_tonnes"])


def present_tank(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _TANK_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM ef_tank_moves WHERE tank_id = ?"
            "   AND status = 'recorded') AS recorded_moves,"
            " (SELECT COALESCE(SUM(quantity_tonnes), 0) FROM ef_tank_moves"
            "   WHERE tank_id = ? AND status = 'verified'"
            "   AND kind = 'fill') AS filled_tonnes,"
            " (SELECT COALESCE(SUM(quantity_tonnes), 0) FROM ef_tank_moves"
            "   WHERE tank_id = ? AND status = 'verified'"
            "   AND kind = 'draw') AS drawn_tonnes",
            (row["id"],) * 3,
        )
    )
    presented.update(entity.int_totals(totals, "recorded_moves", "filled_tonnes", "drawn_tonnes"))
    inventory = int(row["inventory_tonnes"])
    presented["fill_bp"] = ratio_bp(inventory, int(row["capacity_tonnes"]))
    presented["available_tonnes"] = available_tonnes(row)
    presented["below_heel"] = inventory < int(row["heel_tonnes"])
    presented["headroom_tonnes"] = int(row["capacity_tonnes"]) - inventory
    presented["promised_tonnes"] = promised_tonnes(store, int(row["id"]))
    presented["unpromised_tonnes"] = presented["available_tonnes"] - presented["promised_tonnes"]
    return presented


get_tank = entity.derived_presenter(tank_row, present_tank)
list_tanks = entity.presenting_lister(
    "list_tanks",
    _TANK_SELECT,
    _TANK_SPEC,
    "ef_plants.code, ef_tanks.code",
    (
        ("plant_code", "ef_plants.code", validate.optional_code),
        ("kind", "ef_tanks.kind", validate.choice_filter(TANK_KINDS, "kind")),
        ("status", "ef_tanks.status", validate.choice_filter(TANK_STATUSES, "status")),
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
    capacity_tonnes: int,
    heel_tonnes: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    kind = validate.require_choice(kind, TANK_KINDS, "kind")
    require_positive(capacity_tonnes, "capacity_tonnes")
    require_non_negative(heel_tonnes, "heel_tonnes")
    if heel_tonnes >= capacity_tonnes:
        raise errors.ValidationError(
            f"heel {heel_tonnes} t must be below capacity {capacity_tonnes} t",
            code="heel_not_below_capacity",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = ef_plants.plant_row(store, plant_code)
        if plant["status"] == "retired":
            raise errors.ConflictError(
                f"e-fuel plant {plant_code} is retired", code="plant_retired"
            )
        return entity.create_row(
            store,
            actor,
            table="ef_tanks",
            label="storage tank",
            values={
                "code": code,
                "plant_id": plant["id"],
                "name": name,
                "kind": kind,
                "capacity_tonnes": capacity_tonnes,
                "heel_tonnes": heel_tonnes,
                "inventory_tonnes": 0,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="eftank.add",
            entity="ef_tank",
            detail=f"{kind} tank {name} at {plant_code}",
            present_row=lambda s, c: get_tank(s, c),
        )


def _tank_status_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target != "retired":
            return
        if int(row["inventory_tonnes"]) > int(row["heel_tonnes"]):
            raise errors.ConflictError(
                f"storage tank {code} still holds" f" {row['inventory_tonnes']} t above its heel",
                code="tank_not_empty",
            )
        for sql, label, error in (
            (
                "SELECT code FROM ef_tank_moves WHERE tank_id = ?"
                " AND status = 'recorded' ORDER BY code LIMIT 1",
                "recorded tank movement",
                "tank_moves_recorded",
            ),
            (
                "SELECT code FROM ef_shipments WHERE tank_id = ?"
                " AND status IN ('planned','loading')"
                " ORDER BY code LIMIT 1",
                "open shipment",
                "tank_shipments_open",
            ),
        ):
            found = store.fetch_one(sql, (row["id"],))
            if found is not None:
                raise errors.ConflictError(
                    f"storage tank {code} still has {label} {found['code']}",
                    code=error,
                )

    return guard


set_tank_status = entity.status_setter(
    TANK_STATUSES,
    table="ef_tanks",
    label="storage tank",
    lookup=tank_row,
    transitions=TANK_TRANSITIONS,
    audit_action="eftank.status",
    entity="ef_tank",
    get_one=get_tank,
    guard_factory=_tank_status_guard,
)

get_move = entity.presenter(move_row, _MOVE_SPEC)
list_moves = entity.lister(
    "list_moves",
    _MOVE_SELECT,
    _MOVE_SPEC,
    "ef_tank_moves.occurred_on, ef_tank_moves.code",
    (
        ("tank_code", "ef_tanks.code", validate.optional_code),
        ("kind", "ef_tank_moves.kind", validate.choice_filter(MOVE_KINDS, "kind")),
        (
            "status",
            "ef_tank_moves.status",
            validate.choice_filter(MOVE_STATUSES, "status"),
        ),
    ),
)


def add_move(
    store: Store,
    actor: str,
    *,
    code: str,
    tank_code: str,
    kind: str,
    quantity_tonnes: int,
    occurred_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, MOVE_KINDS, "kind")
    require_positive(quantity_tonnes, "quantity_tonnes")
    occurred = parse_day(occurred_on, "occurred_on")
    note = validate.optional_text(note, "note")
    with store.transaction():
        tank = require_active_tank(store, tank_code)
        if quantity_tonnes > int(tank["capacity_tonnes"]):
            raise errors.ValidationError(
                f"{kind} of {quantity_tonnes} t exceeds tank {tank_code}"
                f" capacity {tank['capacity_tonnes']} t",
                code="move_over_capacity",
            )
        return entity.create_row(
            store,
            actor,
            table="ef_tank_moves",
            label="tank movement",
            values={
                "code": code,
                "tank_id": tank["id"],
                "kind": kind,
                "quantity_tonnes": quantity_tonnes,
                "occurred_on": occurred.isoformat(),
                "status": "recorded",
                "verified_by": None,
                "verified_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="eftankmove.add",
            entity="ef_tank_move",
            detail=f"{kind} {quantity_tonnes} t at {tank_code}",
            present_row=lambda s, c: get_move(s, c),
        )


def _apply_move(store: Store, tank: Row, kind: str, quantity: int) -> None:
    """Move inventory exactly, refusing overfill and below-heel draws."""
    inventory = int(tank["inventory_tonnes"])
    if kind == "fill" and inventory + quantity > int(tank["capacity_tonnes"]):
        raise errors.ConflictError(
            f"fill of {quantity} t would overfill tank {tank['code']}"
            f" ({inventory} of {tank['capacity_tonnes']} t stored)",
            code="tank_overfill",
        )
    if kind == "draw" and inventory - quantity < int(tank["heel_tonnes"]):
        raise errors.ConflictError(
            f"draw of {quantity} t would take tank {tank['code']} below"
            f" its {tank['heel_tonnes']} t heel ({inventory} t stored)",
            code="tank_below_heel",
        )
    delta = quantity if kind == "fill" else -quantity
    store.execute(
        "UPDATE ef_tanks SET inventory_tonnes = inventory_tonnes + ?" " WHERE id = ?",
        (delta, tank["id"]),
    )


def set_move_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """recorded -> verified (second person, moves inventory) / void."""
    target = validate.require_choice(status, MOVE_STATUSES, "status")
    day = day_or_today(on)
    with store.transaction():
        row = move_row(store, code)
        entity.check_transition("tank movement", code, str(row["status"]), target, MOVE_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row, "created_by", actor, "tank movement", code, "recorded", "verify it"
            )
            if day < str(row["occurred_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes occurred_on {row['occurred_on']}",
                    code="verified_before_occurred",
                )
            tank = require_active_tank(store, str(row["tank_code"]))
            _apply_move(store, tank, str(row["kind"]), int(row["quantity_tonnes"]))
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ef_tank_moves",
            label="tank movement",
            row=row,
            target=target,
            transitions=MOVE_TRANSITIONS,
            audit_action="eftankmove.status",
            entity="ef_tank_move",
            extra=extra,
        )
        return get_move(store, code)


def record_shipment_draw(
    store: Store,
    actor: str,
    *,
    tank: Row,
    quantity_tonnes: int,
    on: str,
    shipment_code: str,
    shipment_id: int,
) -> None:
    """Draw a loaded shipment out of its tank, audited as a movement.

    The draw is born verified by the loading actor: the shipment
    lifecycle, safety case and carbon snapshot were already gated
    by the caller, and the heel bound is enforced here exactly as
    for a manual draw.
    """
    _apply_move(store, tank, "draw", quantity_tonnes)
    entity.insert_coded_row(
        store,
        actor,
        table="ef_tank_moves",
        values={
            "code": f"EFDRW-{shipment_id}",
            "tank_id": tank["id"],
            "kind": "draw",
            "quantity_tonnes": quantity_tonnes,
            "occurred_on": on,
            "status": "verified",
            "verified_by": actor,
            "verified_on": on,
            "created_by": actor,
            "note": f"shipment {shipment_code} loading draw",
        },
        audit_action="eftankmove.add",
        entity="ef_tank_move",
        detail=f"draw {quantity_tonnes} t at {tank['code']}" f" for shipment {shipment_code}",
    )
