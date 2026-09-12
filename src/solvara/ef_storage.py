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

from __future__ import annotations  # noqa: I001

from collections.abc import Callable

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import require_positive

from solvara.ef_storage_records import (
    TANK_KINDS as TANK_KINDS,
    TANK_STATUSES as TANK_STATUSES,
    TANK_TRANSITIONS as TANK_TRANSITIONS,
    MOVE_KINDS as MOVE_KINDS,
    MOVE_STATUSES as MOVE_STATUSES,
    MOVE_TRANSITIONS as MOVE_TRANSITIONS,
    PROMISED_SHIPMENT_STATUSES as PROMISED_SHIPMENT_STATUSES,
    _TANK_SELECT as _TANK_SELECT,
    _TANK_SPEC as _TANK_SPEC,
    tank_row as tank_row,
    require_active_tank as require_active_tank,
    _MOVE_SELECT as _MOVE_SELECT,
    _MOVE_SPEC as _MOVE_SPEC,
    move_row as move_row,
    promised_tonnes as promised_tonnes,
    available_tonnes as available_tonnes,
    present_tank as present_tank,
    get_tank as get_tank,
    list_tanks as list_tanks,
    add_tank as add_tank,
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
        blockers = (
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
        )
        entity.require_no_blockers(store, row, "storage tank", blockers)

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
