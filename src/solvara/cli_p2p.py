"""CLI for peer-to-peer energy trading communities."""

from __future__ import annotations

from collections.abc import Callable

from solvara import cli_fields as _cf
from solvara import errors
from solvara import p2p_communities as communities
from solvara import p2p_members as members
from solvara import p2p_orders as orders
from solvara import p2p_pricing as pricing
from solvara import p2p_reports as reports
from solvara import p2p_settlement as settlement
from solvara import p2p_trades as trades
from solvara.cli_common import SubParsers, command_group
from solvara.render import Payload
from solvara.store import Store

_F = _cf.field
REQ = _cf.REQ
energy, money, opt = _cf.energy, _cf.money, _cf.opt
opt_money, or_empty, percent, power, price = (
    _cf.opt_money,
    _cf.or_empty,
    _cf.percent,
    _cf.power,
    _cf.price,
)
lines_report_command = _cf.lines_report_command

_NOTE = _F("--note", conv=or_empty)
_ON = _F("--on")
_SITE_REQ, _SITE_FILTER = _cf.ref_fields("site")
_COMMUNITY_REQ, _COMMUNITY_FILTER = _cf.ref_fields("community")
_MEMBER_REQ, _MEMBER_FILTER = _cf.ref_fields("member")
_TRADE_REQ, _TRADE_FILTER = _cf.ref_fields("trade")

_community_lines = _cf.report_lines(
    "{community_count} trading communities as of {as_of}: traded {traded_wh} Wh, "
    "paid {paid_cents} cents, fees {fee_cents} cents, unpaid {unpaid_cents} cents, "
    "overdue {overdue_cents} cents, {open_dispute_count} open disputes",
    (
        "communities",
        [
            "community",
            "status",
            "pricing_model",
            "active_members",
            "open_orders",
            "traded_wh",
            "avg_price_micro",
            "unpaid_cents",
            "overdue_cents",
            "open_disputes",
        ],
    ),
)
_member_lines = _cf.report_lines(
    "{member_count} members as of {as_of}: bought {bought_wh} Wh, sold {sold_wh} Wh, "
    "paid {paid_cents} cents, received {received_cents} cents, "
    "unpaid {unpaid_cents} cents, overdue {overdue_cents} cents",
    (
        "members",
        [
            "member",
            "community",
            "role",
            "status",
            "bought_wh",
            "sold_wh",
            "unpaid_cents",
            "overdue_cents",
            "exposure_cents",
            "credit_limit_cents",
        ],
    ),
)


def _side_get(side: str, label: str) -> Callable[[Store, str], Payload]:
    def get_one(store: Store, code: str) -> Payload:
        row = orders.order_row(store, code)
        if row["side"] != side:
            raise errors.NotFoundError(f"{label} not found: {code}", code="order_not_found")
        return orders.get_order(store, code)

    return get_one


def _side_status(side: str, label: str) -> Callable[..., Payload]:
    def set_status(
        store: Store, actor: str, code: str, status: str, *, on: str | None = None
    ) -> Payload:
        row = orders.order_row(store, code)
        if row["side"] != side:
            raise errors.NotFoundError(f"{label} not found: {code}", code="order_not_found")
        return orders.set_order_status(store, actor, code, status, on=on)

    return set_status


