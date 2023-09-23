"""CLI for long-duration energy storage.

Units, cycles, dispatches, capacity contracts, augmentation works
and inventory readings, with fleet/efficiency/dispatch/contract
reports that exit 1 while they need attention.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import ldes, ldes_contracts, ldes_cycles, ldes_dispatch, ldes_readings, ldes_reports
from solvara.cli_common import Columns, SubParsers, command_group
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
_CONTRACT: Columns = [
    "code",
    "unit",
    "counterparty",
    ("contracted_power_kw", "power kW"),
    ("contracted_capacity_kwh", "capacity kWh"),
    "starts_on",
    "ends_on",
    "monthly_fee",
    "status",
]
_AUGMENT: Columns = [
    "code",
    "unit",
    "kind",
    "scheduled_on",
    "completed_on",
    ("capacity_before_kwh", "before kWh"),
    ("capacity_after_kwh", "after kWh"),
    "capacity_delta_wh",
    "cost",
    "status",
]
_READING: Columns = [
    "code",
    "unit",
    "read_at",
    ("measured_stored_kwh", "measured kWh"),
    ("book_stored_kwh", "book kWh"),
    "variance_wh",
    "status",
    "verified_by",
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


def _contract_lines(report: Payload) -> list[str]:
    lines = [
        f"{report['active_contracts']} active contracts, monthly fees"
        f" {report['monthly_fee']} USD, {report['expiring_count']} expiring"
        f" within {report['within_days']} days of {report['as_of']}"
    ]
    lines += table(
        list(report["cover"]),
        ["unit", "active_contracts", "power_cover_bp", "capacity_cover_bp", "overcommitted"],
    )
    lines += table(
        list(report["expiring"]), ["contract", "unit", "counterparty", "ends_on", "days_left"]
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


def _contract_group(sub: SubParsers) -> None:
    unit = ("ldes_contract", _CONTRACT)
    command_group(
        sub,
        "ldescontract",
        "capacity contracts and contract cover",
        (
            _E(
                "add",
                "draft a capacity contract on a storage unit",
                *unit,
                ldes_contracts.add_contract,
                (
                    _F("code"),
                    _UNIT_REQ,
                    _F("--counterparty", **REQ),
                    _F(
                        "--power-kw",
                        kw="contracted_power_w",
                        conv=power("contracted_power"),
                        **REQ,
                    ),
                    _F(
                        "--capacity-kwh",
                        kw="contracted_capacity_wh",
                        conv=energy("contracted_capacity"),
                        **REQ,
                    ),
                    _F("--starts-on", **REQ),
                    _F("--ends-on", **REQ),
                    _F("--monthly-fee", kw="monthly_fee_cents", conv=opt(money("monthly_fee"), 0)),
                    _F(
                        "--availability-percent",
                        kw="availability_target_bp",
                        conv=opt(percent("availability_target"), 9_500),
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list capacity contracts",
                "ldes_contracts",
                _CONTRACT,
                ldes_contracts.list_contracts,
                (
                    _UNIT_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=ldes_contracts.CONTRACT_STATUSES),
                ),
            ),
            _R("show", "show one contract", *unit, ldes_contracts.get_contract, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "draft/active (second person)/suspended/expired/terminated",
                "ldes_contract",
                ldes_contracts.set_contract_status,
                ldes_contracts.CONTRACT_STATUSES,
                (_ON,),
            ),
            lines_report_command(
                "report",
                "contract cover and expiries; exit 1 while expiring",
                "ldes_contract_report",
                ldes_reports.contract_report,
                (
                    _F("--as-of", **REQ),
                    _F("--within-days", type=int, default=90),
                    _SITE_FILTER,
                ),
                _contract_lines,
                negative="attention",
            ),
        ),
    )


def _augment_group(sub: SubParsers) -> None:
    unit = ("ldes_augmentation", _AUGMENT)
    command_group(
        sub,
        "ldesaugment",
        "degradation assessment and augmentation works",
        (
            _E(
                "add",
                "plan augmentation, refurbishment or capacity-test work",
                *unit,
                ldes_contracts.add_augmentation,
                (
                    _F("code"),
                    _UNIT_REQ,
                    _F("--kind", choices=ldes_contracts.AUGMENTATION_KINDS, **REQ),
                    _F("--scheduled-on", **REQ),
                    _F("--cost", kw="cost_cents", conv=opt(money("cost"), 0)),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list augmentation works with capacity delta",
                "ldes_augmentations",
                _AUGMENT,
                ldes_contracts.list_augmentations,
                (
                    _UNIT_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=ldes_contracts.AUGMENTATION_STATUSES),
                    _F("--kind", choices=ldes_contracts.AUGMENTATION_KINDS),
                ),
            ),
            _R("show", "show one work", *unit, ldes_contracts.get_augmentation, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "planned/approved (second person)/in_progress/completed/cancelled",
                "ldes_augmentation",
                ldes_contracts.set_augmentation_status,
                ldes_contracts.AUGMENTATION_STATUSES,
                (
                    _ON,
                    _F(
                        "--capacity-after-kwh",
                        kw="capacity_after_wh",
                        conv=opt(energy("capacity_after"), None),
                    ),
                ),
            ),
        ),
    )


def _reading_group(sub: SubParsers) -> None:
    unit = ("ldes_reading", _READING)
    command_group(
        sub,
        "ldesreading",
        "inventory readings and book reconciliation",
        (
            _E(
                "add",
                "record a measured stored-energy reading",
                *unit,
                ldes_readings.add_reading,
                (
                    _F("code"),
                    _UNIT_REQ,
                    _F("--read-at", **REQ),
                    _F(
                        "--measured-kwh",
                        kw="measured_stored_wh",
                        conv=energy("measured_stored"),
                        **REQ,
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list inventory readings with variance",
                "ldes_readings",
                _READING,
                ldes_readings.list_readings,
                (
                    _UNIT_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=ldes_readings.READING_STATUSES),
                ),
            ),
            _R("show", "show one reading", *unit, ldes_readings.get_reading, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "recorded/verified (second person)/void",
                "ldes_reading",
                ldes_readings.set_reading_status,
                ldes_readings.READING_STATUSES,
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    _unit_group(sub)
    _cycle_group(sub)
    _dispatch_group(sub)
    _contract_group(sub)
    _augment_group(sub)
    _reading_group(sub)
