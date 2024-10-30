"""CLI for virtual power plant aggregation operations.

Field specs live in cli_vpp_fields; the remaining command
groups register from cli_vpp_ops, in the original order.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import vpp_dispatch as dispatch
from solvara import vpp_enrollments as enrollments
from solvara import vpp_market as market
from solvara import vpp_portfolios as portfolios
from solvara import vpp_reports as reports
from solvara.cli_common import SubParsers
from solvara.cli_vpp_fields import (
    _ASSET_FILTER,
    _ASSET_REQ,
    _F,
    _NOTE,
    _ON,
    _PORTFOLIO_FILTER,
    _PORTFOLIO_REQ,
    _SITE_FILTER,
    _SITE_REQ,
    REQ,
    _dispatch_lines,
    _market_lines,
    _portfolio_lines,
    energy,
    lines_report_command,
    percent,
    power,
    price,
)
from solvara.cli_vpp_ops import register_ops


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "vppportfolio",
        "VPP portfolio",
        "vpp_portfolio",
        [
            "code",
            "site",
            "name",
            "market_zone",
            "kind",
            "active_capacity_kw",
            "target_cover_bp",
            "meets_target",
            "status",
        ],
        add=(
            portfolios.add_portfolio,
            (
                _F("code"),
                _SITE_REQ,
                _F("--name", **REQ),
                _F("--market-zone", **REQ),
                _F("--kind", choices=portfolios.PORTFOLIO_KINDS, **REQ),
                _F(
                    "--target-capacity-kw",
                    kw="target_capacity_w",
                    conv=power("target_capacity"),
                    **REQ,
                ),
                _F(
                    "--max-capacity-kw",
                    kw="max_capacity_w",
                    conv=power("max_capacity"),
                    **REQ,
                ),
                _F("--response-time-seconds", type=int, **REQ),
                _F(
                    "--availability-target-percent",
                    kw="availability_target_bp",
                    conv=percent("availability_target"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _SITE_FILTER,
            _F("--status", choices=portfolios.PORTFOLIO_STATUSES),
            _F("--kind", choices=portfolios.PORTFOLIO_KINDS),
            _F("--market-zone"),
        ),
        get_one=portfolios.get_portfolio,
        list_fn=portfolios.list_portfolios,
        status=(portfolios.set_portfolio_status, portfolios.PORTFOLIO_STATUSES, (_ON,)),
        extra=(
            lines_report_command(
                "report",
                "capacity against target, enrollment and dispatch position",
                "vpp_portfolio_report",
                reports.portfolio_report,
                (_SITE_FILTER, _F("--as-of")),
                _portfolio_lines,
                negative="has_portfolio_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "vppenrollment",
        "VPP enrollment",
        "vpp_enrollment",
        [
            "code",
            "portfolio",
            "asset",
            "contracted_power_kw",
            "contracted_energy_kwh",
            "starts_on",
            "ends_on",
            "status",
        ],
        add=(
            enrollments.add_enrollment,
            (
                _F("code"),
                _PORTFOLIO_REQ,
                _ASSET_REQ,
                _F(
                    "--contracted-power-kw",
                    kw="contracted_power_w",
                    conv=power("contracted_power"),
                    **REQ,
                ),
                _F(
                    "--contracted-energy-kwh",
                    kw="contracted_energy_wh",
                    conv=_cf.opt(energy("contracted_energy"), 0),
                ),
                _F("--starts-on", **REQ),
                _F("--ends-on", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PORTFOLIO_FILTER,
            _ASSET_FILTER,
            _F("--status", choices=enrollments.ENROLLMENT_STATUSES),
        ),
        get_one=enrollments.get_enrollment,
        list_fn=enrollments.list_enrollments,
        status=(enrollments.set_enrollment_status, enrollments.ENROLLMENT_STATUSES, ()),
    )
    _cf.register_group(
        sub,
        "vppdispatch",
        "dispatch signal",
        "vpp_dispatch_signal",
        [
            "code",
            "portfolio",
            "kind",
            "dispatch_on",
            "requested_power_kw",
            "delivered_power_kw",
            "performance_bp",
            "status",
        ],
        add=(
            dispatch.add_signal,
            (
                _F("code"),
                _PORTFOLIO_REQ,
                _F("--kind", choices=dispatch.SIGNAL_KINDS, **REQ),
                _F("--dispatch-on", **REQ),
                _F("--start-minute", type=int, **REQ),
                _F("--duration-minutes", type=int, **REQ),
                _F(
                    "--requested-power-kw",
                    kw="requested_power_w",
                    conv=power("requested_power"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PORTFOLIO_FILTER,
            _F("--status", choices=dispatch.SIGNAL_STATUSES),
            _F("--kind", choices=dispatch.SIGNAL_KINDS),
        ),
        get_one=dispatch.get_signal,
        list_fn=dispatch.list_signals,
        status=(
            dispatch.set_signal_status,
            dispatch.SIGNAL_STATUSES,
            (
                _ON,
                _F(
                    "--delivered-power-kw",
                    kw="delivered_power_w",
                    conv=_cf.opt(power("delivered_power"), None),
                ),
                _F(
                    "--delivered-energy-kwh",
                    kw="delivered_energy_wh",
                    conv=_cf.opt(energy("delivered_energy"), None),
                ),
            ),
        ),
        extra=(
            lines_report_command(
                "report",
                "dispatch performance against availability target and baseline",
                "vpp_dispatch_report",
                reports.dispatch_report,
                (_F("--as-of"),),
                _dispatch_lines,
                negative="has_dispatch_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "vppbid",
        "market bid",
        "vpp_market_bid",
        [
            "code",
            "portfolio",
            "market",
            "delivery_on",
            "offered_power_kw",
            "accepted_power_kw",
            "acceptance_bp",
            "status",
        ],
        add=(
            market.add_bid,
            (
                _F("code"),
                _PORTFOLIO_REQ,
                _F("--market", choices=market.MARKETS, **REQ),
                _F("--delivery-on", **REQ),
                _F("--start-minute", type=int, **REQ),
                _F("--duration-minutes", type=int, **REQ),
                _F(
                    "--offered-power-kw",
                    kw="offered_power_w",
                    conv=power("offered_power"),
                    **REQ,
                ),
                _F(
                    "--price-usd-per-kwh",
                    kw="price_micro_cents_per_kwh",
                    conv=price("price"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PORTFOLIO_FILTER,
            _F("--status", choices=market.BID_STATUSES),
            _F("--market", choices=market.MARKETS),
        ),
        get_one=market.get_bid,
        list_fn=market.list_bids,
        status=(
            market.set_bid_status,
            market.BID_STATUSES,
            (
                _ON,
                _F(
                    "--accepted-power-kw",
                    kw="accepted_power_w",
                    conv=_cf.opt(power("accepted_power"), None),
                ),
            ),
        ),
        extra=(
            lines_report_command(
                "report",
                "bid acceptance and settlement position",
                "vpp_market_report",
                reports.market_report,
                (_F("--as-of"),),
                _market_lines,
                negative="has_market_concern",
            ),
        ),
    )
    register_ops(sub)
