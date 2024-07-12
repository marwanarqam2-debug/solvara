"""Offers and bids on a trading community's order book.

One register carries both sides: an offer promises export energy,
a bid promises to take import energy, each for a delivery day and
hour window at an exact price inside the community band. Drafts
may be prepared while a member is invited, but opening re-checks
everything live: member and community active, role allows the
side, an active meter covers the direction and could carry the
quantity inside the window, and a bid's remaining value plus the
member's unpaid settlements stays inside their credit limit.
Filled quantity is derived from matched trades, never a counter;
``filled`` is reached only through matching, never by hand.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.p2p_communities import community_row
from solvara.p2p_members import member_row
from solvara.p2p_meters import covering_meter
from solvara.p2p_pricing import deviation_bp, reference_price
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import energy_value_cents, ratio_bp, require_positive

ORDER_SIDES = ("sell", "buy")
ORDER_STATUSES = ("draft", "open", "filled", "cancelled", "expired")
MANUAL_ORDER_STATUSES = ("draft", "open", "cancelled", "expired")
ORDER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("open", "cancelled"),
    "open": ("cancelled", "expired"),
    "filled": (),
    "cancelled": (),
    "expired": (),
}
_SIDE_DIRECTION = {"sell": "export", "buy": "import"}
_SIDE_ROLE = {"sell": "consumer", "buy": "producer"}

_ORDER_SELECT = (
    "SELECT p2p_orders.*, p2p_members.code AS member_code,"
    " p2p_members.status AS member_status, p2p_members.role AS member_role,"
    " p2p_members.credit_limit_cents AS credit_limit_cents,"
    " p2p_communities.code AS community_code,"
    " p2p_communities.id AS community_id,"
    " p2p_communities.status AS community_status,"
    " p2p_communities.floor_price_micro AS floor_price_micro,"
    " p2p_communities.ceiling_price_micro AS ceiling_price_micro"
    " FROM p2p_orders"
    " JOIN p2p_members ON p2p_members.id = p2p_orders.member_id"
    " JOIN p2p_communities ON p2p_communities.id = p2p_members.community_id"
)
_ORDER_SPEC: entity.Spec = (
    "code",
    ("member", "member_code"),
    ("community", "community_code"),
    "side",
    "delivery_on",
    "start_hour",
    "end_hour",
    "quantity_wh",
    entity.kwh_field("quantity_kwh", "quantity_wh"),
    "min_quantity_wh",
    "price_micro",
    entity.price_field("price_usd_per_kwh", "price_micro"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
order_row = entity.row_lookup(_ORDER_SELECT, "p2p_orders", "order")


def filled_wh(store: Store, order_id: object) -> int:
    """Watt-hours matched against an order by live trades."""
    row = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(quantity_wh), 0) AS filled FROM p2p_trades"
            " WHERE (offer_id = ? OR bid_id = ?) AND status != 'cancelled'",
            (order_id, order_id),
        )
    )
    return int(row["filled"])


def remaining_wh(store: Store, row: Row) -> int:
    if row["status"] in ("cancelled", "expired"):
        return 0
    return int(row["quantity_wh"]) - filled_wh(store, row["id"])


def present_order(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _ORDER_SPEC)
    filled = filled_wh(store, row["id"])
    quantity = int(row["quantity_wh"])
    presented["filled_wh"] = filled
    presented["fill_bp"] = ratio_bp(filled, quantity)
    presented["remaining_wh"] = remaining_wh(store, row)
    presented["value_cents"] = energy_value_cents(quantity, int(row["price_micro"]))
    presented["remaining_value_cents"] = energy_value_cents(
        int(presented["remaining_wh"]), int(row["price_micro"])
    )
    reference = reference_price(store, row["community_id"], str(row["delivery_on"]))
    if reference is None:
        presented["reference_price_micro"] = None
        presented["deviation_bp"] = None
    else:
        presented["reference_price_micro"] = int(reference["reference_price_micro"])
        presented["deviation_bp"] = deviation_bp(
            int(row["price_micro"]), int(reference["reference_price_micro"])
        )
    return presented


get_order = entity.derived_presenter(order_row, present_order)
list_orders = entity.presenting_lister(
    "list_orders",
    _ORDER_SELECT,
    _ORDER_SPEC,
    "p2p_orders.delivery_on, p2p_orders.code",
    (
        ("member_code", "p2p_members.code", validate.optional_code),
        ("community_code", "p2p_communities.code", validate.optional_code),
        ("side", "p2p_orders.side", validate.choice_filter(ORDER_SIDES, "side")),
        ("status", "p2p_orders.status", validate.choice_filter(ORDER_STATUSES, "status")),
    ),
    get_order,
)


def _check_role_and_band(member: Row, community: Row, side: str, price_micro: int) -> None:
    if member["role"] == _SIDE_ROLE[side]:
        raise errors.ValidationError(
            f"a {member['role']}-only member cannot post a {side} order",
            code="order_role_mismatch",
        )
    if not (
        int(community["floor_price_micro"]) <= price_micro <= int(community["ceiling_price_micro"])
    ):
        raise errors.ValidationError(
            f"price is outside the {community['code']} band", code="price_outside_band"
        )


def add_order(
    store: Store,
    actor: str,
    *,
    code: str,
    member_code: str,
    side: str,
    delivery_on: str,
    start_hour: int,
    end_hour: int,
    quantity_wh: int,
    min_quantity_wh: int,
    price_micro: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    side = validate.require_choice(side, ORDER_SIDES, "side")
    day = parse_day(delivery_on, "delivery_on").isoformat()
    if not 0 <= start_hour <= 23 or not 1 <= end_hour <= 24:
        raise errors.ValidationError(
            "window hours must satisfy 0 <= start <= 23 and 1 <= end <= 24",
            code="window_out_of_range",
        )
    if end_hour <= start_hour:
        raise errors.ValidationError("window end is not after its start", code="window_inverted")
    require_positive(quantity_wh, "quantity")
    require_positive(min_quantity_wh, "min_quantity")
    if min_quantity_wh > quantity_wh:
        raise errors.ValidationError(
            "min_quantity exceeds quantity", code="min_quantity_exceeds_quantity"
        )
    require_positive(price_micro, "price")
    note = validate.optional_text(note, "note")
    with store.transaction():
        member = member_row(store, member_code)
        if member["status"] == "left":
            raise errors.ConflictError(
                f"community member {member_code} has left", code="member_left"
            )
        community = community_row(store, str(member["community_code"]))
        if community["status"] == "retired":
            raise errors.ConflictError(
                f"trading community {community['code']} is retired",
                code="community_retired",
            )
        _check_role_and_band(member, community, side, price_micro)
        return entity.create_row(
            store,
            actor,
            table="p2p_orders",
            label="order",
            values={
                "code": code,
                "member_id": member["id"],
                "side": side,
                "delivery_on": day,
                "start_hour": start_hour,
                "end_hour": end_hour,
                "quantity_wh": quantity_wh,
                "min_quantity_wh": min_quantity_wh,
                "price_micro": price_micro,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action=f"p2p{'offer' if side == 'sell' else 'bid'}.add",
            entity="p2p_order",
            detail=f"{side} for {member_code} on {day}",
            present_row=lambda s, c: get_order(s, c),
        )


def buyer_exposure_cents(store: Store, member_id: object) -> int:
    """Open-bid remaining value plus issued unpaid settlements."""
    exposure = 0
    for bid in store.fetch_all(
        "SELECT * FROM p2p_orders WHERE member_id = ? AND side = 'buy'"
        " AND status = 'open'",
        (member_id,),
    ):
        exposure += energy_value_cents(
            int(bid["quantity_wh"]) - filled_wh(store, bid["id"]),
            int(bid["price_micro"]),
        )
    row = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(p2p_settlements.amount_cents), 0) AS unpaid"
            " FROM p2p_settlements JOIN p2p_trades"
            " ON p2p_trades.id = p2p_settlements.trade_id"
            " JOIN p2p_orders ON p2p_orders.id = p2p_trades.bid_id"
            " WHERE p2p_orders.member_id = ?"
            " AND p2p_settlements.status = 'issued'",
            (member_id,),
        )
    )
    return exposure + int(row["unpaid"])


def _open_checks(store: Store, row: Row, day: str) -> None:
    if row["member_status"] != "active":
        raise errors.ConflictError(
            f"community member {row['member_code']} is {row['member_status']};"
            " orders open only for active members",
            code="member_not_active",
        )
    if row["community_status"] != "active":
        raise errors.ConflictError(
            f"trading community {row['community_code']} is {row['community_status']};"
            " orders open only in an active community",
            code="community_not_active",
        )
    if day > str(row["delivery_on"]):
        raise errors.ValidationError(
            f"delivery day {row['delivery_on']} has passed", code="delivery_day_passed"
        )
    member = member_row(store, str(row["member_code"]))
    community = community_row(store, str(row["community_code"]))
    _check_role_and_band(member, community, str(row["side"]), int(row["price_micro"]))
    direction = _SIDE_DIRECTION[str(row["side"])]
    meter = covering_meter(store, row["member_id"], direction)
    if meter is None:
        raise errors.ConflictError(
            f"member {row['member_code']} has no active {direction} meter",
            code="meter_missing",
        )
    window_hours = int(row["end_hour"]) - int(row["start_hour"])
    capacity_wh = int(meter["capacity_w"]) * window_hours
    if int(row["quantity_wh"]) > capacity_wh:
        raise errors.ValidationError(
            f"quantity exceeds meter {meter['code']} capacity of"
            f" {capacity_wh} Wh in the window",
            code="quantity_exceeds_meter_capacity",
        )
    if row["side"] == "buy":
        exposure = buyer_exposure_cents(store, row["member_id"]) + energy_value_cents(
            int(row["quantity_wh"]), int(row["price_micro"])
        )
        if exposure > int(row["credit_limit_cents"]):
            raise errors.ConflictError(
                f"bid would take member {row['member_code']} exposure to"
                f" {exposure} cents, over the credit limit of"
                f" {row['credit_limit_cents']} cents",
                code="credit_limit_exceeded",
            )


def set_order_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, MANUAL_ORDER_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = order_row(store, code)
        entity.check_transition(
            "order", code, str(row["status"]), target, ORDER_TRANSITIONS
        )

        def guard() -> None:
            if target == "open":
                _open_checks(store, row, day)
            if target == "expired" and day < str(row["delivery_on"]):
                raise errors.ConflictError(
                    f"order {code} delivers on {row['delivery_on']}"
                    " and cannot expire yet",
                    code="not_ended",
                )

        entity.apply_status_change(
            store,
            actor,
            table="p2p_orders",
            label="order",
            row=row,
            target=target,
            transitions=ORDER_TRANSITIONS,
            audit_action=f"p2p{'offer' if row['side'] == 'sell' else 'bid'}.status",
            entity="p2p_order",
            guard=guard,
        )
        return get_order(store, code)
