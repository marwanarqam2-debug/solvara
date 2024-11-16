"""Site commands."""

from __future__ import annotations

from typing import Any

from solvara import energy_balance, site_headroom, sites
from solvara.cli_common import (
    CODE_ARG,
    FROM_ARG,
    TO_ARG,
    Columns,
    arg,
    cmd,
    command_group,
    lines_handler,
)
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


def _balance_lines(report: Payload) -> list[str]:
    rollup = report["rollup"]
    scope = report["site"] or "fleet"
    residual = (
        f"{rollup['residual_kwh']} kWh ({rollup['residual_bp']} bp of sources)"
        if rollup["residual_wh"] is not None
        else "n/a (no complete site)"
    )
    lines = [
        f"{scope} energy balance {report['from']}..{report['to']}:"
        f" {rollup['site_count']} sites ({rollup['complete_sites']} complete,"
        f" {rollup['partial_sites']} partial),"
        f" generated {rollup['generated_wh']} Wh,"
        f" exported {rollup['exported_wh']} Wh,"
        f" imported {rollup['imported_wh']} Wh,"
        f" charge {rollup['battery_charge_wh']} Wh,"
        f" discharge {rollup['battery_discharge_wh']} Wh,"
        f" curtailed ~{rollup['curtailed_wh']} Wh (estimate, memo),"
        f" residual {residual},"
        f" {rollup['over_threshold_sites']} over {report['max_residual_bp']} bp"
    ]
    lines += table(
        list(report["by_site"]),
        [
            "site",
            ("generated_wh", "generated Wh"),
            ("exported_wh", "exported Wh"),
            ("imported_wh", "imported Wh"),
            ("battery_charge_wh", "charge Wh"),
            ("battery_discharge_wh", "discharge Wh"),
            ("curtailed_wh", "curtailed Wh"),
            ("residual_wh", "residual Wh"),
            ("residual_bp", "residual bp"),
            "complete",
            "partial",
        ],
    )
    for entry in report["by_site"]:
        if entry["over_threshold"]:
            lines.append(
                f"over threshold {entry['site']}: residual {entry['residual_wh']} Wh"
                f" ({entry['residual_bp']} bp) exceeds {report['max_residual_bp']} bp;"
                " auxiliary consumption and losses are not separately metered"
            )
        if not entry["complete"]:
            missing = ", ".join(entry["missing_kinds"]) or "clean intervals"
            lines.append(
                f"incomplete {entry['site']}: no honest residual"
                f" (missing {missing}; {entry['negative_intervals']} negative intervals)"
            )
        elif entry["partial"]:
            lines.append(
                f"partial {entry['site']}: {entry['estimated_intervals']} estimated,"
                f" {entry['reset_intervals']} reset,"
                f" {entry['spanning_intervals']} spanning intervals"
            )
    return lines


_balance = lines_handler(
    "energy_balance",
    lambda a, s: energy_balance.energy_balance_report(
        s,
        start_text=a.from_at,
        end_text=a.to_at,
        site_code=a.site,
        max_residual_bp=a.max_residual_bp,
        top=a.top,
    ),
    _balance_lines,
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
                "balance",
                "site energy balance closure: generated/exported/imported/"
                "charge/discharge, curtailed memo estimate and unaccounted"
                " residual (auxiliary + losses, not separately metered);"
                " exit 1 when a complete site residual exceeds"
                " --max-residual-bp",
                _balance,
                FROM_ARG,
                TO_ARG,
                arg("--site", help="restrict to one site CODE"),
                arg(
                    "--max-residual-bp",
                    type=int,
                    default=energy_balance.DEFAULT_MAX_RESIDUAL_BP,
                    help="fail when |residual| exceeds this many bp of" " sources (default 500)",
                ),
                arg("--top", type=int, default=5, help="worst sites to list"),
            ),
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
