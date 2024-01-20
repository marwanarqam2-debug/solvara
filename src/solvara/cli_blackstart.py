"""CLI for black-start units, cranking paths, zones and sequences."""

from __future__ import annotations

from solvara import (
    blackstart,
    cranking_paths,
    islanding,
    resilience_reports,
)
from solvara import (
    cli_fields as _cf,
)
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.render import Payload

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
energy, milli, opt, or_empty = _cf.energy, _cf.milli, _cf.opt, _cf.or_empty
percent, power = _cf.percent, _cf.power
lines_report_command = _cf.lines_report_command
headline_lines = _cf.headline_lines

_UNIT: Columns = [
    "code",
    "site",
    "asset",
    "source_kind",
    ("cranking_kw", "cranking kw"),
    ("cranking_kwh", "cranking kwh"),
    "start_time_seconds",
    "fuel_kind",
    "status",
    "approved_path_count",
    "latest_verified_check_on",
]
_PATH: Columns = [
    "code",
    "unit",
    "site",
    "target_asset",
    "path_kind",
    ("voltage_kv", "kv"),
    ("max_load_kw", "max kw"),
    ("delivered_kw", "delivered kw"),
    "carries_cranking_power",
    "status",
    "approved_by",
]
_ZONE: Columns = [
    "code",
    "site",
    "name",
    "zone_kind",
    ("nominal_voltage_kv", "kv"),
    ("frequency_hz", "hz"),
    ("max_island_load_kw", "max kw"),
    "tier1_demand_w",
    "active_demand_w",
    "headroom_w",
    "status",
]
_LOAD: Columns = [
    "code",
    "zone",
    "site",
    "tier",
    "load_name",
    ("demand_kw", "kw"),
    "shed_priority",
    "sheddable",
    "status",
]
_NOTE = _F("--note", conv=or_empty)
_ON = _F("--on")
_AT = _F("--at")
_CODE_ONLY = (_F("code"),)
_SITE_REQ = _F("--site", kw="site_code", **REQ)
_SITE_FILTER = _F("--site", kw="site_code")
_ZONE_REQ = _F("--zone", kw="zone_code", **REQ)
_ZONE_FILTER = _F("--zone", kw="zone_code")
_UNIT_REQ = _F("--unit", kw="unit_code", **REQ)
_UNIT_FILTER = _F("--unit", kw="unit_code")


def _readiness_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['ready_count']} of {report['available_count']} available"
        f" units ready as of {report['as_of']};"
        f" {report['stale_count']} stale, {report['unchecked_count']} unchecked",
        (
            list(report["units"]),
            ["unit", "site", "status", "checked_on", "age_days", "level_bp", "ready"],
        ),
    )


def _balance_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['zone_count']} zones, {report['uncovered_count']} islandable"
        f" zones cannot cover tier-1 load; tier-1 total"
        f" {report['total_tier1_kw']} kW",
        (
            list(report["zones"]),
            [
                "zone",
                "site",
                "status",
                "tier1_demand_w",
                "active_demand_w",
                "headroom_w",
                "available_cranking_w",
                "can_island",
            ],
        ),
    )


