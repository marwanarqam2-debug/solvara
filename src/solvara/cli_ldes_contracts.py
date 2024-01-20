"""CLI for LDES capacity contracts, augmentation and readings.

Split from ``cli_ldes`` at the contract seam: units, cycles and
dispatches stay there.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import ldes_contracts, ldes_readings, ldes_reports
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.render import Payload

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
energy, money, opt, or_empty, percent = _cf.energy, _cf.money, _cf.opt, _cf.or_empty, _cf.percent
power = _cf.power
lines_report_command = _cf.lines_report_command
headline_lines = _cf.headline_lines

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
_SITE_FILTER = _F("--site", kw="site_code")
_UNIT_REQ = _F("--unit", kw="unit_code", **REQ)
_UNIT_FILTER = _F("--unit", kw="unit_code")


def _contract_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['active_contracts']} active contracts, monthly fees"
        f" {report['monthly_fee']} USD, {report['expiring_count']} expiring"
        f" within {report['within_days']} days of {report['as_of']}",
        (
            list(report["cover"]),
            ["unit", "active_contracts", "power_cover_bp", "capacity_cover_bp", "overcommitted"],
        ),
        (list(report["expiring"]), ["contract", "unit", "counterparty", "ends_on", "days_left"]),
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


def register_contracts(sub: SubParsers) -> None:
    _contract_group(sub)
    _augment_group(sub)
    _reading_group(sub)
