"""Heat-transfer fluid inventory: stocks and verified movements.

A fluid stock is one plant's inventory of one heat-transfer fluid
(nitrate salt, synthetic or silicone oil, steam/water) in exact
kilograms, with a capacity, a minimum operating level and a unit
cost so the inventory value and any loss are money-exact. The
inventory figure only moves through verified movements: a movement
is recorded, then a second person verifies it, and verification
applies the signed quantity to the stock in the same transaction
as the status change and audit entry. A receipt or return that
would overfill the stock, and an issue or loss that would take it
below zero, are refused whole at verification — never clamped to
the band — so a refused verification leaves both the movement
recorded and the inventory untouched. Voiding is only possible
before verification; a verified movement is history.

Stocks move draft -> active -> suspended/retired. Retirement is
refused while the stock still holds fluid or a movement is
unverified: fluid on the books cannot be retired off them.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import csp, entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import format_cents, ratio_bp, require_non_negative, require_positive

FLUID_KINDS = ("nitrate_salt", "synthetic_oil", "silicone_oil", "steam_water")
STOCK_STATUSES = ("draft", "active", "suspended", "retired")
MOVEMENT_KINDS = ("receipt", "issue", "return", "loss")
MOVEMENT_STATUSES = ("recorded", "verified", "void")
# Signed inventory effect of each movement kind, applied at verify.
MOVEMENT_SIGNS = {"receipt": 1, "return": 1, "issue": -1, "loss": -1}

STOCK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
MOVEMENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}

_STOCK_SELECT = (
    "SELECT csp_fluid_stocks.*, csp_plants.code AS plant_code,"
    " csp_plants.status AS plant_status, sites.code AS site_code"
    " FROM csp_fluid_stocks"
    " JOIN csp_plants ON csp_plants.id = csp_fluid_stocks.plant_id"
    " JOIN sites ON sites.id = csp_plants.site_id"
)
_STOCK_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    ("site", "site_code"),
    "fluid_kind",
    "capacity_kg",
    "inventory_kg",
    "min_level_kg",
    "unit_cost_cents_per_kg",
    entity.cents_field("unit_cost_usd_per_kg", "unit_cost_cents_per_kg"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
stock_row = entity.row_lookup(_STOCK_SELECT, "csp_fluid_stocks", "csp fluid stock")

_MOVEMENT_SELECT = (
    "SELECT csp_fluid_movements.*, csp_fluid_stocks.code AS stock_code,"
    " csp_fluid_stocks.fluid_kind AS fluid_kind,"
    " csp_fluid_stocks.unit_cost_cents_per_kg AS unit_cost_cents_per_kg,"
    " csp_plants.code AS plant_code, sites.code AS site_code"
    " FROM csp_fluid_movements"
    " JOIN csp_fluid_stocks"
    " ON csp_fluid_stocks.id = csp_fluid_movements.stock_id"
    " JOIN csp_plants ON csp_plants.id = csp_fluid_stocks.plant_id"
    " JOIN sites ON sites.id = csp_plants.site_id"
)
_MOVEMENT_SPEC: entity.Spec = (
    "code",
    ("stock", "stock_code"),
    ("plant", "plant_code"),
    ("site", "site_code"),
    "fluid_kind",
    "kind",
    "quantity_kg",
    "occurred_on",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
movement_row = entity.row_lookup(_MOVEMENT_SELECT, "csp_fluid_movements", "csp fluid movement")


def signed_kg(kind: str, quantity_kg: int) -> int:
    """Inventory effect of a movement kind, in signed kilograms."""
    return MOVEMENT_SIGNS[kind] * quantity_kg


require_active_stock = entity.status_guard(
    stock_row,
    "csp fluid stock",
    forbidden={"retired": ("stock_retired", "is retired")},
    required=("active", "stock_not_active", "; movements need an active stock"),
)


def present_stock(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _STOCK_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM csp_fluid_movements"
            "   WHERE stock_id = ? AND status = 'recorded')"
            "   AS recorded_movements,"
            " (SELECT COUNT(*) FROM csp_fluid_movements"
            "   WHERE stock_id = ? AND status = 'verified')"
            "   AS verified_movements,"
            " (SELECT COALESCE(SUM(quantity_kg), 0)"
            "   FROM csp_fluid_movements WHERE stock_id = ?"
            "   AND status = 'verified' AND kind = 'loss') AS lost_kg",
            (row["id"],) * 3,
        )
    )
    inventory = int(row["inventory_kg"])
    value_cents = inventory * int(row["unit_cost_cents_per_kg"])
    presented["fill_bp"] = ratio_bp(inventory, int(row["capacity_kg"]))
    presented["headroom_kg"] = int(row["capacity_kg"]) - inventory
    presented["below_min_level"] = inventory < int(row["min_level_kg"])
    presented["inventory_value_cents"] = value_cents
    presented["inventory_value_usd"] = format_cents(value_cents)
    presented["recorded_movements"] = int(totals["recorded_movements"])
    presented["verified_movements"] = int(totals["verified_movements"])
    presented["lost_kg"] = int(totals["lost_kg"])
    return presented


get_stock = entity.derived_presenter(stock_row, present_stock)

list_stocks = entity.presenting_lister(
    "list_stocks",
    _STOCK_SELECT,
    _STOCK_SPEC,
    "csp_fluid_stocks.code",
    (
        ("plant_code", "csp_plants.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "csp_fluid_stocks.status",
            validate.choice_filter(STOCK_STATUSES, "status"),
        ),
        (
            "fluid_kind",
            "csp_fluid_stocks.fluid_kind",
            validate.choice_filter(FLUID_KINDS, "fluid_kind"),
        ),
    ),
    get_stock,
)


def add_stock(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    fluid_kind: str,
    capacity_kg: int,
    min_level_kg: int,
    unit_cost_cents_per_kg: int,
    inventory_kg: int = 0,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    fluid_kind = validate.require_choice(fluid_kind, FLUID_KINDS, "fluid_kind")
    require_positive(capacity_kg, "capacity")
    require_non_negative(inventory_kg, "inventory")
    require_non_negative(min_level_kg, "min_level")
    require_non_negative(unit_cost_cents_per_kg, "unit_cost")
    if inventory_kg > capacity_kg:
        raise errors.ValidationError(
            f"opening inventory {inventory_kg} kg exceeds capacity" f" {capacity_kg} kg",
            code="inventory_above_capacity",
        )
    if min_level_kg > capacity_kg:
        raise errors.ValidationError(
            f"minimum level {min_level_kg} kg exceeds capacity {capacity_kg} kg",
            code="min_level_above_capacity",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = csp.require_live_plant(store, plant_code)
        clash = store.fetch_one(
            "SELECT code FROM csp_fluid_stocks WHERE plant_id = ?"
            " AND fluid_kind = ? AND status != 'retired'"
            " ORDER BY code LIMIT 1",
            (plant["id"], fluid_kind),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"plant {plant_code} already has live {fluid_kind} stock" f" {clash['code']}",
                code="fluid_stock_duplicate",
            )
        return entity.create_row(
            store,
            actor,
            table="csp_fluid_stocks",
            label="csp fluid stock",
            values={
                "code": code,
                "plant_id": plant["id"],
                "fluid_kind": fluid_kind,
                "capacity_kg": capacity_kg,
                "inventory_kg": inventory_kg,
                "min_level_kg": min_level_kg,
                "unit_cost_cents_per_kg": unit_cost_cents_per_kg,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="cspfluidstock.add",
            entity="csp_fluid_stock",
            detail=f"{fluid_kind} stock at {plant_code}",
            present_row=lambda s, c: get_stock(s, c),
        )


def _set_stock_status_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and row["plant_status"] == "decommissioned":
            raise errors.ConflictError(
                f"csp plant {row['plant_code']} is decommissioned",
                code="plant_retired",
            )
        if target == "retired":
            if int(row["inventory_kg"]) > 0:
                raise errors.ConflictError(
                    f"csp fluid stock {code} still holds"
                    f" {row['inventory_kg']} kg; issue or transfer it"
                    " before retiring",
                    code="stock_not_empty",
                )
            found = store.fetch_one(
                "SELECT code FROM csp_fluid_movements WHERE stock_id = ?"
                " AND status = 'recorded' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if found is not None:
                raise errors.ConflictError(
                    f"csp fluid stock {code} still has unverified" f" movement {found['code']}",
                    code="stock_movements_open",
                )

    return guard


set_stock_status = entity.status_setter(
    STOCK_STATUSES,
    table="csp_fluid_stocks",
    label="csp fluid stock",
    lookup=stock_row,
    transitions=STOCK_TRANSITIONS,
    audit_action="cspfluidstock.status",
    entity="csp_fluid_stock",
    get_one=get_stock,
    guard_factory=_set_stock_status_guard,
)


def present_movement(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _MOVEMENT_SPEC)
    delta = signed_kg(str(row["kind"]), int(row["quantity_kg"]))
    presented["signed_kg"] = delta
    presented["value_cents"] = abs(delta) * int(row["unit_cost_cents_per_kg"])
    presented["value_usd"] = format_cents(abs(delta) * int(row["unit_cost_cents_per_kg"]))
    return presented


get_movement = entity.derived_presenter(movement_row, present_movement)

list_movements = entity.presenting_lister(
    "list_movements",
    _MOVEMENT_SELECT,
    _MOVEMENT_SPEC,
    "csp_fluid_movements.occurred_on, csp_fluid_movements.code",
    (
        ("stock_code", "csp_fluid_stocks.code", validate.optional_code),
        ("plant_code", "csp_plants.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "csp_fluid_movements.status",
            validate.choice_filter(MOVEMENT_STATUSES, "status"),
        ),
        ("kind", "csp_fluid_movements.kind", validate.choice_filter(MOVEMENT_KINDS, "kind")),
    ),
    get_movement,
)


def add_movement(
    store: Store,
    actor: str,
    *,
    code: str,
    stock_code: str,
    kind: str,
    quantity_kg: int,
    occurred_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, MOVEMENT_KINDS, "kind")
    require_positive(quantity_kg, "quantity")
    day = parse_day(occurred_on, "occurred_on")
    note = validate.optional_text(note, "note")
    with store.transaction():
        stock = require_active_stock(store, stock_code)
        return entity.create_row(
            store,
            actor,
            table="csp_fluid_movements",
            label="csp fluid movement",
            values={
                "code": code,
                "stock_id": stock["id"],
                "kind": kind,
                "quantity_kg": quantity_kg,
                "occurred_on": day.isoformat(),
                "status": "recorded",
                "created_by": actor,
                "note": note,
            },
            audit_action="cspfluidmove.add",
            entity="csp_fluid_movement",
            detail=f"{kind} {quantity_kg} kg on {stock_code}",
            present_row=lambda s, c: get_movement(s, c),
        )


def set_movement_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """recorded -> verified (second person; applies inventory) or void."""
    target = validate.require_choice(status, MOVEMENT_STATUSES, "status")
    day = parse_day(on, "verified_on").isoformat() if on else None
    with store.transaction():
        row = movement_row(store, code)
        entity.check_transition(
            "csp fluid movement", code, str(row["status"]), target, MOVEMENT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"csp fluid movement {code} was recorded by {actor};"
                " a second person must verify it",
            )
            verified_on = day or str(row["occurred_on"])
            if verified_on < str(row["occurred_on"]):
                raise errors.ValidationError(
                    f"verified_on {verified_on} precedes occurred_on" f" {row['occurred_on']}",
                    code="verified_before_occurred",
                )
            stock = require_active_stock(store, str(row["stock_code"]))
            delta = signed_kg(str(row["kind"]), int(row["quantity_kg"]))
            new_inventory = int(stock["inventory_kg"]) + delta
            if new_inventory < 0:
                raise errors.ConflictError(
                    f"{row['kind']} of {row['quantity_kg']} kg exceeds"
                    f" stock {row['stock_code']} inventory"
                    f" {stock['inventory_kg']} kg",
                    code="fluid_insufficient",
                )
            if new_inventory > int(stock["capacity_kg"]):
                raise errors.ConflictError(
                    f"{row['kind']} of {row['quantity_kg']} kg would"
                    f" overfill stock {row['stock_code']}:"
                    f" {new_inventory} > {stock['capacity_kg']} kg",
                    code="fluid_over_capacity",
                )
            entity.update_row(
                store, "csp_fluid_stocks", int(stock["id"]), {"inventory_kg": new_inventory}
            )
            extra = {"verified_by": actor, "verified_on": verified_on}
        entity.apply_status_change(
            store,
            actor,
            table="csp_fluid_movements",
            label="csp fluid movement",
            row=row,
            target=target,
            transitions=MOVEMENT_TRANSITIONS,
            audit_action="cspfluidmove.status",
            entity="csp_fluid_movement",
            extra=extra,
        )
        return get_movement(store, code)
