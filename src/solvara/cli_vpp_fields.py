"""Shared field declarations and report lines for the VPP CLI.

Split from ``cli_vpp`` so the portfolio/enrollment/dispatch groups
there and the market/baseline/availability/settlement groups in
``cli_vpp_market`` declare their fields from one place instead of
copying field specs between registrar modules.
"""

from __future__ import annotations

from solvara import cli_fields as _cf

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
