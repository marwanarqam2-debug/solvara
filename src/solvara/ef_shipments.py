"""Product shipments from tank through terminal to buyer.

A shipment is planned against an active offtake contract, an
active tank on the contract's plant and an active loading
terminal. Its tonnes may not exceed the contract's remaining
unpromised tonnes or the tank's unpromised inventory above the
heel, so product is never promised twice. Loading needs an
active, unexpired safety case for the plant; completing the load
snapshots the plant's latest verified carbon intensity onto the
shipment, refuses a snapshot above the contract cap, and draws
the tonnes out of the tank in the same transaction. A rejected
shipment frees its contract tonnes again; its cargo does not
return to the tank, because rejection happens at the far end.
"""

from __future__ import annotations

from solvara import ef_intensity, ef_offtake, ef_safety, ef_storage, entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today
from solvara.units import ceil_div, require_positive

SHIPMENT_STATUSES = (
    "planned",
    "loading",
    "loaded",
    "in_transit",
    "delivered",
    "rejected",
    "cancelled",
)
SHIPMENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("loading", "cancelled"),
    "loading": ("loaded", "cancelled"),
    "loaded": ("in_transit", "rejected"),
    "in_transit": ("delivered", "rejected"),
    "delivered": (),
    "rejected": (),
    "cancelled": (),
}

_SHIPMENT_SELECT = (
    "SELECT ef_shipments.*, ef_contracts.code AS contract_code,"
    " ef_contracts.buyer AS buyer,"
    " ef_contracts.price_cents_per_tonne AS price_cents_per_tonne,"
    " ef_contracts.max_carbon_tenths_g_per_mj AS max_carbon,"
    " ef_contracts.status AS contract_status,"
    " ef_plants.code AS plant_code, ef_plants.id AS plant_id,"
    " ef_plants.product AS product,"
    " ef_terminals.code AS terminal_code,"
    " ef_terminals.max_loading_tonnes_per_day AS terminal_rate,"
    " ef_tanks.code AS tank_code FROM ef_shipments"
    " JOIN ef_contracts ON ef_contracts.id = ef_shipments.contract_id"
    " JOIN ef_plants ON ef_plants.id = ef_contracts.plant_id"
    " JOIN ef_terminals ON ef_terminals.id = ef_shipments.terminal_id"
    " JOIN ef_tanks ON ef_tanks.id = ef_shipments.tank_id"
)
_SHIPMENT_SPEC: entity.Spec = (
    "code",
    ("contract", "contract_code"),
    "buyer",
    ("plant", "plant_code"),
    "product",
    ("terminal", "terminal_code"),
    ("tank", "tank_code"),
    "quantity_tonnes",
    "carrier",
    "status",
    "loaded_on",
    "delivered_on",
    "carbon_tenths_g_per_mj",
    entity.tenths_field("carbon_g_per_mj", "carbon_tenths_g_per_mj", optional=True),
    "created_by",
    *entity.SPEC_TAIL,
)
shipment_row = entity.row_lookup(_SHIPMENT_SELECT, "ef_shipments", "shipment")


def present_shipment(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SHIPMENT_SPEC)
    presented["value_cents"] = int(row["quantity_tonnes"]) * int(row["price_cents_per_tonne"])
    presented["loading_days"] = ceil_div(int(row["quantity_tonnes"]), int(row["terminal_rate"]))
    carbon = row["carbon_tenths_g_per_mj"]
    presented["carbon_over_contract_cap"] = bool(
        carbon is not None and int(carbon) > int(row["max_carbon"])
    )
    return presented


get_shipment = entity.derived_presenter(shipment_row, present_shipment)
list_shipments = entity.presenting_lister(
    "list_shipments",
    _SHIPMENT_SELECT,
    _SHIPMENT_SPEC,
    "ef_shipments.code",
    (
        ("contract_code", "ef_contracts.code", validate.optional_code),
        ("terminal_code", "ef_terminals.code", validate.optional_code),
        ("tank_code", "ef_tanks.code", validate.optional_code),
        (
            "status",
            "ef_shipments.status",
            validate.choice_filter(SHIPMENT_STATUSES, "status"),
        ),
    ),
    get_shipment,
)


