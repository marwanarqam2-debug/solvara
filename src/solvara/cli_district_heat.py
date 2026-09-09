"""CLI for district heating networks, substations, sources, storage."""

from __future__ import annotations  # noqa: I001

from solvara import cli_fields as _cf
from solvara import dh_substations, dh_supply
from solvara import district_heat as dh
from solvara.cli_common import SubParsers, command_group

from solvara.cli_district_heat_fields import (
    _E as _E,
    _L as _L,
    _R as _R,
    _F as _F,
    REQ as REQ,
    energy as energy,
    milli as milli,
    opt as opt,
    or_empty as or_empty,
    percent as percent,
    power as power,
    price as price,
    tenths as tenths,
    lines_report_command as lines_report_command,
    _NETWORK as _NETWORK,
    _SUBSTATION as _SUBSTATION,
    _EXCHANGER as _EXCHANGER,
    _SOURCE as _SOURCE,
    _TANK as _TANK,
    _MOVE as _MOVE,
    _NOTE as _NOTE,
    _ON as _ON,
    _CODE_ONLY as _CODE_ONLY,
    _NETWORK_REQ as _NETWORK_REQ,
    _NETWORK_FILTER as _NETWORK_FILTER,
    _SUBSTATION_REQ as _SUBSTATION_REQ,
    _SUBSTATION_FILTER as _SUBSTATION_FILTER,
    _TANK_REQ as _TANK_REQ,
    _TANK_FILTER as _TANK_FILTER,
    _network_lines as _network_lines,
    _network_group as _network_group,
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
