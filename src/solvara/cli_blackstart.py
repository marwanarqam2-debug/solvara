"""CLI for black-start units, cranking paths, zones and sequences."""

from __future__ import annotations  # noqa: I001

from solvara import (
    cranking_paths,
    islanding,
    resilience_reports,
)
from solvara import (
    cli_fields as _cf,
)
from solvara.cli_common import SubParsers, command_group

from solvara.cli_blackstart_fields import (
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
    lines_report_command as lines_report_command,
    headline_lines as headline_lines,
    _UNIT as _UNIT,
    _PATH as _PATH,
    _ZONE as _ZONE,
    _LOAD as _LOAD,
    _AT as _AT,
    _ZONE_REQ as _ZONE_REQ,
    _ZONE_FILTER as _ZONE_FILTER,
    _UNIT_REQ as _UNIT_REQ,
    _UNIT_FILTER as _UNIT_FILTER,
    _readiness_lines as _readiness_lines,
    _balance_lines as _balance_lines,
    _unit_group as _unit_group,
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
                    _cf.NOTE_FIELD,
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
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=cranking_paths.PATH_STATUSES),
                    _F("--path-kind", choices=cranking_paths.PATH_KINDS),
                ),
            ),
            _R(
                "show",
                "show one cranking path",
                *unit,
                cranking_paths.get_path,
                _cf.CODE_ONLY_FIELDS,
            ),
            _cf.status_leaf(
                "status",
                "draft/approved (second person)/suspended/retired",
                "cranking_path",
                cranking_paths.set_path_status,
                cranking_paths.PATH_STATUSES,
                (_cf.ON_FIELD,),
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
                    _cf.SITE_FIELD,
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
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list island zones with tier demand and headroom",
                "island_zones",
                _ZONE,
                islanding.list_zones,
                (
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=islanding.ZONE_STATUSES),
                    _F("--zone-kind", choices=islanding.ZONE_KINDS),
                ),
            ),
            _R("show", "show one island zone", *unit, islanding.get_zone, _cf.CODE_ONLY_FIELDS),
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
                (_cf.SITE_FILTER_FIELD, _F("--status", choices=islanding.ZONE_STATUSES)),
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
                    _cf.NOTE_FIELD,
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
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=islanding.LOAD_STATUSES),
                ),
            ),
            _R("show", "show one critical load", *unit, islanding.get_load, _cf.CODE_ONLY_FIELDS),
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