def add_shipment(
    store: Store,
    actor: str,
    *,
    code: str,
    contract_code: str,
    terminal_code: str,
    tank_code: str,
    quantity_tonnes: int,
    carrier: str,
    on: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    require_positive(quantity_tonnes, "quantity_tonnes")
    carrier = validate.require_name(carrier, "carrier")
    day = day_or_today(on)
    note = validate.optional_text(note, "note")
    with store.transaction():
        contract = ef_offtake.contract_row(store, contract_code)
        if contract["status"] != "active":
            raise errors.ConflictError(
                f"offtake contract {contract_code} is {contract['status']};"
                " shipments need an active contract",
                code="contract_not_active",
            )
        if not str(contract["starts_on"]) <= day < str(contract["ends_on"]):
            raise errors.ValidationError(
                f"shipment date {day} is outside contract {contract_code}"
                f" window {contract['starts_on']}..{contract['ends_on']}",
                code="shipment_outside_contract",
            )
        terminal = ef_offtake.require_active_terminal(store, terminal_code)
        tank = ef_storage.require_active_tank(store, tank_code)
        if int(tank["plant_id"]) != int(contract["plant_id"]):
            raise errors.ValidationError(
                f"tank {tank_code} is on plant {tank['plant_code']}, not"
                f" contract plant {contract['plant_code']}",
                code="tank_plant_mismatch",
            )
        promised, _delivered = ef_offtake.contract_tonnes(store, int(contract["id"]))
        remaining = int(contract["total_tonnes"]) - promised
        if quantity_tonnes > remaining:
            raise errors.ConflictError(
                f"shipment of {quantity_tonnes} t exceeds the {remaining} t"
                f" remaining on contract {contract_code}",
                code="shipment_over_contract",
            )
        unpromised = ef_storage.available_tonnes(tank) - ef_storage.promised_tonnes(
            store, int(tank["id"])
        )
        if quantity_tonnes > unpromised:
            raise errors.ConflictError(
                f"shipment of {quantity_tonnes} t exceeds the {unpromised} t"
                f" unpromised above the heel in tank {tank_code}",
                code="shipment_over_available",
            )
        return entity.create_row(
            store,
            actor,
            table="ef_shipments",
            label="shipment",
            values={
                "code": code,
                "contract_id": contract["id"],
                "terminal_id": terminal["id"],
                "tank_id": tank["id"],
                "quantity_tonnes": quantity_tonnes,
                "carrier": carrier,
                "status": "planned",
                "loaded_on": None,
                "delivered_on": None,
                "carbon_tenths_g_per_mj": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="efshipment.add",
            entity="ef_shipment",
            detail=f"{quantity_tonnes} t of {contract['product']}"
            f" for {contract['buyer']} via {terminal_code}",
            present_row=lambda s, c: get_shipment(s, c),
        )


def set_shipment_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """planned -> loading -> loaded -> in_transit -> delivered.

    Loading is gated on an active safety case; completing the
    load snapshots verified carbon intensity, enforces the
    contract cap and draws the tank, all in one transaction.
    """
    target = validate.require_choice(status, SHIPMENT_STATUSES, "status")
    day = day_or_today(on)
    with store.transaction():
        row = shipment_row(store, code)
        entity.check_transition("shipment", code, str(row["status"]), target, SHIPMENT_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "loading":
            if row["contract_status"] != "active":
                raise errors.ConflictError(
                    f"offtake contract {row['contract_code']} is" f" {row['contract_status']}",
                    code="contract_not_active",
                )
            ef_offtake.require_active_terminal(store, str(row["terminal_code"]))
            ef_storage.require_active_tank(store, str(row["tank_code"]))
            if ef_safety.active_safety_case(store, int(row["plant_id"]), day) is None:
                raise errors.ConflictError(
                    f"plant {row['plant_code']} has no active safety case" f" on {day}",
                    code="safety_case_missing",
                )
        if target == "loaded":
            carbon = ef_intensity.latest_verified_carbon(store, int(row["plant_id"]), day)
            if carbon is None:
                raise errors.ConflictError(
                    f"plant {row['plant_code']} has no verified intensity" f" record up to {day}",
                    code="intensity_missing",
                )
            if carbon > int(row["max_carbon"]):
                raise errors.ConflictError(
                    f"carbon intensity {carbon} tenths g/MJ exceeds"
                    f" contract {row['contract_code']} cap"
                    f" {row['max_carbon']}",
                    code="carbon_over_contract_cap",
                )
            tank = ef_storage.require_active_tank(store, str(row["tank_code"]))
            ef_storage.record_shipment_draw(
                store,
                actor,
                tank=tank,
                quantity_tonnes=int(row["quantity_tonnes"]),
                on=day,
                shipment_code=code,
                shipment_id=int(row["id"]),
            )
            extra = {"loaded_on": day, "carbon_tenths_g_per_mj": carbon}
        if target in ("delivered", "rejected"):
            if day < str(row["loaded_on"]):
                raise errors.ValidationError(
                    f"delivered_on {day} precedes loaded_on {row['loaded_on']}",
                    code="delivered_before_loaded",
                )
            extra = {"delivered_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ef_shipments",
            label="shipment",
            row=row,
            target=target,
            transitions=SHIPMENT_TRANSITIONS,
            audit_action="efshipment.status",
            entity="ef_shipment",
            extra=extra,
        )
        return get_shipment(store, code)
