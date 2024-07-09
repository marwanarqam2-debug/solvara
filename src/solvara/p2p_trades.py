"""Matched trades between offers and bids.

Matching is one atomic run over a community's open book for a
delivery day: bids in price order take the cheapest compatible
offers — different member, overlapping window, bid price at or
above offer price, quantity respecting both sides' minimums —
and clear at the community pricing model (midpoint half-up,
seller or buyer price). Orders that fill completely move to
``filled`` in the same transaction. A trade then delivers with a
metered quantity no greater than matched (shortfall is derived,
never clamped), or cancels second-person before delivery, which
reopens any order it had filled. Settlement and disputes hang
off the trade in p2p_settlement.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.p2p_communities import require_active_community
from solvara.p2p_orders import filled_wh
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, now_stamp, parse_day
from solvara.units import energy_value_cents, half_up_div, ratio_bp, require_positive

TRADE_STATUSES = ("matched", "delivered", "cancelled")
TRADE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "matched": ("delivered", "cancelled"),
    "delivered": (),
    "cancelled": (),
}

_TRADE_SELECT = (
    "SELECT p2p_trades.*, p2p_communities.code AS community_code,"
    " offers.code AS offer_code, bids.code AS bid_code,"
    " sellers.code AS seller_code, buyers.code AS buyer_code"
    " FROM p2p_trades"
    " JOIN p2p_communities ON p2p_communities.id = p2p_trades.community_id"
    " JOIN p2p_orders offers ON offers.id = p2p_trades.offer_id"
    " JOIN p2p_orders bids ON bids.id = p2p_trades.bid_id"
    " JOIN p2p_members sellers ON sellers.id = offers.member_id"
    " JOIN p2p_members buyers ON buyers.id = bids.member_id"
)
_TRADE_SPEC: entity.Spec = (
    "code",
    ("community", "community_code"),
    ("offer", "offer_code"),
    ("bid", "bid_code"),
    ("seller", "seller_code"),
    ("buyer", "buyer_code"),
    "quantity_wh",
    entity.kwh_field("quantity_kwh", "quantity_wh"),
    "price_micro",
    entity.price_field("price_usd_per_kwh", "price_micro"),
    "delivery_on",
    "status",
    "delivered_wh",
    "delivered_by",
    "delivered_on",
    "cancelled_by",
    "cancelled_on",
    "created_by",
    *entity.SPEC_TAIL,
)
trade_row = entity.row_lookup(_TRADE_SELECT, "p2p_trades", "trade")


def present_trade(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _TRADE_SPEC)
    quantity = int(row["quantity_wh"])
    presented["value_cents"] = energy_value_cents(quantity, int(row["price_micro"]))
    delivered = row["delivered_wh"]
    if delivered is None:
        presented["shortfall_wh"] = None
        presented["delivery_bp"] = None
        presented["delivered_value_cents"] = None
    else:
        presented["shortfall_wh"] = quantity - int(delivered)
        presented["delivery_bp"] = ratio_bp(int(delivered), quantity)
        presented["delivered_value_cents"] = energy_value_cents(
            int(delivered), int(row["price_micro"])
        )
    settlement = store.fetch_one(
        "SELECT code, status FROM p2p_settlements WHERE trade_id = ?"
        " AND status != 'void' ORDER BY code LIMIT 1",
        (row["id"],),
    )
    presented["settlement"] = settlement["code"] if settlement else None
    presented["settlement_status"] = settlement["status"] if settlement else None
    dispute = store.fetch_one(
        "SELECT COUNT(*) AS n FROM p2p_disputes WHERE trade_id = ?"
        " AND status IN ('open','investigating')",
        (row["id"],),
    )
    presented["open_disputes"] = int(entity.require_written(dispute)["n"])
    return presented


get_trade = entity.derived_presenter(trade_row, present_trade)
list_trades = entity.presenting_lister(
    "list_trades",
    _TRADE_SELECT,
    _TRADE_SPEC,
    "p2p_trades.delivery_on, p2p_trades.code",
    (
        ("community_code", "p2p_communities.code", validate.optional_code),
        ("seller_code", "sellers.code", validate.optional_code),
        ("buyer_code", "buyers.code", validate.optional_code),
        ("status", "p2p_trades.status", validate.choice_filter(TRADE_STATUSES, "status")),
    ),
    get_trade,
)


def _clearing_price(model: str, offer_price: int, bid_price: int) -> int:
    if model == "seller":
        return offer_price
    if model == "buyer":
        return bid_price
    return half_up_div(offer_price + bid_price, 2)


def _refresh_order_status(store: Store, actor: str, order_id: object) -> None:
    row = entity.require_written(
        store.fetch_one("SELECT * FROM p2p_orders WHERE id = ?", (order_id,))
    )
    filled = filled_wh(store, order_id)
    if row["status"] == "open" and filled >= int(row["quantity_wh"]):
        target = "filled"
    elif row["status"] == "filled" and filled < int(row["quantity_wh"]):
        target = "open"
    else:
        return
    store.execute(
        "UPDATE p2p_orders SET status = ?, updated_at = ? WHERE id = ?",
        (target, now_stamp(), order_id),
    )
    store.audit(
        actor,
        f"p2p{'offer' if row['side'] == 'sell' else 'bid'}.status",
        "p2p_order",
        str(row["code"]),
        f"{row['status']} -> {target} by matching",
    )


def match_orders(
    store: Store,
    actor: str,
    *,
    code_prefix: str,
    community_code: str,
    delivery_on: str,
) -> Payload:
    prefix = validate.require_code(code_prefix, "code_prefix")
    if len(prefix) > 27:
        raise errors.ValidationError(
            "code_prefix leaves no room for the trade sequence", code="bad_code"
        )
    day = parse_day(delivery_on, "delivery_on").isoformat()
    with store.transaction():
        community = require_active_community(store, community_code)
        offers = store.fetch_all(
            "SELECT p2p_orders.* FROM p2p_orders JOIN p2p_members"
            " ON p2p_members.id = p2p_orders.member_id"
            " WHERE p2p_members.community_id = ? AND p2p_orders.side = 'sell'"
            " AND p2p_orders.status = 'open' AND p2p_orders.delivery_on = ?"
            " ORDER BY p2p_orders.price_micro, p2p_orders.code",
            (community["id"], day),
        )
        bids = store.fetch_all(
            "SELECT p2p_orders.* FROM p2p_orders JOIN p2p_members"
            " ON p2p_members.id = p2p_orders.member_id"
            " WHERE p2p_members.community_id = ? AND p2p_orders.side = 'buy'"
            " AND p2p_orders.status = 'open' AND p2p_orders.delivery_on = ?"
            " ORDER BY p2p_orders.price_micro DESC, p2p_orders.code",
            (community["id"], day),
        )
        remaining = {
            int(order["id"]): int(order["quantity_wh"]) - filled_wh(store, order["id"])
            for order in (*offers, *bids)
        }
        trades: list[Payload] = []
        for bid in bids:
            for offer in offers:
                bid_left = remaining[int(bid["id"])]
                offer_left = remaining[int(offer["id"])]
                if bid_left <= 0 or offer_left <= 0:
                    continue
                if bid["member_id"] == offer["member_id"]:
                    continue
                if int(bid["price_micro"]) < int(offer["price_micro"]):
                    continue
                if int(bid["start_hour"]) >= int(offer["end_hour"]) or int(
                    offer["start_hour"]
                ) >= int(bid["end_hour"]):
                    continue
                quantity = min(bid_left, offer_left)
                if quantity < int(offer["min_quantity_wh"]) or quantity < int(
                    bid["min_quantity_wh"]
                ):
                    continue
                price = _clearing_price(
                    str(community["pricing_model"]),
                    int(offer["price_micro"]),
                    int(bid["price_micro"]),
                )
                code = f"{prefix}-{len(trades) + 1:03d}"
                entity.create_row(
                    store,
                    actor,
                    table="p2p_trades",
                    label="trade",
                    values={
                        "code": code,
                        "community_id": community["id"],
                        "offer_id": offer["id"],
                        "bid_id": bid["id"],
                        "quantity_wh": quantity,
                        "price_micro": price,
                        "delivery_on": day,
                        "status": "matched",
                        "delivered_wh": None,
                        "delivered_by": None,
                        "delivered_on": None,
                        "cancelled_by": None,
                        "cancelled_on": None,
                        "created_by": actor,
                        "note": "",
                    },
                    audit_action="p2ptrade.match",
                    entity="p2p_trade",
                    detail=f"{offer['code']} x {bid['code']}",
                    present_row=lambda s, c: get_trade(s, c),
                )
                remaining[int(bid["id"])] -= quantity
                remaining[int(offer["id"])] -= quantity
                _refresh_order_status(store, actor, offer["id"])
                _refresh_order_status(store, actor, bid["id"])
                trades.append(get_trade(store, code))
        return {
            "community": community_code,
            "delivery_on": day,
            "matched_count": len(trades),
            "matched_wh": sum(int(trade["quantity_wh"]) for trade in trades),
            "matched_value_cents": sum(int(trade["value_cents"]) for trade in trades),
            "trades": trades,
        }


def set_trade_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    delivered_wh: int | None = None,
) -> Payload:
    target = validate.require_choice(status, TRADE_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = trade_row(store, code)
        entity.check_transition("trade", code, str(row["status"]), target, TRADE_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "delivered":
            if delivered_wh is None:
                raise errors.ValidationError(
                    "delivered quantity is required to deliver a trade",
                    code="delivered_quantity_required",
                )
            require_positive(delivered_wh, "delivered_quantity")
            if delivered_wh > int(row["quantity_wh"]):
                raise errors.ValidationError(
                    "delivered quantity exceeds the matched quantity",
                    code="delivered_exceeds_matched",
                )
            if day < str(row["delivery_on"]):
                raise errors.ValidationError(
                    f"delivery cannot precede the delivery day {row['delivery_on']}",
                    code="delivered_before_day",
                )
            extra = {"delivered_wh": delivered_wh, "delivered_by": actor, "delivered_on": day}
        if target == "cancelled":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"trade {code} was matched by {actor}; a second person must cancel it",
            )
            for table, label in (
                ("p2p_settlements", "settlement"),
                ("p2p_disputes", "dispute"),
            ):
                found = store.fetch_one(
                    f"SELECT code FROM {table} WHERE trade_id = ?"  # noqa: S608
                    " ORDER BY code LIMIT 1",
                    (row["id"],),
                )
                if found is not None:
                    raise errors.ConflictError(
                        f"trade {code} already has {label} {found['code']}",
                        code="trade_has_dependents",
                    )
            extra = {"cancelled_by": actor, "cancelled_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="p2p_trades",
            label="trade",
            row=row,
            target=target,
            transitions=TRADE_TRANSITIONS,
            audit_action="p2ptrade.status",
            entity="p2p_trade",
            extra=extra,
        )
        if target == "cancelled":
            _refresh_order_status(store, actor, row["offer_id"])
            _refresh_order_status(store, actor, row["bid_id"])
        return get_trade(store, code)


def require_trade_for_settlement(store: Store, trade_code: str) -> Row:
    """Delivered trade row, or the typed reason it cannot settle."""
    row = trade_row(store, trade_code)
    if row["status"] == "cancelled":
        raise errors.ConflictError(f"trade {trade_code} is cancelled", code="trade_cancelled")
    if row["status"] != "delivered":
        raise errors.ConflictError(
            f"trade {trade_code} is {row['status']}; settlement needs a delivered trade",
            code="trade_not_delivered",
        )
    return row

