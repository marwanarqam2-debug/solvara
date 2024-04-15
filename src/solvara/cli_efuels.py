"""CLI for green ammonia and e-fuels operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import (
    ef_catalysts,
    ef_intensity,
    ef_offtake,
    ef_plants,
    ef_reports,
    ef_safety,
    ef_shipments,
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
_TERMINAL: Columns = [
    "code",
    "site",
    "name",
    "mode",
    "berths",
    "max_loading_tonnes_per_day",
    "open_shipments",
    "status",
]
_CONTRACT: Columns = [
    "code",
    "plant",
    "buyer",
    "starts_on",
    "ends_on",
    "total_tonnes",
    "delivered_tonnes",
    "remaining_tonnes",
    "take_or_pay_shortfall_tonnes",
    "status",
]
_SHIPMENT: Columns = [
    "code",
    "contract",
    "buyer",
    "plant",
    "terminal",
    "tank",
    "quantity_tonnes",
    "loaded_on",
    "delivered_on",
    "carbon_tenths_g_per_mj",
    "status",
]
_SAFETY: Columns = [
    "code",
    "plant",
    "title",
    "kind",
    "issued_on",
    "expires_on",
    "days_to_expiry",
    "status",
]
_INTENSITY: Columns = [
    "code",
    "plant",
    "period",
    "production_tonnes",
    "specific_energy_kwh_per_tonne",
    "renewable_share_bp",
    "carbon_tenths_g_per_mj",
    "above_carbon_limit",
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


def _contract_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['contract_count']} contracts as of {report['as_of']}:"
        f" {report['delivered_tonnes']} t delivered,"
        f" {report['remaining_tonnes']} t remaining",
        (
            list(report["contracts"]),
            [
                "contract",
                "plant",
                "buyer",
                "status",
                "ends_on",
                "delivered_tonnes",
                "take_or_pay_shortfall_tonnes",
                "concern",
            ],
        ),
    )


def _safety_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['safety_case_count']} live safety cases as of"
        f" {report['as_of']}: {len(report['expired'])} expired,"
        f" {len(report['expiring'])} expiring within"
        f" {report['within_days']} days,"
        f" {len(report['catalysts_due'])} catalysts past due",
        (
            list(report["safety_cases"]),
            ["safety_case", "plant", "kind", "status", "expires_on", "days_to_expiry"],
        ),
        (
            list(report["catalysts_due"]),
            ["catalyst", "loop", "plant", "kind", "replacement_due_on"],
        ),
    )


def _intensity_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['verified_count']} verified intensity records as of"
        f" {report['as_of']}: {report['verified_production_tonnes']} t,"
        f" weighted carbon {report['weighted_carbon_tenths_g_per_mj']}"
        " tenths g/MJ",
        (
            list(report["records"]),
            [
                "record",
                "plant",
                "period",
                "status",
                "production_tonnes",
                "carbon_tenths_g_per_mj",
                "above_carbon_limit",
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


def _terminal_group(sub: SubParsers) -> None:
    unit = ("ef_terminal", _TERMINAL)
    command_group(
        sub,
        "efterminal",
        "loading terminals",
        (
            _E(
                "add",
                "register a loading terminal at a site",
                *unit,
                ef_offtake.add_terminal,
                (
                    _F("code"),
                    _SITE_REQ,
                    _F("--name", **REQ),
                    _F("--mode", choices=ef_offtake.TERMINAL_MODES, **REQ),
                    _F("--berths", type=int, **REQ),
                    _F("--max-loading-tonnes-per-day", type=int, **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list terminals with shipment position",
                "ef_terminals",
                _TERMINAL,
                ef_offtake.list_terminals,
                (
                    _SITE_FILTER,
                    _F("--mode", choices=ef_offtake.TERMINAL_MODES),
                    _F("--status", choices=ef_offtake.TERMINAL_STATUSES),
                ),
            ),
            _R(
                "show",
                "show one terminal",
                *unit,
                ef_offtake.get_terminal,
                _CODE_ONLY,
            ),
            _cf.status_leaf(
                "status",
                "draft/active/suspended/retired",
                "ef_terminal",
                ef_offtake.set_terminal_status,
                ef_offtake.TERMINAL_STATUSES,
                (_ON,),
            ),
        ),
    )


def _contract_group(sub: SubParsers) -> None:
    unit = ("ef_contract", _CONTRACT)
    command_group(
        sub,
        "efcontract",
        "offtake contracts",
        (
            _E(
                "add",
                "register an offtake contract (draft)",
                *unit,
                ef_offtake.add_contract,
                (
                    _F("code"),
                    _PLANT_REQ,
                    _F("--buyer", **REQ),
                    _F("--starts-on", **REQ),
                    _F("--ends-on", **REQ),
                    _F("--total-tonnes", type=int, **REQ),
                    _F(
                        "--price-usd-per-tonne",
                        kw="price_cents_per_tonne",
                        conv=money("price_per_tonne"),
                        **REQ,
                    ),
                    _F(
                        "--take-or-pay-percent",
                        kw="take_or_pay_bp",
                        conv=percent("take_or_pay"),
                        **REQ,
                    ),
                    _F(
                        "--max-carbon-g-per-mj",
                        kw="max_carbon_tenths_g_per_mj",
                        conv=tenths("max_carbon"),
                        **REQ,
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list contracts with fulfilment position",
                "ef_contracts",
                _CONTRACT,
                ef_offtake.list_contracts,
                (
                    _PLANT_FILTER,
                    _F("--buyer"),
                    _F("--status", choices=ef_offtake.CONTRACT_STATUSES),
                ),
            ),
            _R(
                "show",
                "show one contract",
                *unit,
                ef_offtake.get_contract,
                _CODE_ONLY,
            ),
            _cf.status_leaf(
                "status",
                "draft/active/suspended/expired/terminated",
                "ef_contract",
                ef_offtake.set_contract_status,
                ef_offtake.CONTRACT_STATUSES,
            ),
            lines_report_command(
                "report",
                "offtake fulfilment and take-or-pay shortfall",
                "ef_contract_report",
                ef_reports.contract_report,
                (_PLANT_FILTER, _F("--as-of"), _F("--within-days", type=int, default=90)),
                _contract_lines,
                negative="has_contract_concern",
            ),
        ),
    )


def _shipment_group(sub: SubParsers) -> None:
    unit = ("ef_shipment", _SHIPMENT)
    command_group(
        sub,
        "efshipment",
        "product shipments to buyers",
        (
            _E(
                "add",
                "plan a shipment against a contract, tank and terminal",
                *unit,
                ef_shipments.add_shipment,
                (
                    _F("code"),
                    _CONTRACT_REQ,
                    _TERMINAL_REQ,
                    _TANK_REQ,
                    _F("--quantity-tonnes", type=int, **REQ),
                    _F("--carrier", **REQ),
                    _ON,
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list shipments with carbon snapshot",
                "ef_shipments",
                _SHIPMENT,
                ef_shipments.list_shipments,
                (
                    _CONTRACT_FILTER,
                    _TERMINAL_FILTER,
                    _TANK_FILTER,
                    _F("--status", choices=ef_shipments.SHIPMENT_STATUSES),
                ),
            ),
            _R(
                "show",
                "show one shipment",
                *unit,
                ef_shipments.get_shipment,
                _CODE_ONLY,
            ),
            _cf.status_leaf(
                "status",
                "planned/loading/loaded/in_transit/delivered/rejected/cancelled",
                "ef_shipment",
                ef_shipments.set_shipment_status,
                ef_shipments.SHIPMENT_STATUSES,
                (_ON,),
            ),
        ),
    )


def _safety_group(sub: SubParsers) -> None:
    unit = ("ef_safety_case", _SAFETY)
    command_group(
        sub,
        "efsafety",
        "plant safety cases",
        (
            _E(
                "add",
                "record a safety case (draft)",
                *unit,
                ef_safety.add_safety,
                (
                    _F("code"),
                    _PLANT_REQ,
                    _F("--title", **REQ),
                    _F("--kind", choices=ef_safety.SAFETY_KINDS, **REQ),
                    _F("--issued-on", **REQ),
                    _F("--expires-on", **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list safety cases by expiry",
                "ef_safety_cases",
                _SAFETY,
                ef_safety.list_safety,
                (
                    _PLANT_FILTER,
                    _F("--kind", choices=ef_safety.SAFETY_KINDS),
                    _F("--status", choices=ef_safety.SAFETY_STATUSES),
                ),
            ),
            _R("show", "show one safety case", *unit, ef_safety.get_safety, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "draft/active (second person)/suspended/expired/withdrawn",
                "ef_safety_case",
                ef_safety.set_safety_status,
                ef_safety.SAFETY_STATUSES,
                (_ON,),
            ),
            lines_report_command(
                "report",
                "safety cases expired or expiring; catalysts past due",
                "ef_safety_report",
                ef_reports.safety_report,
                (_F("--as-of"), _F("--within-days", type=int, default=90)),
                _safety_lines,
                negative="has_safety_concern",
            ),
        ),
    )


def _intensity_group(sub: SubParsers) -> None:
    unit = ("ef_intensity_record", _INTENSITY)
    command_group(
        sub,
        "efintensity",
        "energy and carbon intensity records",
        (
            _E(
                "add",
                "record a monthly intensity record",
                *unit,
                ef_intensity.add_intensity,
                (
                    _F("code"),
                    _PLANT_REQ,
                    _F("--period", **REQ),
                    _F("--production-tonnes", type=int, **REQ),
                    _F("--renewable-energy-mwh", type=int, **REQ),
                    _F("--grid-energy-mwh", type=int, **REQ),
                    _F("--hydrogen-tonnes", type=int, **REQ),
                    _F("--co2-captured-tonnes", type=int, **REQ),
                    _F("--co2-emitted-tonnes", type=int, **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list intensity records by month",
                "ef_intensity_records",
                _INTENSITY,
                ef_intensity.list_intensity,
                (
                    _PLANT_FILTER,
                    _F("--period"),
                    _F("--status", choices=ef_intensity.INTENSITY_STATUSES),
                ),
            ),
            _R(
                "show",
                "show one intensity record",
                *unit,
                ef_intensity.get_intensity,
                _CODE_ONLY,
            ),
            _cf.status_leaf(
                "status",
                "recorded/verified (second person)/void",
                "ef_intensity_record",
                ef_intensity.set_intensity_status,
                ef_intensity.INTENSITY_STATUSES,
                (_ON,),
            ),
            lines_report_command(
                "report",
                "verified intensity against limit and design energy",
                "ef_intensity_report",
                ef_reports.intensity_report,
                (_PLANT_FILTER, _F("--as-of")),
                _intensity_lines,
                negative="has_intensity_concern",
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    _plant_group(sub)
    _loop_group(sub)
    _catalyst_group(sub)
    _tank_group(sub)
    _move_group(sub)
    _terminal_group(sub)
    _contract_group(sub)
    _shipment_group(sub)
    _safety_group(sub)
    _intensity_group(sub)
