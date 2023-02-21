"""Site commands."""

from __future__ import annotations

from typing import Any

from solvara import sites
from solvara.cli_common import CODE_ARG, Columns, cmd, command_group, lines_handler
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
        ),
    )
