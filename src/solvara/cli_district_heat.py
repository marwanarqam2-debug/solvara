"""CLI for district heating networks, substations, sources, storage."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import dh_reports, dh_substations, dh_supply
from solvara import district_heat as dh
from solvara.cli_common import Columns, SubParsers, command_group

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
energy, milli, opt, or_empty = _cf.energy, _cf.milli, _cf.opt, _cf.or_empty
percent, power, price, tenths = _cf.percent, _cf.power, _cf.price, _cf.tenths
lines_report_command = _cf.lines_report_command

_NETWORK: Columns = [
    "code",
    "site",
    "name",
    "generation",
    ("capacity_kw", "kW"),
    "contracted_bp",
    "source_cover_bp",
    "storage_fill_bp",
    "status",
]
_SUBSTATION: Columns = [
    "code",
    "network",
    "name",
    "kind",
    ("contracted_kw", "kW"),
    "exchanger_cover_bp",
    "isolated",
    "status",
]
_EXCHANGER: Columns = [
    "code",
    "substation",
    "network",
    "kind",
    ("rated_kw", "kW"),
    "efficiency_bp",
    "status",
]
_SOURCE: Columns = [
    "code",
    "network",
    "name",
    "kind",
    ("capacity_kw", "kW"),
    "supply_c",
    "meets_design_supply",
    "status",
]
_TANK: Columns = [
    "code",
    "network",
    "name",
    ("capacity_kwh", "kWh"),
    ("stored_kwh", "stored kWh"),
    "fill_bp",
    "status",
]
_MOVE: Columns = [
    "code",
    "tank",
    "network",
    "kind",
    ("energy_kwh", "kWh"),
    "occurred_on",
    "status",
]
_NOTE = _F("--note", conv=or_empty)
_ON = _F("--on")
_CODE_ONLY = (_F("code"),)
_NETWORK_REQ = _F("--network", kw="network_code", **REQ)
_NETWORK_FILTER = _F("--network", kw="network_code")
_SUBSTATION_REQ = _F("--substation", kw="substation_code", **REQ)
_SUBSTATION_FILTER = _F("--substation", kw="substation_code")
_TANK_REQ = _F("--tank", kw="tank_code", **REQ)
_TANK_FILTER = _F("--tank", kw="tank_code")

_network_lines = _cf.report_lines(
    "{network_count} heat networks as of {as_of}: contracted {contracted_w} W, "
    "active sources {source_capacity_w} W",
    (
        "networks",
        [
            "network",
            "site",
            "status",
            "contracted_bp",
            "source_cover_bp",
            "waste_heat_share_bp",
            "storage_fill_bp",
            "cover_concern",
        ],
    ),
)


def _network_group(sub: SubParsers) -> None:
    unit = ("dh_network", _NETWORK)
    command_group(
        sub,
        "dhnetwork",
        "district heating network register",
        (
            _E(
                "add",
                "register a district heating network at a site",
                *unit,
                dh.add_network,
                (
                    _F("code"),
                    _F("--site", kw="site_code", **REQ),
                    _F("--name", **REQ),
                    _F("--generation", choices=dh.GENERATIONS, **REQ),
                    _F("--capacity-kw", kw="capacity_w", conv=power("capacity"), **REQ),
                    _F(
                        "--design-supply-c",
                        kw="design_supply_tenths_c",
                        conv=tenths("design_supply"),
                        **REQ,
                    ),
                    _F(
                        "--design-return-c",
                        kw="design_return_tenths_c",
                        conv=tenths("design_return"),
                        **REQ,
                    ),
                    _F(
                        "--max-pressure-bar",
                        kw="max_pressure_milli_bar",
                        conv=milli("max_pressure"),
                        **REQ,
                    ),
                    _F(
                        "--loss-target-percent",
                        kw="loss_target_bp",
                        conv=percent("loss_target"),
                        **REQ,
                    ),
                    _F(
                        "--heat-price-usd-per-kwh",
                        kw="heat_price_micro_cents_per_kwh",
                        conv=price("heat_price"),
                        **REQ,
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list networks with contracted and source cover",
                "dh_networks",
                _NETWORK,
                dh.list_networks,
                (
                    _F("--site", kw="site_code"),
                    _F("--status", choices=dh.NETWORK_STATUSES),
                    _F("--generation", choices=dh.GENERATIONS),
                ),
            ),
            _R("show", "show one network", *unit, dh.get_network, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "draft/active/suspended/retired",
                "dh_network",
                dh.set_network_status,
                dh.NETWORK_STATUSES,
                (_ON,),
            ),
            lines_report_command(
                "report",
                "contracted load and source cover by network",
                "dh_network_report",
                dh_reports.network_report,
                (_F("--site", kw="site_code"), _F("--as-of")),
                _network_lines,
                negative="has_cover_shortfall",
            ),
        ),
    )


def _substation_group(sub: SubParsers) -> None:
    unit = ("dh_substation", _SUBSTATION)
    command_group(
        sub,
        "dhsubstation",
        "heat substation register",
        (
            _E(
                "add",
                "register a substation contracting network capacity",
                *unit,
                dh_substations.add_substation,
                (
                    _F("code"),
                    _NETWORK_REQ,
                    _F("--name", **REQ),
                    _F("--kind", choices=dh_substations.SUBSTATION_KINDS, **REQ),
                    _F("--contracted-kw", kw="contracted_w", conv=power("contracted"), **REQ),
                    _F(
                        "--design-supply-c",
                        kw="design_supply_tenths_c",
                        conv=tenths("design_supply"),
                        **REQ,
                    ),
                    _F(
                        "--design-return-c",
                        kw="design_return_tenths_c",
                        conv=tenths("design_return"),
                        **REQ,
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list substations with exchanger cover",
                "dh_substations",
                _SUBSTATION,
                dh_substations.list_substations,
                (
                    _NETWORK_FILTER,
                    _F("--status", choices=dh.PLANNED_STATUSES),
                    _F("--kind", choices=dh_substations.SUBSTATION_KINDS),
                ),
            ),
            _R("show", "show one substation", *unit, dh_substations.get_substation, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "planned/active/maintenance/retired",
                "dh_substation",
                dh_substations.set_substation_status,
                dh.PLANNED_STATUSES,
            ),
        ),
    )


def _exchanger_group(sub: SubParsers) -> None:
    unit = ("dh_exchanger", _EXCHANGER)
    command_group(
        sub,
        "dhexchanger",
        "heat exchanger register",
        (
            _E(
                "add",
                "register a heat exchanger at a substation",
                *unit,
                dh_substations.add_exchanger,
                (
                    _F("code"),
                    _SUBSTATION_REQ,
                    _F("--kind", choices=dh_substations.EXCHANGER_KINDS, **REQ),
                    _F("--rated-kw", kw="rated_w", conv=power("rated"), **REQ),
                    _F(
                        "--approach-c",
                        kw="approach_tenths_c",
                        conv=tenths("approach"),
                        **REQ,
                    ),
                    _F(
                        "--efficiency-percent",
                        kw="efficiency_bp",
                        conv=percent("efficiency"),
                        **REQ,
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list heat exchangers",
                "dh_exchangers",
                _EXCHANGER,
                dh_substations.list_exchangers,
                (
                    _SUBSTATION_FILTER,
                    _NETWORK_FILTER,
                    _F("--status", choices=dh.PLANNED_STATUSES),
                    _F("--kind", choices=dh_substations.EXCHANGER_KINDS),
                ),
            ),
            _R("show", "show one heat exchanger", *unit, dh_substations.get_exchanger, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "planned/active/maintenance/retired",
                "dh_exchanger",
                dh_substations.set_exchanger_status,
                dh.PLANNED_STATUSES,
            ),
        ),
    )


def _source_group(sub: SubParsers) -> None:
    unit = ("dh_heat_source", _SOURCE)
    command_group(
        sub,
        "dhsource",
        "heat source register (waste heat, geothermal, biomass, heat pumps)",
        (
            _E(
                "add",
                "register a heat source feeding a network",
                *unit,
                dh_supply.add_source,
                (
                    _F("code"),
                    _NETWORK_REQ,
                    _F("--name", **REQ),
                    _F("--kind", choices=dh_supply.SOURCE_KINDS, **REQ),
                    _F("--capacity-kw", kw="capacity_w", conv=power("capacity"), **REQ),
                    _F("--supply-c", kw="supply_tenths_c", conv=tenths("supply"), **REQ),
                    _F(
                        "--min-output-percent",
                        kw="min_output_bp",
                        conv=percent("min_output"),
                        **REQ,
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list heat sources with design-supply position",
                "dh_heat_sources",
                _SOURCE,
                dh_supply.list_sources,
                (
                    _NETWORK_FILTER,
                    _F("--status", choices=dh.PLANNED_STATUSES),
                    _F("--kind", choices=dh_supply.SOURCE_KINDS),
                ),
            ),
            _R("show", "show one heat source", *unit, dh_supply.get_source, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "planned/active/maintenance/retired",
                "dh_heat_source",
                dh_supply.set_source_status,
                dh.PLANNED_STATUSES,
            ),
        ),
    )


def _tank_group(sub: SubParsers) -> None:
    unit = ("dh_storage_tank", _TANK)
    command_group(
        sub,
        "dhtank",
        "thermal storage tank register",
        (
            _E(
                "add",
                "register a thermal storage tank on a network",
                *unit,
                dh_supply.add_tank,
                (
                    _F("code"),
                    _NETWORK_REQ,
                    _F("--name", **REQ),
                    _F("--volume-m3", kw="volume_milli_m3", conv=milli("volume"), **REQ),
                    _F("--capacity-kwh", kw="capacity_wh", conv=energy("capacity"), **REQ),
                    _F("--max-charge-kw", kw="max_charge_w", conv=power("max_charge"), **REQ),
                    _F(
                        "--max-discharge-kw",
                        kw="max_discharge_w",
                        conv=power("max_discharge"),
                        **REQ,
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list storage tanks with fill",
                "dh_storage_tanks",
                _TANK,
                dh_supply.list_tanks,
                (_NETWORK_FILTER, _F("--status", choices=dh.PLANNED_STATUSES)),
            ),
            _R("show", "show one storage tank", *unit, dh_supply.get_tank, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "planned/active/maintenance/retired",
                "dh_storage_tank",
                dh_supply.set_tank_status,
                dh.PLANNED_STATUSES,
            ),
        ),
    )


def _move_group(sub: SubParsers) -> None:
    unit = ("dh_storage_move", _MOVE)
    command_group(
        sub,
        "dhtankmove",
        "storage charge/discharge moves",
        (
            _E(
                "add",
                "record a draft charge or discharge move",
                *unit,
                dh_supply.add_move,
                (
                    _F("code"),
                    _TANK_REQ,
                    _F("--kind", choices=dh_supply.MOVE_KINDS, **REQ),
                    _F("--energy-kwh", kw="energy_wh", conv=energy("energy"), **REQ),
                    _F("--occurred-on", **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list storage moves",
                "dh_storage_moves",
                _MOVE,
                dh_supply.list_moves,
                (
                    _TANK_FILTER,
                    _NETWORK_FILTER,
                    _F("--status", choices=dh_supply.MOVE_STATUSES),
                    _F("--kind", choices=dh_supply.MOVE_KINDS),
                ),
            ),
            _R("show", "show one storage move", *unit, dh_supply.get_move, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "draft/confirmed (second person, moves heat)/void",
                "dh_storage_move",
                dh_supply.set_move_status,
                dh_supply.MOVE_STATUSES,
                (_ON,),
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    from solvara import cli_dh_ops

    _network_group(sub)
    _substation_group(sub)
    _exchanger_group(sub)
    _source_group(sub)
    _tank_group(sub)
    _move_group(sub)
    cli_dh_ops.register(sub)
