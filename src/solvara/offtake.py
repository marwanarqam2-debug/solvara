"""Hydrogen offtake contracts and deliveries.

A contract commits a counterparty to a monthly quantity at a price
per kg, with a take-or-pay share: each month the buyer pays for at
least that share of the contracted quantity whether or not it is
delivered. Contracts follow the shared draft lifecycle
(draft/active/suspended/expired/terminated); activation refuses a
second live contract for the same counterparty at the same site over
an overlapping term, and termination refuses while deliveries are
still scheduled.

A delivery is scheduled against an active contract and a storage
vessel at the contract's site, then delivered (drawing inventory
atomically), then invoiced at quantity x price, exact to the cent
with half-up rounding on the single division. Cancelling a delivered
delivery (second person) returns its hydrogen to the vessel;
invoiced deliveries are final.
"""

from __future__ import annotations

from solvara import entity, hydrogen_storage, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import require_open_site
from solvara.store import Row, Store
from solvara.timeutil import parse_day, parse_month
from solvara.units import format_cents, format_milliunits, half_up_div, ratio_bp, require_positive

CONTRACT_STATUSES = ("draft", "active", "suspended", "expired", "terminated")
DELIVERY_STATUSES = ("scheduled", "delivered", "invoiced", "cancelled")
# Deliveries that count toward a month's offtake fulfilment.
FULFILLED_STATUSES = ("delivered", "invoiced")

_SPEC_TAIL: entity.Spec = ("note", "created_at")
_CONTRACT_SELECT = (
    "SELECT offtake_contracts.*, sites.code AS site_code FROM offtake_contracts"
    " JOIN sites ON sites.id = offtake_contracts.site_id"
)
_CONTRACT_SPEC: entity.Spec = (
    "code",
    "counterparty",
    ("site", "site_code"),
    "contracted_kg_milli",
    entity.milli_field("contracted_kg_per_month", "contracted_kg_milli"),
    "price_micro_cents_per_kg",
    entity.price_field("price_usd_per_kg", "price_micro_cents_per_kg"),
    "starts_on",
    "ends_on",
    "take_or_pay_bp",
    entity.bp_field("take_or_pay_percent", "take_or_pay_bp"),
    "status",
    "created_by",
    *_SPEC_TAIL,
)
contract_row = entity.row_lookup(_CONTRACT_SELECT, "offtake_contracts", "offtake contract")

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
    *_SPEC_TAIL,
)
delivery_row = entity.row_lookup(_DELIVERY_SELECT, "offtake_deliveries", "offtake delivery")


def amount_cents(quantity_kg_milli: int, price_micro_cents_per_kg: int) -> int:
    """Value of a quantity at a per-kg price, half-up to whole cents."""
    return half_up_div(quantity_kg_milli * price_micro_cents_per_kg, 1_000_000_000)


def take_or_pay_minimum_kg_milli(contract: Row) -> int:
    """Monthly take-or-pay floor quantity for one contract row."""
    return half_up_div(
        int(contract["contracted_kg_milli"]) * int(contract["take_or_pay_bp"]), 10_000
    )


def delivered_kg_milli(store: Store, contract_id: int, period: str) -> int:
    """Delivered/invoiced quantity for one contract in one YYYY-MM month."""
    row = store.fetch_one(
        "SELECT COALESCE(SUM(quantity_kg_milli), 0) AS total"
        " FROM offtake_deliveries WHERE contract_id = ?"
        " AND status IN ('delivered','invoiced')"
        " AND substr(delivery_on, 1, 7) = ?",
        (contract_id, period),
    )
    return int(entity.require_written(row)["total"])


def period_fulfilment(store: Store, contract: Row, period: str) -> dict[str, int | None]:
    """Take-or-pay arithmetic for one contract month.

    Shortfall is the gap between the take-or-pay floor and what was
    actually delivered; liability prices that gap at the contract
    price. Over-delivery against the contracted quantity is reported
    separately and never offsets another month.
    """
    parse_month(period, "period")
    contracted = int(contract["contracted_kg_milli"])
    floor = take_or_pay_minimum_kg_milli(contract)
    delivered = delivered_kg_milli(store, int(contract["id"]), period)
    shortfall = max(0, floor - delivered)
    return {
        "contracted_kg_milli": contracted,
        "take_or_pay_minimum_kg_milli": floor,
        "delivered_kg_milli": delivered,
        "shortfall_kg_milli": shortfall,
        "shortfall_liability_cents": amount_cents(
            shortfall, int(contract["price_micro_cents_per_kg"])
        ),
        "delivered_value_cents": amount_cents(delivered, int(contract["price_micro_cents_per_kg"])),
        "fulfilment_bp": ratio_bp(delivered, contracted),
        "over_delivered_kg_milli": max(0, delivered - contracted),
    }


