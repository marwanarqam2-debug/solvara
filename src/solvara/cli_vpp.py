"""CLI for virtual power plant aggregation operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import vpp_availability as availability
from solvara import vpp_baselines as baselines
from solvara import vpp_dispatch as dispatch
from solvara import vpp_enrollments as enrollments
from solvara import vpp_market as market
from solvara import vpp_portfolios as portfolios
from solvara import vpp_reports as reports
from solvara import vpp_settlements as settlements
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
energy, money, percent, power, price = _cf.energy, _cf.money, _cf.percent, _cf.power, _cf.price
lines_report_command = _cf.lines_report_command

_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_SITE_REQ, _SITE_FILTER = _cf.SITE_FIELD, _cf.SITE_FILTER_FIELD
_PORTFOLIO_REQ, _PORTFOLIO_FILTER = _cf.ref_fields("portfolio")
_ASSET_REQ, _ASSET_FILTER = _cf.ref_fields("asset")
_ENROLLMENT_REQ, _ENROLLMENT_FILTER = _cf.ref_fields("enrollment")

_portfolio_lines = _cf.report_lines(
    "{portfolio_count} portfolios as of {as_of}: {active_count} active, "
    "capacity {active_capacity_w} W of {target_capacity_w} W target, "
    "{below_target_count} below target, {failed_signals} failed signals",
    (
        "portfolios",
        [
            "portfolio",
            "site",
            "market_zone",
            "status",
            "active_capacity_w",
            "target_cover_bp",
            "meets_target",
            "failed_signals",
        ],
    ),
)
_dispatch_lines = _cf.report_lines(
    "{signal_count} signals as of {as_of}: {completed_count} completed, "
    "{failed_count} failed, performance {overall_performance_bp} bp, "
    "{below_target_count} below target, {overdue_open_count} overdue open",
    (
        "signals",
        [
            "signal",
            "portfolio",
            "kind",
            "dispatch_on",
            "status",
            "performance_bp",
            "below_target",
        ],
    ),
)
_market_lines = _cf.report_lines(
    "{bid_count} bids as of {as_of}: {accepted_count} accepted worth "
    "{accepted_value_cents} cents, {settled_count} settlements net "
    "{settled_net_cents} cents, {unsettled_accepted_count} unsettled",
    (
        "bids",
        [
            "bid",
            "portfolio",
            "market",
            "delivery_on",
            "status",
            "acceptance_bp",
            "accepted_value_cents",
        ],
    ),
)


_availability_lines = _cf.report_lines(
    "{declaration_count} declarations as of {as_of}: {verified_count} verified, "
    "available {available_power_w} W of {contracted_power_w} W contracted, "
    "{below_target_count} below target, {overdue_unverified_count} overdue unverified",
    (
        "declarations",
        [
            "declaration",
            "portfolio",
            "asset",
            "declared_on",
            "status",
            "availability_bp",
            "below_target",
        ],
    ),
)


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
    _cf.register_group(
        sub,
        "vppbaseline",
        "performance baseline",
        "vpp_baseline",
        [
            "code",
            "portfolio",
            "baseline_on",
            "method",
            "baseline_power_kw",
            "confidence_percent",
            "low_confidence",
            "status",
        ],
        add=(
            baselines.add_baseline,
            (
                _F("code"),
                _PORTFOLIO_REQ,
                _F("--baseline-on", **REQ),
                _F("--method", choices=baselines.BASELINE_METHODS, **REQ),
                _F(
                    "--baseline-power-kw",
                    kw="baseline_power_w",
                    conv=power("baseline_power"),
                    **REQ,
                ),
                _F("--sample-count", type=int, **REQ),
                _F(
                    "--confidence-percent",
                    kw="confidence_bp",
                    conv=percent("confidence"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PORTFOLIO_FILTER,
            _F("--status", choices=baselines.BASELINE_STATUSES),
            _F("--method", choices=baselines.BASELINE_METHODS),
        ),
        get_one=baselines.get_baseline,
        list_fn=baselines.list_baselines,
        status=(baselines.set_baseline_status, baselines.BASELINE_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "vppavailability",
        "availability declaration",
        "vpp_availability",
        [
            "code",
            "enrollment",
            "portfolio",
            "asset",
            "declared_on",
            "available_power_kw",
            "availability_bp",
            "fully_available",
            "status",
        ],
        add=(
            availability.add_availability,
            (
                _F("code"),
                _ENROLLMENT_REQ,
                _F("--declared-on", **REQ),
                _F(
                    "--available-power-kw",
                    kw="available_power_w",
                    conv=power("available_power"),
                    **REQ,
                ),
                _F(
                    "--available-energy-kwh",
                    kw="available_energy_wh",
                    conv=_cf.opt(energy("available_energy"), 0),
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _ENROLLMENT_FILTER,
            _PORTFOLIO_FILTER,
            _F("--status", choices=availability.AVAILABILITY_STATUSES),
        ),
        get_one=availability.get_availability,
        list_fn=availability.list_availability,
        list_key="vpp_availabilities",
        status=(
            availability.set_availability_status,
            availability.AVAILABILITY_STATUSES,
            (_ON,),
        ),
        extra=(
            lines_report_command(
                "report",
                "declared availability against contracted capacity and target",
                "vpp_availability_report",
                reports.availability_report,
                (_F("--as-of"),),
                _availability_lines,
                negative="has_availability_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "vppsettlement",
        "VPP settlement",
        "vpp_settlement",
        [
            "code",
            "portfolio",
            "period_start",
            "period_end",
            "delivered_energy_kwh",
            "gross_usd",
            "net_usd",
            "status",
        ],
        add=(
            settlements.add_settlement,
            (
                _F("code"),
                _PORTFOLIO_REQ,
                _F("--period-start", **REQ),
                _F("--period-end", **REQ),
                _F(
                    "--delivered-energy-kwh",
                    kw="delivered_energy_wh",
                    conv=energy("delivered_energy"),
                    **REQ,
                ),
                _F(
                    "--energy-price-usd-per-kwh",
                    kw="energy_price_micro_cents_per_kwh",
                    conv=price("energy_price"),
                    **REQ,
                ),
                _F(
                    "--capacity-payment-usd",
                    kw="capacity_payment_cents",
                    conv=money("capacity_payment"),
                    **REQ,
                ),
                _F(
                    "--penalty-usd",
                    kw="penalty_cents",
                    conv=_cf.opt(money("penalty"), 0),
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PORTFOLIO_FILTER,
            _F("--status", choices=settlements.SETTLEMENT_STATUSES),
        ),
        get_one=settlements.get_settlement,
        list_fn=settlements.list_settlements,
        status=(settlements.set_settlement_status, settlements.SETTLEMENT_STATUSES, (_ON,)),
    )
