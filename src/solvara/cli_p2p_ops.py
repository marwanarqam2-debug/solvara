"""CLI for peer-to-peer trades, settlements and disputes.

Split from cli_p2p at the trade seam; cli_p2p.register calls
register() here after the community/member/order groups, so the
command surface is unchanged.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import p2p_settlement as settlement
from solvara import p2p_trades as trades
from solvara.cli_common import SubParsers, command_group

_F = _cf.field
REQ = _cf.REQ
energy, money, opt = _cf.energy, _cf.money, _cf.opt
opt_money, or_empty = _cf.opt_money, _cf.or_empty

_NOTE = _F("--note", conv=or_empty)
_ON = _F("--on")
_COMMUNITY_REQ, _COMMUNITY_FILTER = _cf.ref_fields("community")
_TRADE_REQ, _TRADE_FILTER = _cf.ref_fields("trade")


def register(sub: SubParsers) -> None:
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
