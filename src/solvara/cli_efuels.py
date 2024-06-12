"""CLI for green ammonia and e-fuels operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import (
    ef_catalysts,
    ef_plants,
    ef_reports,
    ef_storage,
)
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.render import Payload

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
money, percent, tenths = _cf.money, _cf.percent, _cf.tenths
headline_lines = _cf.headline_lines
lines_report_command = _cf.lines_report_command

_PLANT: Columns = [
    "code",
    "site",
    "name",
    "product",
    "capacity_tonnes_per_day",
    "inventory_tonnes",
    "active_contracts",
    "open_shipments",
    "status",
]
_LOOP: Columns = [
    "code",
    "plant",
    "name",
    "kind",
    "sequence",
    "capacity_tonnes_per_day",
    "active_catalysts",
    "status",
]
_CATALYST: Columns = [
    "code",
    "loop",
    "plant",
    "kind",
    "supplier",
    "installed_on",
    "replacement_due_on",
    "remaining_life_days",
    "status",
]
_TANK: Columns = [
    "code",
    "plant",
    "name",
    "kind",
    "capacity_tonnes",
    "inventory_tonnes",
    "available_tonnes",
    "fill_bp",
    "status",
]
_MOVE: Columns = [
    "code",
    "tank",
    "plant",
    "kind",
    "quantity_tonnes",
    "occurred_on",
    "status",
]
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_CODE_ONLY = _cf.CODE_ONLY_FIELDS
_SITE_REQ = _cf.SITE_FIELD
_SITE_FILTER = _cf.SITE_FILTER_FIELD
_PLANT_REQ, _PLANT_FILTER = _cf.ref_fields("plant")
_LOOP_REQ, _LOOP_FILTER = _cf.ref_fields("loop")
_TANK_REQ, _TANK_FILTER = _cf.ref_fields("tank")
_CONTRACT_REQ, _CONTRACT_FILTER = _cf.ref_fields("contract")
_TERMINAL_REQ, _TERMINAL_FILTER = _cf.ref_fields("terminal")


def _plant_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['plant_count']} plants as of {report['as_of']}:"
        f" {report['inventory_tonnes']} t in storage,"
        f" {report['open_shipments']} open shipments",
        (
            list(report["plants"]),
            [
                "plant",
                "site",
                "product",
                "status",
                "inventory_tonnes",
                "latest_carbon_tenths_g_per_mj",
                "carbon_limit_tenths_g_per_mj",
                "concern",
            ],
        ),
    )


def _plant_group(sub: SubParsers) -> None:
    unit = ("ef_plant", _PLANT)
    command_group(
        sub,
        "efplant",
        "green ammonia and e-fuel plant register",
        (
            _E(
                "add",
                "register an e-fuel plant at a site",
                *unit,
                ef_plants.add_plant,
                (
                    _F("code"),
                    _SITE_REQ,
                    _F("--name", **REQ),
                    _F("--product", choices=ef_plants.PRODUCTS, **REQ),
                    _F("--route", choices=ef_plants.ROUTES, **REQ),
                    _F("--capacity-tonnes-per-day", type=int, **REQ),
                    _F("--design-specific-energy-kwh-per-tonne", type=int, **REQ),
                    _F(
                        "--carbon-limit-g-per-mj",
                        kw="carbon_limit_tenths_g_per_mj",
                        conv=tenths("carbon_limit"),
                        **REQ,
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list plants with inventory and contract position",
                "ef_plants",
                _PLANT,
                ef_plants.list_plants,
                (
                    _SITE_FILTER,
                    _F("--status", choices=ef_plants.PLANT_STATUSES),
                    _F("--product", choices=ef_plants.PRODUCTS),
                ),
            ),
            _R("show", "show one plant", *unit, ef_plants.get_plant, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "draft/active/suspended/retired",
                "ef_plant",
                ef_plants.set_plant_status,
                ef_plants.PLANT_STATUSES,
                (_ON,),
            ),
            lines_report_command(
                "report",
                "plant inventory, safety and carbon position",
                "ef_plant_report",
                ef_reports.plant_report,
                (_SITE_FILTER, _F("--as-of")),
                _plant_lines,
                negative="has_plant_concern",
            ),
        ),
    )


def _loop_group(sub: SubParsers) -> None:
    unit = ("ef_loop", _LOOP)
    command_group(
        sub,
        "efloop",
        "synthesis loops on an e-fuel plant",
        (
            _E(
                "add",
                "register a synthesis loop in plant sequence",
                *unit,
                ef_plants.add_loop,
                (
                    _F("code"),
                    _PLANT_REQ,
                    _F("--name", **REQ),
                    _F("--kind", choices=ef_plants.LOOP_KINDS, **REQ),
                    _F("--sequence", type=int, **REQ),
                    _F("--capacity-tonnes-per-day", type=int, **REQ),
                    _F(
                        "--design-pressure-bar",
                        kw="design_pressure_tenths_bar",
                        conv=tenths("design_pressure"),
                        **REQ,
                    ),
                    _F("--design-temp-c", type=int, **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list loops in process order",
                "ef_loops",
                _LOOP,
                ef_plants.list_loops,
                (
                    _PLANT_FILTER,
                    _F("--kind", choices=ef_plants.LOOP_KINDS),
                    _F("--status", choices=ef_plants.LOOP_STATUSES),
                ),
            ),
            _R("show", "show one loop", *unit, ef_plants.get_loop, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "planned/active/maintenance/retired",
                "ef_loop",
                ef_plants.set_loop_status,
                ef_plants.LOOP_STATUSES,
            ),
        ),
    )


def _catalyst_group(sub: SubParsers) -> None:
    unit = ("ef_catalyst", _CATALYST)
    command_group(
        sub,
        "efcatalyst",
        "synthesis catalyst charges and changeout",
        (
            _E(
                "add",
                "install a catalyst charge in a loop",
                *unit,
                ef_catalysts.add_catalyst,
                (
                    _F("code"),
                    _LOOP_REQ,
                    _F("--kind", choices=ef_catalysts.CATALYST_KINDS, **REQ),
                    _F("--supplier", **REQ),
                    _F("--installed-on", **REQ),
                    _F("--design-life-days", type=int, **REQ),
                    _F(
                        "--initial-activity-percent",
                        kw="initial_activity_bp",
                        conv=percent("initial_activity"),
                        **REQ,
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list catalysts by installation date",
                "ef_catalysts",
                _CATALYST,
                ef_catalysts.list_catalysts,
                (
                    _LOOP_FILTER,
                    _PLANT_FILTER,
                    _F("--kind", choices=ef_catalysts.CATALYST_KINDS),
                    _F("--status", choices=ef_catalysts.CATALYST_STATUSES),
                ),
            ),
            _R(
                "show",
                "show one catalyst",
                *unit,
                ef_catalysts.get_catalyst,
                _CODE_ONLY,
            ),
            _cf.status_leaf(
                "status",
                "installed/active (second person)/degraded/spent/removed",
                "ef_catalyst",
                ef_catalysts.set_catalyst_status,
                ef_catalysts.CATALYST_STATUSES,
                (_ON,),
            ),
        ),
    )


def _tank_group(sub: SubParsers) -> None:
    unit = ("ef_tank", _TANK)
    command_group(
        sub,
        "eftank",
        "product storage tanks",
        (
            _E(
                "add",
                "register a storage tank at a plant",
                *unit,
                ef_storage.add_tank,
                (
                    _F("code"),
                    _PLANT_REQ,
                    _F("--name", **REQ),
                    _F("--kind", choices=ef_storage.TANK_KINDS, **REQ),
                    _F("--capacity-tonnes", type=int, **REQ),
                    _F("--heel-tonnes", type=int, **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list tanks with inventory position",
                "ef_tanks",
                _TANK,
                ef_storage.list_tanks,
                (
                    _PLANT_FILTER,
                    _F("--kind", choices=ef_storage.TANK_KINDS),
                    _F("--status", choices=ef_storage.TANK_STATUSES),
                ),
            ),
            _R("show", "show one tank", *unit, ef_storage.get_tank, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "planned/active/maintenance/retired",
                "ef_tank",
                ef_storage.set_tank_status,
                ef_storage.TANK_STATUSES,
            ),
        ),
    )


def _move_group(sub: SubParsers) -> None:
    unit = ("ef_tank_move", _MOVE)
    command_group(
        sub,
        "eftankmove",
        "tank fill and draw movements",
        (
            _E(
                "add",
                "record a fill or draw movement",
                *unit,
                ef_storage.add_move,
                (
                    _F("code"),
                    _TANK_REQ,
                    _F("--kind", choices=ef_storage.MOVE_KINDS, **REQ),
                    _F("--quantity-tonnes", type=int, **REQ),
                    _F("--occurred-on", **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list tank movements",
                "ef_tank_moves",
                _MOVE,
                ef_storage.list_moves,
                (
                    _TANK_FILTER,
                    _F("--kind", choices=ef_storage.MOVE_KINDS),
                    _F("--status", choices=ef_storage.MOVE_STATUSES),
                ),
            ),
            _R("show", "show one movement", *unit, ef_storage.get_move, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "recorded/verified (second person)/void",
                "ef_tank_move",
                ef_storage.set_move_status,
                ef_storage.MOVE_STATUSES,
                (_ON,),
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    _plant_group(sub)
    _loop_group(sub)
    _catalyst_group(sub)
    _tank_group(sub)
    _move_group(sub)
