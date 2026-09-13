"""CLI for peer-to-peer energy trading communities.

Split from ``cli_p2p`` at the head seam: field specs and report-line declarations
live here; mutations stay in ``cli_p2p``, which
import surface.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import cli_fields as _cf
from solvara import errors
from solvara import p2p_orders as orders
from solvara.cli_common import SubParsers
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