def present_contract(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _CONTRACT_SPEC)
    totals = store.fetch_one(
        "SELECT COUNT(*) AS deliveries,"
        " COALESCE(SUM(CASE WHEN status IN ('delivered','invoiced')"
        "   THEN quantity_kg_milli ELSE 0 END), 0) AS delivered_kg_milli,"
        " COALESCE(SUM(CASE WHEN status = 'invoiced'"
        "   THEN invoiced_cents ELSE 0 END), 0) AS invoiced_cents,"
        " COALESCE(SUM(CASE WHEN status = 'scheduled' THEN 1 ELSE 0 END), 0)"
        "   AS scheduled"
        " FROM offtake_deliveries WHERE contract_id = ?",
        (row["id"],),
    )
    totals = entity.require_written(totals)
    presented["delivery_count"] = int(totals["deliveries"])
    presented["scheduled_deliveries"] = int(totals["scheduled"])
    presented["delivered_kg_milli"] = int(totals["delivered_kg_milli"])
    presented["delivered_kg"] = format_milliunits(int(totals["delivered_kg_milli"]))
    presented["invoiced_cents"] = int(totals["invoiced_cents"])
    presented["invoiced_usd"] = format_cents(int(totals["invoiced_cents"]))
    presented["take_or_pay_minimum_kg_milli"] = take_or_pay_minimum_kg_milli(row)
    presented["monthly_value_cents"] = amount_cents(
        int(row["contracted_kg_milli"]), int(row["price_micro_cents_per_kg"])
    )
    return presented


def get_contract(store: Store, code: str) -> Payload:
    return present_contract(store, contract_row(store, code))


_list_contracts_base = entity.lister(
    "list_contracts",
    _CONTRACT_SELECT,
    _CONTRACT_SPEC,
    "offtake_contracts.starts_on, offtake_contracts.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "offtake_contracts.status",
            validate.choice_filter(CONTRACT_STATUSES, "status"),
        ),
        ("counterparty", "offtake_contracts.counterparty", validate.name_filter("counterparty")),
    ),
)


def list_contracts(store: Store, **filters: str | None) -> list[Payload]:
    rows = _list_contracts_base(store, **filters)
    return [get_contract(store, str(row["code"])) for row in rows]


def add_contract(
    store: Store,
    actor: str,
    *,
    code: str,
    counterparty: str,
    site_code: str,
    contracted_kg_milli: int,
    price_micro_cents_per_kg: int,
    starts_on: str,
    ends_on: str,
    take_or_pay_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    counterparty = validate.require_name(counterparty, "counterparty")
    require_positive(contracted_kg_milli, "contracted_kg")
    require_positive(price_micro_cents_per_kg, "price_per_kg")
    starts = parse_day(starts_on, "starts_on")
    ends = parse_day(ends_on, "ends_on")
    if ends <= starts:
        raise ValidationError("ends_on must be after starts_on", code="bad_period")
    if not 0 <= take_or_pay_bp <= 10_000:
        raise ValidationError(
            "take_or_pay must be between 0% and 100%", code="percent_out_of_range"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="offtake_contracts",
            label="offtake contract",
            values={
                "code": code,
                "counterparty": counterparty,
                "site_id": site["id"],
                "contracted_kg_milli": contracted_kg_milli,
                "price_micro_cents_per_kg": price_micro_cents_per_kg,
                "starts_on": starts.isoformat(),
                "ends_on": ends.isoformat(),
                "take_or_pay_bp": take_or_pay_bp,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="offtake.contract_add",
            entity="offtake_contract",
            detail=(
                f"{counterparty} {format_milliunits(contracted_kg_milli)}"
                f" kg/month at {site_code}"
            ),
            present_row=lambda s, c: get_contract(s, c),
        )


def set_contract_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, CONTRACT_STATUSES, "status")

    def overlap_check(store_: Store, row: Row) -> None:
        clash = entity.overlapping_code(
            store_,
            "offtake_contracts",
            equals={"counterparty": row["counterparty"], "site_id": row["site_id"]},
            statuses=("active", "suspended"),
            row=row,
        )
        if clash is not None:
            raise ConflictError(
                f"offtake contract {code} overlaps live contract {clash}"
                f" for {row['counterparty']} at {row['site_code']}",
                code="contract_overlap",
            )

    guard = entity.activation_guard(
        store,
        target=target,
        overlap_check=overlap_check,
        blocker_sql=(
            "SELECT code FROM offtake_deliveries WHERE contract_id = ?"
            " AND status = 'scheduled' ORDER BY code LIMIT 1"
        ),
        blocker_message=(
            "offtake contract {code} still has scheduled delivery"
            " {blocker}; cancel it before terminating"
        ),
        blocker_code="scheduled_delivery_open",
    )
    return entity.lifecycle_status(
        store,
        actor,
        table="offtake_contracts",
        label="offtake contract",
        lookup=contract_row,
        code=code,
        target=target,
        transitions=entity.DRAFT_LIFECYCLE,
        audit_action="offtake.contract_status",
        entity="offtake_contract",
        present_row=lambda s, c, _row: get_contract(s, c),
        guard=guard,
        expires_on="ends_on",
    )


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
    with store.transaction():
        row = delivery_row(store, code)
        amount = amount_cents(int(row["quantity_kg_milli"]), int(row["price_micro_cents_per_kg"]))
        entity.set_status(
            store,
            actor,
            table="offtake_deliveries",
            label="offtake delivery",
            current_row=row,
            allowed_from=("delivered",),
            target="invoiced",
            entity="offtake_delivery",
            audit_action="offtake.delivery_invoice",
            audit_detail=f"{format_cents(amount)} USD",
            extra={"invoiced_by": actor, "invoiced_cents": amount},
        )
        return get_delivery(store, code)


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
        entity.set_status(
            store,
            actor,
            table="offtake_deliveries",
            label="offtake delivery",
            current_row=row,
            allowed_from=("scheduled", "delivered"),
            target="cancelled",
            entity="offtake_delivery",
            audit_action="offtake.delivery_cancel",
            extra={"cancelled_by": actor},
        )
        return get_delivery(store, code)
