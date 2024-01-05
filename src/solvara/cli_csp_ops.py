"""CLI for CSP fluid, dispatch, washing, reflectivity and output.

Split from ``cli_csp`` (plants, fields, receivers, storage) at the
operations seam; shared field specs are imported from there so both
halves present identically.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import csp_dispatch, csp_fluid, csp_reports
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.cli_csp import _CODE_ONLY, _NOTE, _ON, _PLANT_FILTER, _SITE_FILTER
from solvara.render import Payload

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
energy, milli, money, opt, percent = (
    _cf.energy,
    _cf.milli,
    _cf.money,
    _cf.opt,
    _cf.percent,
)
headline_lines = _cf.headline_lines
lines_report_command = _cf.lines_report_command

_STOCK: Columns = [
    "code",
    "plant",
    "site",
    "fluid_kind",
    "inventory_kg",
    "capacity_kg",
    "min_level_kg",
    "fill_bp",
    "below_min_level",
    "status",
]
_MOVEMENT: Columns = [
    "code",
    "stock",
    "plant",
    "kind",
    "quantity_kg",
    "signed_kg",
    "occurred_on",
    "status",
    "verified_by",
]
_DISPATCH: Columns = [
    "code",
    "plant",
    "storage",
    "receiver",
    "mode",
    "starts_at",
    "ends_at",
    ("thermal_kwh", "thermal kWh"),
    ("electric_kwh", "electric kWh"),
    "status",
    "approved_by",
    "executed_by",
]
_FROM_TO = (
    _F("--from", dest="from_on", kw="from_on"),
    _F("--to", dest="to_on", kw="to_on"),
)


def _dispatch_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['executed_count']} executed dispatches, charged"
        f" {report['charged_thermal_kwh']} kWh, discharged"
        f" {report['discharged_thermal_kwh']} kWh, round-trip"
        f" {report['round_trip_bp']} bp; {report['open_count']} open",
        (
            list(report["by_storage"]),
            ["storage", "plant", "executed", "charged_wh", "discharged_wh", "electric_wh"],
        ),
    )


def _stock_group(sub: SubParsers) -> None:
    unit = ("csp_fluid_stock", _STOCK)
    command_group(
        sub,
        "cspfluidstock",
        "heat-transfer fluid stock register",
        (
            _E(
                "add",
                "register a fluid stock at a CSP plant",
                *unit,
                csp_fluid.add_stock,
                (
                    _F("code"),
                    _F("--plant", kw="plant_code", **REQ),
                    _F("--fluid-kind", choices=csp_fluid.FLUID_KINDS, **REQ),
                    _F("--capacity-kg", type=int, **REQ),
                    _F("--min-level-kg", type=int, **REQ),
                    _F(
                        "--unit-cost-usd-per-kg",
                        kw="unit_cost_cents_per_kg",
                        conv=money("unit_cost"),
                        **REQ,
                    ),
                    _F(
                        "--inventory-kg",
                        type=int,
                        conv=opt(lambda v: int(v), 0),
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list fluid stocks with fill and value",
                "csp_fluid_stocks",
                _STOCK,
                csp_fluid.list_stocks,
                (
                    _PLANT_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=csp_fluid.STOCK_STATUSES),
                    _F("--fluid-kind", choices=csp_fluid.FLUID_KINDS),
                ),
            ),
            _R("show", "show one fluid stock", *unit, csp_fluid.get_stock, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "draft/active/suspended/retired (empty)",
                "csp_fluid_stock",
                csp_fluid.set_stock_status,
                csp_fluid.STOCK_STATUSES,
            ),
        ),
    )


def _movement_group(sub: SubParsers) -> None:
    unit = ("csp_fluid_movement", _MOVEMENT)
    command_group(
        sub,
        "cspfluidmove",
        "heat-transfer fluid inventory movements",
        (
            _E(
                "add",
                "record a fluid movement against a stock",
                *unit,
                csp_fluid.add_movement,
                (
                    _F("code"),
                    _F("--stock", kw="stock_code", **REQ),
                    _F("--kind", choices=csp_fluid.MOVEMENT_KINDS, **REQ),
                    _F("--quantity-kg", type=int, **REQ),
                    _F("--occurred-on", **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list fluid movements with signed quantities",
                "csp_fluid_movements",
                _MOVEMENT,
                csp_fluid.list_movements,
                (
                    _F("--stock", kw="stock_code"),
                    _PLANT_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=csp_fluid.MOVEMENT_STATUSES),
                    _F("--kind", choices=csp_fluid.MOVEMENT_KINDS),
                ),
            ),
            _R("show", "show one fluid movement", *unit, csp_fluid.get_movement, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "recorded/verified (second person, applies)/void",
                "csp_fluid_movement",
                csp_fluid.set_movement_status,
                csp_fluid.MOVEMENT_STATUSES,
                (_ON,),
            ),
        ),
    )


def _dispatch_group(sub: SubParsers) -> None:
    unit = ("thermal_dispatch", _DISPATCH)
    command_group(
        sub,
        "thermaldispatch",
        "thermal charge/discharge dispatch and reporting",
        (
            _E(
                "add",
                "draft a thermal dispatch for a storage unit",
                *unit,
                csp_dispatch.add_dispatch,
                (
                    _F("code"),
                    _F("--plant", kw="plant_code", **REQ),
                    _F("--storage", kw="storage_code", **REQ),
                    _F("--mode", choices=csp_dispatch.DISPATCH_MODES, **REQ),
                    _F("--starts-at", **REQ),
                    _F("--ends-at", **REQ),
                    _F(
                        "--thermal-kwh",
                        kw="thermal_wh",
                        conv=energy("thermal_kwh"),
                        **REQ,
                    ),
                    _F(
                        "--electric-kwh",
                        kw="electric_wh",
                        conv=opt(energy("electric_kwh"), 0),
                    ),
                    _F("--receiver", kw="receiver_code"),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list thermal dispatches",
                "thermal_dispatches",
                _DISPATCH,
                csp_dispatch.list_dispatches,
                (
                    _PLANT_FILTER,
                    _F("--storage", kw="storage_code"),
                    _SITE_FILTER,
                    _F("--status", choices=csp_dispatch.DISPATCH_STATUSES),
                    _F("--mode", choices=csp_dispatch.DISPATCH_MODES),
                ),
            ),
            _R(
                "show",
                "show one thermal dispatch",
                *unit,
                csp_dispatch.get_dispatch,
                _CODE_ONLY,
            ),
            _cf.status_leaf(
                "status",
                "draft/approved (2nd person)/executed (3rd hand)/cancelled",
                "thermal_dispatch",
                csp_dispatch.set_dispatch_status,
                csp_dispatch.DISPATCH_STATUSES,
                (_ON,),
            ),
            lines_report_command(
                "dispatch-report",
                "executed charge/discharge with open dispatches",
                "csp_dispatch",
                csp_reports.dispatch_report,
                (_SITE_FILTER, _PLANT_FILTER, *_FROM_TO),
                _dispatch_lines,
                negative="has_open",
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    from solvara import cli_csp_field_ops

    _stock_group(sub)
    _movement_group(sub)
    _dispatch_group(sub)
    cli_csp_field_ops.register(sub)
