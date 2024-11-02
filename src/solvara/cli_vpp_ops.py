"""Remaining virtual power plant CLI command groups.

Split from cli_vpp.py at the command-group seam; registered
by cli_vpp.register after its own groups, preserving order.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import vpp_availability as availability
from solvara import vpp_baselines as baselines
from solvara import vpp_reports as reports
from solvara import vpp_settlements as settlements
from solvara.cli_common import SubParsers
from solvara.cli_vpp_fields import (
    _ENROLLMENT_FILTER,
    _ENROLLMENT_REQ,
    _F,
    _NOTE,
    _ON,
    _PORTFOLIO_FILTER,
    _PORTFOLIO_REQ,
    REQ,
    _availability_lines,
    energy,
    lines_report_command,
    money,
    percent,
    power,
    price,
)


def register_ops(sub: SubParsers) -> None:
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
