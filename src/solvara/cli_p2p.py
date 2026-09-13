"""CLI for peer-to-peer energy trading communities."""

from __future__ import annotations  # noqa: I001


from solvara import cli_fields as _cf
from solvara import cli_p2p_ops
from solvara import p2p_communities as communities
from solvara import p2p_members as members
from solvara import p2p_pricing as pricing
from solvara import p2p_reports as reports
from solvara.cli_common import SubParsers

from solvara.cli_p2p_fields import (
    _F as _F,
    REQ as REQ,
    energy as energy,
    money as money,
    opt as opt,
    opt_money as opt_money,
    or_empty as or_empty,
    percent as percent,
    power as power,
    price as price,
    lines_report_command as lines_report_command,
    _NOTE as _NOTE,
    _ON as _ON,
    _SITE_REQ as _SITE_REQ,
    _SITE_FILTER as _SITE_FILTER,
    _COMMUNITY_REQ as _COMMUNITY_REQ,
    _COMMUNITY_FILTER as _COMMUNITY_FILTER,
    _MEMBER_REQ as _MEMBER_REQ,
    _MEMBER_FILTER as _MEMBER_FILTER,
    _TRADE_REQ as _TRADE_REQ,
    _TRADE_FILTER as _TRADE_FILTER,
    _community_lines as _community_lines,
    _member_lines as _member_lines,
    _side_get as _side_get,
    _side_status as _side_status,
    _order_group as _order_group,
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
    cli_p2p_ops.register(sub)
