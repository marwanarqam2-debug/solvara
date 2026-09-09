"""CLI for district heating networks, substations, sources, storage.

Split from ``cli_district_heat`` at the head seam: field specs and report-line declarations
live here; mutations stay in ``cli_district_heat``, which
import surface.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import dh_reports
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
_NOTE, _ON, _CODE_ONLY = _cf.NOTE_FIELD, _cf.ON_FIELD, _cf.CODE_ONLY_FIELDS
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
