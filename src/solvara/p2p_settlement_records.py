"""Settlement and disputes for matched peer-to-peer trades.

Split from ``p2p_settlement`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``p2p_settlement``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.p2p_trades import require_trade_for_settlement
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day, today_iso
from solvara.units import energy_value_cents, half_up_div

SETTLEMENT_STATUSES = ("draft", "issued", "paid", "void")
SETTLEMENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("issued", "void"),
    "issued": ("paid", "void"),
    "paid": (),
    "void": (),
}
DISPUTE_KINDS = ("shortfall", "price", "metering", "other")
DISPUTE_STATUSES = ("open", "investigating", "resolved", "rejected")
DISPUTE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("investigating", "resolved", "rejected"),
    "investigating": ("resolved", "rejected"),
    "resolved": (),
    "rejected": (),
}
OPEN_DISPUTE_STATUSES = ("open", "investigating")

_SETTLEMENT_SELECT = (
    "SELECT p2p_settlements.*, p2p_trades.code AS trade_code,"
    " p2p_trades.status AS trade_status,"
    " p2p_communities.code AS community_code,"
    " sellers.code AS seller_code, buyers.code AS buyer_code"
    " FROM p2p_settlements"
    " JOIN p2p_trades ON p2p_trades.id = p2p_settlements.trade_id"
    " JOIN p2p_communities ON p2p_communities.id = p2p_trades.community_id"
    " JOIN p2p_orders offers ON offers.id = p2p_trades.offer_id"
    " JOIN p2p_orders bids ON bids.id = p2p_trades.bid_id"
    " JOIN p2p_members sellers ON sellers.id = offers.member_id"
    " JOIN p2p_members buyers ON buyers.id = bids.member_id"
)
_SETTLEMENT_SPEC: entity.Spec = (
    "code",
    ("trade", "trade_code"),
    ("community", "community_code"),
    ("seller", "seller_code"),
    ("buyer", "buyer_code"),
    "due_on",
    "amount_cents",
    entity.cents_field("amount_usd", "amount_cents"),
    "fee_cents",
    entity.cents_field("fee_usd", "fee_cents"),
    "status",
    "issued_by",
    "issued_on",
    "paid_by",
    "paid_on",
    "created_by",
    *entity.SPEC_TAIL,
)
settlement_row = entity.row_lookup(_SETTLEMENT_SELECT, "p2p_settlements", "settlement")


def present_settlement(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SETTLEMENT_SPEC)
    presented["net_cents"] = int(row["amount_cents"]) - int(row["fee_cents"])
    presented["overdue"] = row["status"] == "issued" and str(row["due_on"]) < today_iso()
    return presented


get_settlement = entity.derived_presenter(settlement_row, present_settlement)
list_settlements = entity.presenting_lister(
    "list_settlements",
    _SETTLEMENT_SELECT,
    _SETTLEMENT_SPEC,
    "p2p_settlements.due_on, p2p_settlements.code",
    (
        ("trade_code", "p2p_trades.code", validate.optional_code),
        ("community_code", "p2p_communities.code", validate.optional_code),
        ("buyer_code", "buyers.code", validate.optional_code),
        ("seller_code", "sellers.code", validate.optional_code),
        (
            "status",
            "p2p_settlements.status",
            validate.choice_filter(SETTLEMENT_STATUSES, "status"),
        ),
    ),
    get_settlement,
)


def open_dispute(store: Store, trade_id: object) -> Row | None:
    return store.fetch_one(
        "SELECT code FROM p2p_disputes WHERE trade_id = ?"
        " AND status IN ('open','investigating') ORDER BY code LIMIT 1",
        (trade_id,),
    )


def add_settlement(
    store: Store,
    actor: str,
    *,
    code: str,
    trade_code: str,
    due_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    due = parse_day(due_on, "due_on").isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        trade = require_trade_for_settlement(store, trade_code)
        if due < str(trade["delivered_on"]):
            raise errors.ValidationError(
                f"due day {due} precedes delivery on {trade['delivered_on']}",
                code="due_before_delivery",
            )
        live = store.fetch_one(
            "SELECT code FROM p2p_settlements WHERE trade_id = ?"
            " AND status != 'void' ORDER BY code LIMIT 1",
            (trade["id"],),
        )
        if live is not None:
            raise errors.ConflictError(
                f"trade {trade_code} already has live settlement {live['code']}",
                code="settlement_exists",
            )
        community = entity.require_written(
            store.fetch_one(
                "SELECT platform_fee_bp FROM p2p_communities WHERE id = ?",
                (trade["community_id"],),
            )
        )
        amount = energy_value_cents(int(trade["delivered_wh"]), int(trade["price_micro"]))
        fee = half_up_div(amount * int(community["platform_fee_bp"]), 10_000)
        return entity.create_row(
            store,
            actor,
            table="p2p_settlements",
            label="settlement",
            values={
                "code": code,
                "trade_id": trade["id"],
                "due_on": due,
                "amount_cents": amount,
                "fee_cents": fee,
                "status": "draft",
                "issued_by": None,
                "issued_on": None,
                "paid_by": None,
                "paid_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="p2psettlement.add",
            entity="p2p_settlement",
            detail=f"trade {trade_code}",
            present_row=lambda s, c: get_settlement(s, c),
        )
