"""Hydrogen offtake deliveries against offtake contracts.

Split from offtake.py at the delivery seam. A delivery is
scheduled against an active contract and a storage vessel at the
contract's site, then delivered (drawing inventory atomically),
then invoiced at quantity x price, exact to the cent with half-up
rounding on the single division. Cancelling a delivered delivery
(second person) returns its hydrogen to the vessel; invoiced
deliveries are final.
"""

from __future__ import annotations

from solvara import entity, hydrogen_storage, validate
from solvara.errors import ConflictError, ValidationError
from solvara.offtake import amount_cents, contract_row
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import format_cents, format_milliunits, require_positive

DELIVERY_STATUSES = ("scheduled", "delivered", "invoiced", "cancelled")

_DELIVERY_SELECT = (
    "SELECT offtake_deliveries.*, offtake_contracts.code AS contract_code,"
    " offtake_contracts.counterparty AS counterparty,"
    " offtake_contracts.price_micro_cents_per_kg AS price_micro_cents_per_kg,"
    " hydrogen_storage.code AS storage_code, sites.code AS site_code"
    " FROM offtake_deliveries"
    " JOIN offtake_contracts ON offtake_contracts.id = offtake_deliveries.contract_id"
    " JOIN hydrogen_storage ON hydrogen_storage.id = offtake_deliveries.storage_id"
    " JOIN sites ON sites.id = offtake_contracts.site_id"
)
_DELIVERY_SPEC: entity.Spec = (
    "code",
    ("contract", "contract_code"),
    "counterparty",
    ("storage", "storage_code"),
    ("site", "site_code"),
    "delivery_on",
    "quantity_kg_milli",
    entity.milli_field("quantity_kg", "quantity_kg_milli"),
    "invoiced_cents",
    entity.cents_field("invoiced_usd", "invoiced_cents", optional=True),
    "status",
    "created_by",
    "delivered_by",
    "invoiced_by",
    "cancelled_by",
    *entity.SPEC_TAIL,
)
delivery_row = entity.row_lookup(_DELIVERY_SELECT, "offtake_deliveries", "offtake delivery")


def present_delivery(row: Row) -> Payload:
    presented = entity.present(row, _DELIVERY_SPEC)
    amount = amount_cents(int(row["quantity_kg_milli"]), int(row["price_micro_cents_per_kg"]))
    presented["amount_cents"] = amount
    presented["amount_usd"] = format_cents(amount)
    return presented


def get_delivery(store: Store, code: str) -> Payload:
    return present_delivery(delivery_row(store, code))


def list_deliveries(
    store: Store,
    *,
    contract_code: str | None = None,
    storage_code: str | None = None,
    status: str | None = None,
) -> list[Payload]:
    rows = entity.list_filtered(
        store,
        _DELIVERY_SELECT,
        _DELIVERY_SPEC,
        "offtake_deliveries.delivery_on, offtake_deliveries.code",
        (
            ("offtake_contracts.code", validate.optional_code(contract_code)),
            ("hydrogen_storage.code", validate.optional_code(storage_code)),
            (
                "offtake_deliveries.status",
                validate.optional_choice(status, DELIVERY_STATUSES, "status"),
            ),
        ),
    )
    return [get_delivery(store, str(row["code"])) for row in rows]