def _unit_group(sub: SubParsers) -> None:
    unit = ("blackstart_unit", _UNIT)
    command_group(
        sub,
        "blackstart",
        "black-start units and readiness reporting",
        (
            _E(
                "add",
                "register a black-start unit on an asset",
                *unit,
                blackstart.add_unit,
                (
                    _F("code"),
                    _SITE_REQ,
                    _F("--asset", kw="asset_code", **REQ),
                    _F("--source-kind", choices=blackstart.SOURCE_KINDS, **REQ),
                    _F(
                        "--cranking-kw",
                        kw="cranking_power_w",
                        conv=power("cranking_kw"),
                        **REQ,
                    ),
                    _F(
                        "--cranking-kwh",
                        kw="cranking_energy_wh",
                        conv=energy("cranking_kwh"),
                        **REQ,
                    ),
                    _F("--start-seconds", kw="start_time_seconds", type=int, **REQ),
                    _F("--fuel-kind", choices=blackstart.FUEL_KINDS, **REQ),
                    _F(
                        "--min-reserve-percent",
                        kw="min_reserve_bp",
                        conv=percent("min_reserve"),
                        default="20",
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list black-start units with path and check rollups",
                "blackstart_units",
                _UNIT,
                blackstart.list_units,
                (
                    _SITE_FILTER,
                    _F("--asset", kw="asset_code"),
                    _F("--status", choices=blackstart.UNIT_STATUSES),
                    _F("--source-kind", choices=blackstart.SOURCE_KINDS),
                    _F("--fuel-kind", choices=blackstart.FUEL_KINDS),
                ),
            ),
            _R("show", "show one black-start unit", *unit, blackstart.get_unit, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "registered/available/unavailable/maintenance/retired",
                "blackstart_unit",
                blackstart.set_unit_status,
                blackstart.UNIT_STATUSES,
            ),
            lines_report_command(
                "report",
                "readiness of available units; exit 1 while any is not ready",
                "readiness_report",
                resilience_reports.readiness_report,
                (
                    _F("--as-of", **REQ),
                    _SITE_FILTER,
                    _F("--within-days", type=int, default=30),
                ),
                _readiness_lines,
                negative="not_ready",
            ),
        ),
    )


def _path_group(sub: SubParsers) -> None:
    unit = ("cranking_path", _PATH)
    command_group(
        sub,
        "crankpath",
        "cranking paths from black-start units",
        (
            _E(
                "add",
                "draft a cranking path for a unit",
                *unit,
                cranking_paths.add_path,
                (
                    _F("code"),
                    _UNIT_REQ,
                    _F("--path-kind", choices=cranking_paths.PATH_KINDS, **REQ),
                    _F(
                        "--voltage-kv",
                        kw="voltage_kv_milli",
                        conv=milli("voltage_kv"),
                        **REQ,
                    ),
                    _F("--max-load-kw", kw="max_load_w", conv=power("max_load_kw"), **REQ),
                    _F(
                        "--losses-percent",
                        kw="losses_bp",
                        conv=percent("losses"),
                        default="0",
                    ),
                    _F("--switching-steps", type=int, default=1),
                    _F("--target-asset", kw="target_asset_code"),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list cranking paths with delivered power",
                "cranking_paths",
                _PATH,
                cranking_paths.list_paths,
                (
                    _UNIT_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=cranking_paths.PATH_STATUSES),
                    _F("--path-kind", choices=cranking_paths.PATH_KINDS),
                ),
            ),
            _R("show", "show one cranking path", *unit, cranking_paths.get_path, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "draft/approved (second person)/suspended/retired",
                "cranking_path",
                cranking_paths.set_path_status,
                cranking_paths.PATH_STATUSES,
                (_ON,),
            ),
        ),
    )


def _zone_group(sub: SubParsers) -> None:
    unit = ("island_zone", _ZONE)
    command_group(
        sub,
        "islandzone",
        "islandable microgrid zones",
        (
            _E(
                "add",
                "plan an islandable zone at a site",
                *unit,
                islanding.add_zone,
                (
                    _F("code"),
                    _SITE_REQ,
                    _F("--name", **REQ),
                    _F("--zone-kind", choices=islanding.ZONE_KINDS, **REQ),
                    _F(
                        "--voltage-kv",
                        kw="nominal_voltage_kv_milli",
                        conv=milli("voltage_kv"),
                        **REQ,
                    ),
                    _F(
                        "--frequency-hz",
                        kw="frequency_milli_hz",
                        conv=milli("frequency_hz"),
                        default="50",
                    ),
                    _F(
                        "--max-load-kw",
                        kw="max_island_load_w",
                        conv=power("max_load_kw"),
                        **REQ,
                    ),
                    _F(
                        "--min-generation-kw",
                        kw="min_generation_w",
                        conv=power("min_generation_kw"),
                        default="0",
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list island zones with tier demand and headroom",
                "island_zones",
                _ZONE,
                islanding.list_zones,
                (
                    _SITE_FILTER,
                    _F("--status", choices=islanding.ZONE_STATUSES),
                    _F("--zone-kind", choices=islanding.ZONE_KINDS),
                ),
            ),
            _R("show", "show one island zone", *unit, islanding.get_zone, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "planned/islandable/islanded/grid_connected/retired",
                "island_zone",
                islanding.set_zone_status,
                islanding.ZONE_STATUSES,
            ),
            lines_report_command(
                "balance",
                "tier demand vs available cranking; exit 1 while uncovered",
                "zone_balance",
                resilience_reports.zone_balance,
                (_SITE_FILTER, _F("--status", choices=islanding.ZONE_STATUSES)),
                _balance_lines,
                negative="uncovered",
            ),
        ),
    )


def _load_group(sub: SubParsers) -> None:
    unit = ("critical_load", _LOAD)
    command_group(
        sub,
        "critload",
        "critical-load tiers inside island zones",
        (
            _E(
                "add",
                "register a critical load in a zone",
                *unit,
                islanding.add_load,
                (
                    _F("code"),
                    _ZONE_REQ,
                    _F("--tier", type=int, **REQ),
                    _F("--load-name", **REQ),
                    _F("--demand-kw", kw="demand_w", conv=power("demand_kw"), **REQ),
                    _F("--shed-priority", type=int, **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list critical loads by zone and shed priority",
                "critical_loads",
                _LOAD,
                islanding.list_loads,
                (
                    _ZONE_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=islanding.LOAD_STATUSES),
                ),
            ),
            _R("show", "show one critical load", *unit, islanding.get_load, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "active/suspended/retired",
                "critical_load",
                islanding.set_load_status,
                islanding.LOAD_STATUSES,
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    _unit_group(sub)
    _path_group(sub)
    _zone_group(sub)
    _load_group(sub)
