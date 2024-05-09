"""CLI for heat peak shaves, isolations and seasonal plans.

Split from cli_dh_ops at the planning seam, beside dh_peak and
dh_plans: meters, readings, regimes and daily records stay there.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import dh_ops, dh_reports, dh_supply
from solvara import district_heat as dh
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.cli_district_heat import (
    _CODE_ONLY,
    _NETWORK_FILTER,
    _NETWORK_REQ,
    _NOTE,
    _ON,
    _SUBSTATION_FILTER,
    _TANK_FILTER,
    _TANK_REQ,
)

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
energy, opt = _cf.energy, _cf.opt
power, tenths = _cf.power, _cf.tenths
lines_report_command = _cf.lines_report_command

_PEAK: Columns = [
    "code",
    "network",
    "tank",
    "starts_on",
    "ends_on",
    ("target_reduction_kw", "kW"),
    ("planned_kwh", "planned kWh"),
    ("actual_kwh", "actual kWh"),
    "status",
]
_ISOLATION: Columns = [
    "code",
    "network",
    "substation",
    "scope",
    "starts_on",
    "ends_on",
    "status",
]
_PLAN: Columns = [
    "code",
    "network",
    "season",
    "year",
    ("forecast_peak_kw", "peak kW"),
    "needs_storage",
    "servable",
    "status",
]

_supply_lines = _cf.report_lines(
    "{active_source_count} active heat sources, {active_capacity_w} W "
    "({waste_heat_share_bp} bp waste heat); storage fill {storage_fill_bp} bp, "
    "{open_peak_shaves} open peak shaves",
    ("by_kind", ["kind", "sources", "capacity_w", "share_bp"]),
)


def _peak_group(sub: SubParsers) -> None:
    unit = ("dh_peak_shave", _PEAK)
    command_group(
        sub,
        "dhpeakshave",
        "storage peak-shaving windows",
        (
            _E(
                "add",
                "plan a peak shave discharging a storage tank",
                *unit,
                dh_supply.add_peak,
                (
                    _F("code"),
                    _NETWORK_REQ,
                    _TANK_REQ,
                    _F("--starts-on", **REQ),
                    _F("--ends-on", **REQ),
                    _F(
                        "--target-reduction-kw",
                        kw="target_reduction_w",
                        conv=power("target_reduction"),
                        **REQ,
                    ),
                    _F("--planned-kwh", kw="planned_wh", conv=energy("planned"), **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list peak shaves",
                "dh_peak_shaves",
                _PEAK,
                dh_supply.list_peaks,
                (
                    _NETWORK_FILTER,
                    _TANK_FILTER,
                    _F("--status", choices=dh_supply.PEAK_STATUSES),
                ),
            ),
            _R("show", "show one peak shave", *unit, dh_supply.get_peak, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "planned/approved (second person)/executed (third hand)/cancelled",
                "dh_peak_shave",
                dh_supply.set_peak_status,
                dh_supply.PEAK_STATUSES,
                (_ON, _F("--actual-kwh", kw="actual_wh", conv=opt(energy("actual"), None))),
            ),
            lines_report_command(
                "report",
                "source mix, storage and peak-shave position",
                "dh_supply_report",
                dh_reports.supply_report,
                (_NETWORK_FILTER,),
                _supply_lines,
                negative="has_supply_concern",
            ),
        ),
    )


def _isolation_group(sub: SubParsers) -> None:
    unit = ("dh_isolation", _ISOLATION)
    command_group(
        sub,
        "dhisolation",
        "maintenance isolations",
        (
            _E(
                "add",
                "plan a substation or whole-network isolation",
                *unit,
                dh_ops.add_isolation,
                (
                    _F("code"),
                    _NETWORK_REQ,
                    _SUBSTATION_FILTER,
                    _F("--reason", **REQ),
                    _F("--starts-on", **REQ),
                    _F("--ends-on", **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list isolations",
                "dh_isolations",
                _ISOLATION,
                dh_ops.list_isolations,
                (
                    _NETWORK_FILTER,
                    _SUBSTATION_FILTER,
                    _F("--status", choices=dh_ops.ISOLATION_STATUSES),
                ),
            ),
            _R("show", "show one isolation", *unit, dh_ops.get_isolation, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "planned/active/completed/cancelled",
                "dh_isolation",
                dh_ops.set_isolation_status,
                dh_ops.ISOLATION_STATUSES,
            ),
        ),
    )


def _plan_group(sub: SubParsers) -> None:
    unit = ("dh_seasonal_plan", _PLAN)
    command_group(
        sub,
        "dhseasonplan",
        "seasonal heat demand plans",
        (
            _E(
                "add",
                "draft a seasonal demand and peak plan",
                *unit,
                dh_ops.add_plan,
                (
                    _F("code"),
                    _NETWORK_REQ,
                    _F("--season", choices=dh.SEASONS, **REQ),
                    _F("--year", type=int, **REQ),
                    _F(
                        "--forecast-demand-kwh",
                        kw="forecast_demand_wh",
                        conv=energy("forecast_demand"),
                        **REQ,
                    ),
                    _F(
                        "--forecast-peak-kw",
                        kw="forecast_peak_w",
                        conv=power("forecast_peak"),
                        **REQ,
                    ),
                    _F(
                        "--planned-supply-c",
                        kw="planned_supply_tenths_c",
                        conv=tenths("planned_supply"),
                        **REQ,
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list seasonal plans with servability",
                "dh_seasonal_plans",
                _PLAN,
                dh_ops.list_plans,
                (
                    _NETWORK_FILTER,
                    _F("--status", choices=dh_ops.PLAN_STATUSES),
                    _F("--season", choices=dh.SEASONS),
                ),
            ),
            _R("show", "show one seasonal plan", *unit, dh_ops.get_plan, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "draft/approved (second person)/locked",
                "dh_seasonal_plan",
                dh_ops.set_plan_status,
                dh_ops.PLAN_STATUSES,
                (_ON,),
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    _peak_group(sub)
    _isolation_group(sub)
    _plan_group(sub)