def add_delivery(
    store: Store,
    actor: str,
    *,
    code: str,
    contract_code: str,
    storage_code: str,
    delivery_on: str,
    quantity_kg_milli: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    require_positive(quantity_kg_milli, "quantity_kg")
    day = parse_day(delivery_on, "delivery_on")
    note = validate.optional_text(note, "note")
    with store.transaction():
        contract = contract_row(store, contract_code)
        if contract["status"] != "active":
            raise ConflictError(
                f"offtake contract {contract_code} is {contract['status']};"
                " deliveries need an active contract",
                code="contract_not_active",
            )
        if not str(contract["starts_on"]) <= day.isoformat() < str(contract["ends_on"]):
            raise ValidationError(
                f"delivery_on {day} is outside contract {contract_code} term"
                f" {contract['starts_on']}..{contract['ends_on']}",
                code="delivery_outside_term",
            )
        storage = hydrogen_storage.storage_row(store, storage_code)
        if storage["site_code"] != contract["site_code"]:
            raise ValidationError(
                f"hydrogen storage {storage_code} is at {storage['site_code']},"
                f" contract {contract_code} at {contract['site_code']}",
                code="storage_site_mismatch",
            )
        return entity.create_row(
            store,
            actor,
            table="offtake_deliveries",
            label="offtake delivery",
            values={
                "code": code,
                "contract_id": contract["id"],
                "storage_id": storage["id"],
                "delivery_on": day.isoformat(),
                "quantity_kg_milli": quantity_kg_milli,
                "status": "scheduled",
                "created_by": actor,
                "note": note,
            },
            audit_action="offtake.delivery_add",
            entity="offtake_delivery",
            detail=(
                f"{format_milliunits(quantity_kg_milli)} kg to"
                f" {contract['counterparty']} on {day}"
            ),
            present_row=lambda s, c: get_delivery(s, c),
        )


def deliver_delivery(store: Store, actor: str, code: str) -> Payload:
    """Deliver a scheduled delivery, drawing storage inventory."""
    with store.transaction():
        row = delivery_row(store, code)
        contract = contract_row(store, str(row["contract_code"]))
        if row["status"] == "scheduled" and contract["status"] not in ("active", "suspended"):
            raise ConflictError(
                f"offtake contract {row['contract_code']} is {contract['status']};"
                " scheduled deliveries cannot be delivered",
                code="contract_not_active",
            )
        storage = hydrogen_storage.storage_row(store, str(row["storage_code"]))
        if row["status"] == "scheduled":
            hydrogen_storage.require_in_service(storage, "deliver hydrogen")
            hydrogen_storage.adjust_inventory(
                store, storage, -int(row["quantity_kg_milli"]), "deliver"
            )
        entity.set_status(
            store,
            actor,
            table="offtake_deliveries",
            label="offtake delivery",
            current_row=row,
            allowed_from=("scheduled",),
            target="delivered",
            entity="offtake_delivery",
            audit_action="offtake.delivery_deliver",
            extra={"delivered_by": actor},
        )
        return get_delivery(store, code)


def invoice_delivery(store: Store, actor: str, code: str) -> Payload:
    """Invoice a delivered delivery at quantity x contract price."""

    def amount(row: Row) -> int:
        return amount_cents(int(row["quantity_kg_milli"]), int(row["price_micro_cents_per_kg"]))

    def extra(row: Row) -> dict[str, object]:
        return {"invoiced_by": actor, "invoiced_cents": amount(row)}

    return entity.transitioned(
        store,
        actor,
        lookup=delivery_row,
        code=code,
        table="offtake_deliveries",
        label="offtake delivery",
        allowed_from=("delivered",),
        target="invoiced",
        entity="offtake_delivery",
        audit_action="offtake.delivery_invoice",
        audit_detail_fn=lambda row: f"{format_cents(amount(row))} USD",
        extra=extra,
        present_row=lambda s, c, _row: get_delivery(s, c),
    )


_cancel_transition = entity.transitioner(
    "cancel_delivery_transition",
    delivery_row,
    entity.TransitionSpec(
        allowed_from=("scheduled", "delivered"),
        audit_action="offtake.delivery_cancel",
        entity="offtake_delivery",
        label="offtake delivery",
        table="offtake_deliveries",
        target="cancelled",
        present_row=lambda s, c, _row: get_delivery(s, c),
        companion=lambda actor: {"cancelled_by": actor},
    ),
)


def cancel_delivery(store: Store, actor: str, code: str) -> Payload:
    """Cancel a scheduled/delivered delivery; delivered stock returns.

    Cancelling a delivered delivery is second-person: the person who
    delivered it cannot quietly put the hydrogen back.
    """
    with store.transaction():
        row = delivery_row(store, code)
        if row["status"] == "delivered":
            entity.require_second_person(
                row["delivered_by"],
                actor,
                f"offtake delivery {code} was delivered by {actor};"
                " a second person must cancel it",
            )
            storage = hydrogen_storage.storage_row(store, str(row["storage_code"]))
            hydrogen_storage.adjust_inventory(
                store, storage, int(row["quantity_kg_milli"]), "take back"
            )
        return _cancel_transition(store, actor, code)