def _order_group(sub: SubParsers, name: str, label: str, side: str) -> None:
    _cf.register_group(
        sub,
        name,
        label,
        f"p2p_{label}",
        [
            "code",
            "member",
            "community",
            "delivery_on",
            "quantity_wh",
            "filled_wh",
            "remaining_wh",
            "price_micro",
            "status",
        ],
        add=(
            orders.add_order,
            (
                _F("code"),
                _MEMBER_REQ,
                _cf.const("side", side),
                _F("--delivery-on", **REQ),
                _F("--start-hour", type=int, **REQ),
                _F("--end-hour", type=int, **REQ),
                _F("--quantity-kwh", kw="quantity_wh", conv=energy("quantity"), **REQ),
                _F(
                    "--min-quantity-kwh",
                    kw="min_quantity_wh",
                    conv=energy("min_quantity"),
                    **REQ,
                ),
                _F(
                    "--price-usd-per-kwh",
                    kw="price_micro",
                    conv=price("price"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.const("side", side),
            _MEMBER_FILTER,
            _COMMUNITY_FILTER,
            _F("--status", choices=orders.ORDER_STATUSES),
        ),
        get_one=_side_get(side, label),
        list_fn=orders.list_orders,
        status=(_side_status(side, label), orders.MANUAL_ORDER_STATUSES, (_ON,)),
        list_key=f"p2p_{label}s",
    )


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "p2pcommunity",
        "trading community",
        "p2p_community",
        [
            "code",
            "site",
            "name",
            "pricing_model",
            "status",
            "active_members",
            "open_orders",
            "traded_wh",
            "unpaid_cents",
        ],
        add=(
            communities.add_community,
            (
                _F("code"),
                _SITE_REQ,
                _F("--name", **REQ),
                _F("--pricing-model", choices=communities.PRICING_MODELS, **REQ),
                _F(
                    "--floor-price-usd-per-kwh",
                    kw="floor_price_micro",
                    conv=price("floor_price"),
                    **REQ,
                ),
                _F(
                    "--ceiling-price-usd-per-kwh",
                    kw="ceiling_price_micro",
                    conv=price("ceiling_price"),
                    **REQ,
                ),
                _F(
                    "--platform-fee-percent",
                    kw="platform_fee_bp",
                    conv=percent("platform_fee"),
                    **REQ,
                ),
                _F("--max-members", type=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _SITE_FILTER,
            _F("--status", choices=communities.COMMUNITY_STATUSES),
            _F("--pricing-model", choices=communities.PRICING_MODELS),
        ),
        get_one=communities.get_community,
        list_fn=communities.list_communities,
        status=(
            communities.set_community_status,
            communities.COMMUNITY_STATUSES,
            (_ON,),
        ),
        list_key="p2p_communities",
        extra=(
            lines_report_command(
                "report",
                "community trading, settlement and dispute position",
                "p2p_community_report",
                reports.community_report,
                (_COMMUNITY_FILTER, _F("--as-of")),
                _community_lines,
                negative="has_community_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "p2pmember",
        "community member",
        "p2p_member",
        [
            "code",
            "community",
            "name",
            "kind",
            "role",
            "status",
            "bought_wh",
            "sold_wh",
            "unpaid_cents",
        ],
        add=(
            members.add_member,
            (
                _F("code"),
                _COMMUNITY_REQ,
                _F("--name", **REQ),
                _F("--kind", choices=members.MEMBER_KINDS, **REQ),
                _F("--role", choices=members.MEMBER_ROLES, **REQ),
                _F(
                    "--credit-limit-usd", kw="credit_limit_cents", conv=money("credit_limit"), **REQ
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _COMMUNITY_FILTER,
            _F("--status", choices=members.MEMBER_STATUSES),
            _F("--role", choices=members.MEMBER_ROLES),
            _F("--kind", choices=members.MEMBER_KINDS),
        ),
        get_one=members.get_member,
        list_fn=members.list_members,
        status=(members.set_member_status, members.MEMBER_STATUSES, (_ON,)),
        extra=(
            lines_report_command(
                "statement",
                "member bought/sold energy and money position",
                "p2p_member_statement",
                reports.member_statement,
                (_COMMUNITY_FILTER, _F("--as-of")),
                _member_lines,
                negative="has_member_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "p2pmeter",
        "member meter",
        "p2p_member_meter",
        ["code", "member", "community", "name", "direction", "capacity_w", "status"],
        add=(
            members.add_meter,
            (
                _F("code"),
                _MEMBER_REQ,
                _F("--name", **REQ),
                _F("--direction", choices=members.METER_DIRECTIONS, **REQ),
                _F("--capacity-kw", kw="capacity_w", conv=power("capacity"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _MEMBER_FILTER,
            _COMMUNITY_FILTER,
            _F("--status", choices=members.METER_STATUSES),
            _F("--direction", choices=members.METER_DIRECTIONS),
        ),
        get_one=members.get_meter,
        list_fn=members.list_meters,
        status=(members.set_meter_status, members.METER_STATUSES, (_ON,)),
        list_key="p2p_member_meters",
    )
    _cf.register_group(
        sub,
        "p2pprice",
        "reference price",
        "p2p_price_record",
        [
            "code",
            "community",
            "effective_on",
            "reference_price_micro",
            "source",
            "status",
            "band_position_bp",
        ],
        add=(
            pricing.add_price,
            (
                _F("code"),
                _COMMUNITY_REQ,
                _F("--effective-on", **REQ),
                _F(
                    "--reference-price-usd-per-kwh",
                    kw="reference_price_micro",
                    conv=price("reference_price"),
                    **REQ,
                ),
                _F("--source", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _COMMUNITY_FILTER,
            _F("--status", choices=pricing.PRICE_STATUSES),
        ),
        get_one=pricing.get_price,
        list_fn=pricing.list_prices,
        status=(pricing.set_price_status, pricing.PRICE_STATUSES, (_ON,)),
        list_key="p2p_price_records",
    )
    _order_group(sub, "p2poffer", "offer", "sell")
    _order_group(sub, "p2pbid", "bid", "buy")
    command_group(
        sub,
        "p2ptrade",
        "trade",
        (
            _cf.entity_command(
                "match",
                "run matching over the open book for a delivery day",
                "p2p_match",
                [
                    "community",
                    "delivery_on",
                    "matched_count",
                    "matched_wh",
                    "matched_value_cents",
                ],
                trades.match_orders,
                (_F("code_prefix"), _COMMUNITY_REQ, _F("--delivery-on", **REQ)),
            ),
            _cf.list_command(
                "list",
                "list trades",
                "p2p_trades",
                [
                    "code",
                    "community",
                    "offer",
                    "bid",
                    "seller",
                    "buyer",
                    "quantity_wh",
                    "price_micro",
                    "delivery_on",
                    "status",
                    "value_cents",
                ],
                trades.list_trades,
                (
                    _COMMUNITY_FILTER,
                    _F("--seller", kw="seller_code"),
                    _F("--buyer", kw="buyer_code"),
                    _F("--status", choices=trades.TRADE_STATUSES),
                ),
            ),
            _cf.read_command(
                "show",
                "show one trade",
                "p2p_trade",
                [
                    "code",
                    "community",
                    "offer",
                    "bid",
                    "seller",
                    "buyer",
                    "quantity_wh",
                    "price_micro",
                    "delivery_on",
                    "status",
                    "delivered_wh",
                    "value_cents",
                ],
                trades.get_trade,
                _cf.CODE_ONLY_FIELDS,
            ),
            _cf.status_leaf(
                "status",
                "/".join(trades.TRADE_STATUSES),
                "p2p_trade",
                trades.set_trade_status,
                trades.TRADE_STATUSES,
                (
                    _ON,
                    _F(
                        "--delivered-kwh",
                        kw="delivered_wh",
                        conv=opt(energy("delivered_quantity"), None),
                    ),
                ),
            ),
        ),
    )
    _cf.register_group(
        sub,
        "p2psettlement",
        "settlement",
        "p2p_settlement",
        [
            "code",
            "trade",
            "community",
            "seller",
            "buyer",
            "due_on",
            "amount_cents",
            "fee_cents",
            "net_cents",
            "status",
            "overdue",
        ],
        add=(
            settlement.add_settlement,
            (_F("code"), _TRADE_REQ, _F("--due-on", **REQ), _NOTE),
        ),
        list_filters=(
            _TRADE_FILTER,
            _COMMUNITY_FILTER,
            _F("--buyer", kw="buyer_code"),
            _F("--seller", kw="seller_code"),
            _F("--status", choices=settlement.SETTLEMENT_STATUSES),
        ),
        get_one=settlement.get_settlement,
        list_fn=settlement.list_settlements,
        status=(
            settlement.set_settlement_status,
            settlement.SETTLEMENT_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "p2pdispute",
        "dispute",
        "p2p_dispute",
        [
            "code",
            "trade",
            "community",
            "kind",
            "claimed_cents",
            "status",
            "resolution_cents",
        ],
        add=(
            settlement.add_dispute,
            (
                _F("code"),
                _TRADE_REQ,
                _F("--kind", choices=settlement.DISPUTE_KINDS, **REQ),
                _F("--claimed-usd", kw="claimed_cents", conv=money("claimed"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _TRADE_FILTER,
            _COMMUNITY_FILTER,
            _F("--status", choices=settlement.DISPUTE_STATUSES),
            _F("--kind", choices=settlement.DISPUTE_KINDS),
        ),
        get_one=settlement.get_dispute,
        list_fn=settlement.list_disputes,
        status=(
            settlement.set_dispute_status,
            settlement.DISPUTE_STATUSES,
            (
                _ON,
                _F(
                    "--resolution-usd",
                    kw="resolution_cents",
                    conv=opt_money("resolution"),
                ),
            ),
        ),
    )
