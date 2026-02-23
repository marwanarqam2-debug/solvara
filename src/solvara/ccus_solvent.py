"""CCUS solvent and sorbent stocks and moves.

Split from ccus_capture at the solvent seam: stocks hang off a
capture unit and their on-hand grams move only through
second-person confirmed receipt/consume/reclaim/dispose moves,
with overfill and underflow refused whole. Re-exported from
ccus_capture so existing imports are unchanged.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import ccus_capture, entity, errors, validate
from solvara.entity_lifecycle import CONFIRMED_VOID_STATUSES, PLANNED_TRANSITIONS
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import mass_value_cents, ratio_bp, require_non_negative, require_positive

SOLVENT_KINDS = (
    "amine_solvent",
    "solid_sorbent",
    "activated_carbon",
    "membrane_module",
    "catalyst",
)
MOVE_KINDS = ("receipt", "consume", "reclaim", "dispose")
MOVE_STATUSES = CONFIRMED_VOID_STATUSES
MOVE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("confirmed", "void"),
    "confirmed": (),
    "void": (),
}
_INBOUND_MOVES = ("receipt", "reclaim")


_STOCK_SELECT = (
    "SELECT ccus_solvent_stocks.*, ccus_capture_units.code AS unit_code,"
    " ccus_capture_units.status AS unit_status FROM ccus_solvent_stocks"
    " JOIN ccus_capture_units ON ccus_capture_units.id = ccus_solvent_stocks.unit_id"
)
_STOCK_SPEC: entity.Spec = (
    "code",
    ("unit", "unit_code"),
    "name",
    "kind",
    "capacity_grams",
    entity.tonnes_field("capacity_tonnes", "capacity_grams"),
    "on_hand_grams",
    entity.tonnes_field("on_hand_tonnes", "on_hand_grams"),
    "reorder_grams",
    entity.tonnes_field("reorder_tonnes", "reorder_grams"),
    "cost_cents_per_tonne",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
stock_row = entity.row_lookup(_STOCK_SELECT, "ccus_solvent_stocks", "solvent stock")
require_active_stock = entity.status_guard(
    stock_row,
    "solvent stock",
    forbidden={"retired": ("solvent_stock_retired", "is retired")},
    required=("active", "solvent_stock_not_active", "; stock moves need an active stock"),
)


def present_stock(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _STOCK_SPEC)
    presented["fill_bp"] = ratio_bp(int(row["on_hand_grams"]), int(row["capacity_grams"]))
    presented["below_reorder"] = int(row["on_hand_grams"]) <= int(row["reorder_grams"])
    presented["value_cents"] = mass_value_cents(
        int(row["on_hand_grams"]), int(row["cost_cents_per_tonne"])
    )
    return presented


get_stock = entity.derived_presenter(stock_row, present_stock)
list_stocks = entity.presenting_lister(
    "list_stocks",
    _STOCK_SELECT,
    _STOCK_SPEC,
    "ccus_solvent_stocks.code",
    (
        ("unit_code", "ccus_capture_units.code", validate.optional_code),
        (
            "status",
            "ccus_solvent_stocks.status",
            validate.choice_filter(entity.PLANNED_STATUSES, "status"),
        ),
        ("kind", "ccus_solvent_stocks.kind", validate.choice_filter(SOLVENT_KINDS, "kind")),
    ),
    get_stock,
)


def add_stock(
    store: Store,
    actor: str,
    *,
    code: str,
    unit_code: str,
    name: str,
    kind: str,
    capacity_grams: int,
    reorder_grams: int,
    cost_cents_per_tonne: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    kind = validate.require_choice(kind, SOLVENT_KINDS, "kind")
    require_positive(capacity_grams, "capacity")
    require_non_negative(reorder_grams, "reorder")
    if reorder_grams > capacity_grams:
        raise errors.ValidationError(
            "reorder point exceeds stock capacity", code="reorder_exceeds_capacity"
        )
    require_non_negative(cost_cents_per_tonne, "cost")
    note = validate.optional_text(note, "note")
    with store.transaction():
        unit = ccus_capture.require_live_unit(store, unit_code)
        return entity.create_row(
            store,
            actor,
            table="ccus_solvent_stocks",
            label="solvent stock",
            values={
                "code": code,
                "unit_id": unit["id"],
                "name": name,
                "kind": kind,
                "capacity_grams": capacity_grams,
                "on_hand_grams": 0,
                "reorder_grams": reorder_grams,
                "cost_cents_per_tonne": cost_cents_per_tonne,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="ccussolvent.add",
            entity="ccus_solvent_stock",
            detail=f"{kind} stock at {unit_code}",
            present_row=lambda s, c: get_stock(s, c),
        )


def _stock_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and row["unit_status"] == "retired":
            raise errors.ConflictError(
                f"capture unit {row['unit_code']} is retired", code="capture_unit_retired"
            )
        if target == "retired":
            if int(row["on_hand_grams"]) > 0:
                raise errors.ConflictError(
                    f"solvent stock {code} still holds {row['on_hand_grams']} g",
                    code="solvent_stock_not_empty",
                )
            found = store.fetch_one(
                "SELECT code FROM ccus_solvent_moves WHERE stock_id = ?"
                " AND status = 'draft' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if found is not None:
                raise errors.ConflictError(
                    f"solvent stock {code} still has draft move {found['code']}",
                    code="solvent_stock_moves_draft",
                )

    return guard


set_stock_status = entity.status_setter(
    entity.PLANNED_STATUSES,
    table="ccus_solvent_stocks",
    label="solvent stock",
    lookup=stock_row,
    transitions=PLANNED_TRANSITIONS,
    audit_action="ccussolvent.status",
    entity="ccus_solvent_stock",
    get_one=get_stock,
    guard_factory=_stock_guard,
)

_MOVE_SELECT = (
    "SELECT ccus_solvent_moves.*, ccus_solvent_stocks.code AS stock_code,"
    " ccus_capture_units.code AS unit_code FROM ccus_solvent_moves"
    " JOIN ccus_solvent_stocks ON ccus_solvent_stocks.id = ccus_solvent_moves.stock_id"
    " JOIN ccus_capture_units ON ccus_capture_units.id = ccus_solvent_stocks.unit_id"
)
_MOVE_SPEC: entity.Spec = (
    "code",
    ("stock", "stock_code"),
    ("unit", "unit_code"),
    "kind",
    "quantity_grams",
    entity.tonnes_field("quantity_tonnes", "quantity_grams"),
    "occurred_on",
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
move_row = entity.row_lookup(_MOVE_SELECT, "ccus_solvent_moves", "solvent move")
get_move = entity.presenter(move_row, _MOVE_SPEC)
list_moves = entity.lister(
    "list_moves",
    _MOVE_SELECT,
    _MOVE_SPEC,
    "ccus_solvent_moves.occurred_on, ccus_solvent_moves.code",
    (
        ("stock_code", "ccus_solvent_stocks.code", validate.optional_code),
        ("unit_code", "ccus_capture_units.code", validate.optional_code),
        ("status", "ccus_solvent_moves.status", validate.choice_filter(MOVE_STATUSES, "status")),
        ("kind", "ccus_solvent_moves.kind", validate.choice_filter(MOVE_KINDS, "kind")),
    ),
)


def add_move(
    store: Store,
    actor: str,
    *,
    code: str,
    stock_code: str,
    kind: str,
    quantity_grams: int,
    occurred_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, MOVE_KINDS, "kind")
    require_positive(quantity_grams, "quantity")
    day = parse_day(occurred_on, "occurred_on").isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        stock = require_active_stock(store, stock_code)
        if quantity_grams > int(stock["capacity_grams"]):
            raise errors.ValidationError(
                f"{kind} of {quantity_grams} g exceeds stock {stock_code}"
                f" capacity {stock['capacity_grams']} g",
                code="move_exceeds_capacity",
            )
        return entity.create_row(
            store,
            actor,
            table="ccus_solvent_moves",
            label="solvent move",
            values={
                "code": code,
                "stock_id": stock["id"],
                "kind": kind,
                "quantity_grams": quantity_grams,
                "occurred_on": day,
                "status": "draft",
                "created_by": actor,
                "confirmed_by": None,
                "confirmed_on": None,
                "note": note,
            },
            audit_action="ccussolventmove.add",
            entity="ccus_solvent_move",
            detail=f"{kind} {quantity_grams} g at {stock_code}",
            present_row=lambda s, c: get_move(s, c),
        )


def set_move_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> confirmed (second person, moves stock) / void."""
    target = validate.require_choice(status, MOVE_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = move_row(store, code)
        entity.check_transition("solvent move", code, str(row["status"]), target, MOVE_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "confirmed":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"solvent move {code} was recorded by {actor};" " a second person must confirm it",
            )
            if day < str(row["occurred_on"]):
                raise errors.ValidationError(
                    f"confirmed_on {day} precedes occurred_on {row['occurred_on']}",
                    code="confirmed_before_occurred",
                )
            stock = require_active_stock(store, str(row["stock_code"]))
            on_hand, quantity = int(stock["on_hand_grams"]), int(row["quantity_grams"])
            if row["kind"] in _INBOUND_MOVES and on_hand + quantity > int(stock["capacity_grams"]):
                raise errors.ConflictError(
                    f"{row['kind']} of {quantity} g would overfill stock"
                    f" {row['stock_code']} ({on_hand} of {stock['capacity_grams']} g held)",
                    code="solvent_stock_overfill",
                )
            if row["kind"] not in _INBOUND_MOVES and quantity > on_hand:
                raise errors.ConflictError(
                    f"{row['kind']} of {quantity} g exceeds stock"
                    f" {row['stock_code']} on hand {on_hand} g",
                    code="solvent_stock_underflow",
                )
            delta = quantity if row["kind"] in _INBOUND_MOVES else -quantity
            store.execute(
                "UPDATE ccus_solvent_stocks SET on_hand_grams = on_hand_grams + ?" " WHERE id = ?",
                (delta, stock["id"]),
            )
            extra = {"confirmed_by": actor, "confirmed_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ccus_solvent_moves",
            label="solvent move",
            row=row,
            target=target,
            transitions=MOVE_TRANSITIONS,
            audit_action="ccussolventmove.status",
            entity="ccus_solvent_move",
            extra=extra,
        )
        return get_move(store, code)
