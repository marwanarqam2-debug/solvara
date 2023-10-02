"""CLI for long-duration energy storage.

Units, cycles, dispatches, capacity contracts, augmentation works
and inventory readings, with fleet/efficiency/dispatch/contract
reports that exit 1 while they need attention.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import ldes, ldes_cycles, ldes_dispatch, ldes_reports
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.cli_ldes_contracts import register_contracts
from solvara.render import Payload, table

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ, FROM_TO_FIELDS = _cf.REQ, _cf.FROM_TO_FIELDS
energy, money, opt, or_empty = _cf.energy, _cf.money, _cf.opt, _cf.or_empty
percent, power = _cf.percent, _cf.power
lines_report_command = _cf.lines_report_command

_UNIT: Columns = [
    "code",
    "site",
    "kind",
    "medium",
    "status",
    ("discharge_power_kw", "discharge kW"),
    ("current_capacity_kwh", "capacity kWh"),
    ("stored_kwh", "stored kWh"),
    "soc_bp",
    "degraded_bp",
    "round_trip_bp",
]
_CYCLE: Columns = [
    "code",
    "unit",
    "direction",
    "status",
    "starts_at",
    "ends_at",
    ("planned_energy_kwh", "planned kWh"),
    ("realised_energy_kwh", "realised kWh"),
    "variance_bp",
    "projected_soc_bp",
    "final_soc_bp",
]
_DISPATCH: Columns = [
    "code",
    "unit",
    "contract",
    "direction",
    "status",
    "starts_at",
    ("scheduled_energy_kwh", "scheduled kWh"),
    ("realised_energy_kwh", "realised kWh"),
    "fulfilment_bp",
    "settled_usd",
]
_NOTE = _F("--note", conv=or_empty)
_ON = _F("--on")
_CODE_ONLY = (_F("code"),)
_SITE_REQ = _F("--site", kw="site_code", **REQ)
_SITE_FILTER = _F("--site", kw="site_code")
_UNIT_REQ = _F("--unit", kw="unit_code", **REQ)
_UNIT_FILTER = _F("--unit", kw="unit_code")
_REALISED = _F("--realised-kwh", kw="realised_energy_wh", conv=opt(energy("realised_energy"), None))


def _fleet_lines(report: Payload) -> list[str]:
    lines = [
        f"{report['unit_count']} units ({report['operating_count']} operating),"
        f" stored {report['stored_kwh']} of {report['current_capacity_kwh']} kWh"
        f" ({report['soc_bp']} bp), degraded {report['fleet_degraded_bp']} bp"
    ]
    lines += table(
        list(report["by_kind"]),
        ["kind", "unit_count", "current_capacity_wh", "stored_wh", "soc_bp"],
    )
    lines += table(
        list(report["units"]),
        ["code", "site", "kind", "status", "stored_wh", "soc_bp", "degraded_bp"],
    )
    return lines


def _efficiency_lines(report: Payload) -> list[str]:
    lines = [
        f"{report['completed_cycles']} completed cycles: charged"
        f" {report['charged_wh']} Wh, discharged {report['discharged_wh']} Wh,"
        f" round-trip {report['round_trip_bp']} bp, losses {report['loss_wh']} Wh"
    ]
    lines += table(
        list(report["by_unit"]),
        ["unit", "completed_cycles", "charged_wh", "discharged_wh", "round_trip_bp"],
    )
    return lines


def _dispatch_lines(report: Payload) -> list[str]:
    lines = [
        f"{report['completed_count']} completed dispatches: realised"
        f" {report['realised_wh']} of {report['scheduled_wh']} Wh"
        f" ({report['fulfilment_bp']} bp), settled {report['settled_usd']} USD,"
        f" {report['failed_count']} failed"
    ]
    lines += table(
        list(report["by_direction"]),
        ["direction", "dispatches", "scheduled_wh", "realised_wh"],
    )
    return lines


def _unit_group(sub: SubParsers) -> None:
    unit = ("ldes_unit", _UNIT)
    command_group(
        sub,
        "ldes",
        "long-duration storage units and fleet report",
        (
            _E(
                "add",
                "register a thermal/compressed-air/gravity storage unit",
                *unit,
                ldes.add_unit,
                (
                    _F("code"),
                    _SITE_REQ,
                    _F("--name", **REQ),
                    _F("--kind", choices=ldes.KINDS, **REQ),
                    _F("--medium", choices=ldes.MEDIUMS, **REQ),
                    _F("--charge-kw", kw="charge_power_w", conv=power("charge_power"), **REQ),
                    _F(
                        "--discharge-kw",
                        kw="discharge_power_w",
                        conv=power("discharge_power"),
                        **REQ,
                    ),
                    _F(
                        "--nameplate-kwh",
                        kw="nameplate_capacity_wh",
                        conv=energy("nameplate_capacity"),
                        **REQ,
                    ),
                    _F(
                        "--current-kwh",
                        kw="current_capacity_wh",
                        conv=opt(energy("current_capacity"), None),
                    ),
                    _F("--stored-kwh", kw="stored_wh", conv=opt(energy("stored"), 0)),
                    _F("--min-soc-percent", kw="min_soc_bp", conv=opt(percent("min_soc"), 0)),
                    _F(
                        "--max-soc-percent",
                        kw="max_soc_bp",
                        conv=opt(percent("max_soc"), 10_000),
                    ),
                    _F(
                        "--charge-efficiency-percent",
                        kw="charge_efficiency_bp",
                        conv=percent("charge_efficiency"),
                        **REQ,
                    ),
                    _F(
                        "--discharge-efficiency-percent",
                        kw="discharge_efficiency_bp",
                        conv=percent("discharge_efficiency"),
                        **REQ,
                    ),
                    _F("--commissioned-on"),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list storage units with SoC and degradation",
                "ldes_units",
                _UNIT,
                ldes.list_units,
                (
                    _SITE_FILTER,
                    _F("--status", choices=ldes.STATUSES),
                    _F("--kind", choices=ldes.KINDS),
                    _F("--medium", choices=ldes.MEDIUMS),
                ),
            ),
            _R("show", "show one storage unit", *unit, ldes.get_unit, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "planned/commissioning/operating/maintenance/suspended/retired",
                "ldes_unit",
                ldes.set_unit_status,
                ldes.STATUSES,
                (_F("--commissioned-on"),),
            ),
            lines_report_command(
                "report",
                "fleet inventory and degradation; exit 1 on attention units",
                "ldes_fleet",
                ldes_reports.fleet_report,
                (
                    _SITE_FILTER,
                    _F("--status", choices=ldes.STATUSES),
                    _F("--kind", choices=ldes.KINDS),
                ),
                _fleet_lines,
                negative="attention",
            ),
        ),
    )


def _cycle_group(sub: SubParsers) -> None:
    unit = ("ldes_cycle", _CYCLE)
    command_group(
        sub,
        "ldescycle",
        "charge/discharge cycles and round-trip efficiency",
        (
            _E(
                "add",
                "schedule a charge or discharge cycle",
                *unit,
                ldes_cycles.add_cycle,
                (
                    _F("code"),
                    _UNIT_REQ,
                    _F("--direction", choices=ldes_cycles.DIRECTIONS, **REQ),
                    _F("--starts-at", **REQ),
                    _F("--ends-at", **REQ),
                    _F("--power-kw", kw="planned_power_w", conv=power("planned_power"), **REQ),
                    _F(
                        "--soc-before-percent",
                        kw="soc_before_bp",
                        conv=opt(percent("soc_before"), None),
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list cycles with planned versus realised energy",
                "ldes_cycles",
                _CYCLE,
                ldes_cycles.list_cycles,
                (
                    _UNIT_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=ldes_cycles.CYCLE_STATUSES),
                    _F("--direction", choices=ldes_cycles.DIRECTIONS),
                ),
            ),
            _R("show", "show one cycle", *unit, ldes_cycles.get_cycle, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "scheduled/active/completed/cancelled/failed",
                "ldes_cycle",
                ldes_cycles.set_cycle_status,
                ldes_cycles.CYCLE_STATUSES,
                (_REALISED, _NOTE),
            ),
            lines_report_command(
                "report",
                "realised round-trip efficiency; exit 1 below the floor",
                "ldes_efficiency",
                ldes_reports.efficiency_report,
                (_UNIT_FILTER, *FROM_TO_FIELDS),
                _efficiency_lines,
                negative="attention",
            ),
        ),
    )


def _dispatch_group(sub: SubParsers) -> None:
    unit = ("ldes_dispatch", _DISPATCH)
    command_group(
        sub,
        "ldesdispatch",
        "dispatch schedules versus realised delivery",
        (
            _E(
                "add",
                "schedule a dispatch against a unit or capacity contract",
                *unit,
                ldes_dispatch.add_dispatch,
                (
                    _F("code"),
                    _UNIT_REQ,
                    _F("--direction", choices=ldes_cycles.DIRECTIONS, **REQ),
                    _F("--starts-at", **REQ),
                    _F("--ends-at", **REQ),
                    _F(
                        "--power-kw",
                        kw="scheduled_power_w",
                        conv=power("scheduled_power"),
                        **REQ,
                    ),
                    _F(
                        "--price-usd-per-kwh",
                        kw="price_micro_cents_per_kwh",
                        conv=opt(_cf.price("price"), 0),
                    ),
                    _F("--contract", kw="contract_code"),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list dispatches with fulfilment and settlement",
                "ldes_dispatches",
                _DISPATCH,
                ldes_dispatch.list_dispatches,
                (
                    _UNIT_FILTER,
                    _SITE_FILTER,
                    _F("--contract", kw="contract_code"),
                    _F("--status", choices=ldes_dispatch.DISPATCH_STATUSES),
                    _F("--direction", choices=ldes_cycles.DIRECTIONS),
                ),
            ),
            _R("show", "show one dispatch", *unit, ldes_dispatch.get_dispatch, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "scheduled/dispatched (second person)/completed/cancelled/failed",
                "ldes_dispatch",
                ldes_dispatch.set_dispatch_status,
                ldes_dispatch.DISPATCH_STATUSES,
                (
                    _REALISED,
                    _F("--cycle", kw="cycle_code"),
                    _F("--deviation-note", conv=or_empty),
                ),
            ),
            lines_report_command(
                "report",
                "scheduled versus realised dispatch; exit 1 on failures",
                "ldes_dispatch_report",
                ldes_reports.dispatch_report,
                (_UNIT_FILTER, _SITE_FILTER, *FROM_TO_FIELDS),
                _dispatch_lines,
                negative="attention",
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    _unit_group(sub)
    _cycle_group(sub)
    _dispatch_group(sub)
    register_contracts(sub)
