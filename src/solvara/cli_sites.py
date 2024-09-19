"""Site commands."""

from __future__ import annotations

from typing import Any

from solvara import site_headroom, sites
from solvara.cli_common import CODE_ARG, Columns, arg, cmd, command_group, lines_handler
from solvara.cli_fields import (
    REQ,
    entity_command,
    field,
    list_command,
    or_empty,
    power,
    read_command,
    status_command,
)
from solvara.render import Payload, table

_KEYS: Columns = [
    "code",
    "name",
    "kind",
    "status",
    ("grid_limit_kw", "grid limit kW"),
    "timezone",
    ("commissioned_on", "commissioned"),
]
_LIST_KEYS: Columns = ["code", "name", "kind", "status", ("grid_limit_kw", "grid kW")]
_E, _L, _R, _F = entity_command, list_command, read_command, field


def _capacity_lines(report: Payload) -> list[str]:
    lines = [
        f"site {report['site']} ({report['status']})",
        f"grid limit W: {report['grid_limit_w']}",
        f"operating rated W: {report['operating_rated_w']}",
        f"installed rated W: {report['installed_rated_w']}",
        f"over grid limit: {report['over_grid_limit']}",
    ]
    lines += table(
        list(report["breakdown"]),
        ["kind", "status", "assets", ("rated_w", "rated W"), ("capacity_wh", "capacity Wh")],
    )
    return lines


_capacity = lines_handler(
    "capacity", lambda a, s: sites.site_capacity(s, a.code), _capacity_lines, "over_grid_limit"
)


def _headroom_lines(report: Payload) -> list[str]:
    """Headline rollup, tightest-first site table, then chase lists.

    Over/near sites and pipeline projections are what an operator
    must act on, so they render as named lines under the table
    rather than bare counts.
    """
    rollup = report["rollup"]
    scope = report["site"] or "fleet"
    headroom_kw = rollup["headroom_kw"] if rollup["headroom_kw"] is not None else "n/a"
    lines = [
        f"{scope} grid headroom: {rollup['sites']} sites"
        f" ({rollup['limited_sites']} limited, {rollup['no_grid_limit_sites']} no limit),"
        f" operating {rollup['operating_rated_kw']} kW,"
        f" pipeline {rollup['pipeline_rated_kw']} kW,"
        f" net headroom {headroom_kw} kW,"
        f" {rollup['over_limit_sites']} over limit,"
        f" {rollup['near_limit_sites']} near limit"
        f" (warn below {report['warn_bp']} bp),"
        f" {rollup['pipeline_exceed_sites']} pipeline over limit"
    ]
    lines += table(
        list(report["sites"]),
        [
            "site",
            "kind",
            "status",
            ("grid_limit_kw", "limit kW"),
            ("operating_rated_kw", "operating kW"),
            ("pipeline_rated_kw", "pipeline kW"),
            ("headroom_kw", "headroom kW"),
            ("headroom_bp", "headroom bp"),
            ("utilisation_bp", "util bp"),
            "state",
        ],
    )
    for entry in report["sites"]:
        if entry["over_limit"]:
            lines.append(
                f"over limit {entry['site']}: operating {entry['operating_rated_kw']} kW"
                f" exceeds limit {entry['grid_limit_kw']} kW by {entry['excess_w']} W"
                f" (headroom {entry['headroom_bp']} bp)"
            )
        elif entry["near_limit"]:
            lines.append(
                f"near limit {entry['site']}: headroom {entry['headroom_kw']} kW"
                f" ({entry['headroom_bp']} bp) below warn {report['warn_bp']} bp"
            )
        if entry["pipeline_would_exceed"]:
            lines.append(
                f"pipeline over limit {entry['site']}: projected"
                f" {entry['projected_rated_kw']} kW vs limit {entry['grid_limit_kw']} kW"
                f" (pipeline {entry['pipeline_rated_kw']} kW)"
            )
        if entry["no_grid_limit"]:
            lines.append(
                f"no grid limit {entry['site']}: operating"
                f" {entry['operating_rated_kw']} kW with no recorded limit"
            )
    return lines


_headroom = lines_handler(
    "headroom",
    lambda a, s: site_headroom.headroom_report(s, site_code=a.site, warn_bp=a.warn_bp),
    _headroom_lines,
    # Exit 1 on any site over its limit or below the warn headroom;
    # a pipeline projection over the limit warns at 0.
    lambda report: bool(report["attention_required"]),
)


def register(sub: Any) -> None:
    command_group(
        sub,
        "site",
        "generation sites",
        (
            _E(
                "add",
                "add a site",
                "site",
                _KEYS,
                sites.add_site,
                (
                    _F("code"),
                    _F("--name", **REQ),
                    _F("--kind", choices=sites.SITE_KINDS, **REQ),
                    _F("--grid-limit-kw", kw="grid_limit_w", conv=power("grid_limit_kw"), **REQ),
                    _F("--timezone", default="UTC"),
                    _F("--commissioned-on"),
                ),
            ),
            _L(
                "list",
                "list sites",
                "sites",
                _LIST_KEYS,
                sites.list_sites,
                (
                    _F("--status", choices=sites.SITE_STATUSES),
                    _F("--kind", choices=sites.SITE_KINDS),
                    _F("--search", conv=or_empty),
                ),
            ),
            _R("show", "show one site", "site", _KEYS, sites.get_site, (_F("code"),)),
            status_command(
                "status",
                "move a site through its lifecycle",
                "site",
                sites.set_site_status,
                (_F("code"), _F("status", choices=sites.SITE_STATUSES)),
            ),
            cmd("capacity", "rated capacity vs grid limit", _capacity, CODE_ARG),
            cmd(
                "headroom",
                "fleet grid headroom vs static site limits, pipeline and"
                " near/over-limit sites (exit 1 over limit or below --warn-bp)",
                _headroom,
                arg("--site", help="restrict to one site CODE"),
                arg(
                    "--warn-bp",
                    type=int,
                    default=site_headroom.DEFAULT_WARN_BP,
                    help="fail when headroom is below this many bp of the" " limit (default 1000)",
                ),
            ),
        ),
    )
