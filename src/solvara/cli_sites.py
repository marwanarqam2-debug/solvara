"""Site commands."""

from __future__ import annotations

from typing import Any

from solvara import cli_common as cc
from solvara import sites
from solvara.render import Payload, table
from solvara.units import parse_power_w

_SITE_KEYS: cc.Columns = [
    "code",
    "name",
    "kind",
    "status",
    ("grid_limit_kw", "grid limit kW"),
    "timezone",
    ("commissioned_on", "commissioned"),
]
_LIST_KEYS: cc.Columns = [
    "code",
    "name",
    "kind",
    "status",
    ("grid_limit_kw", "grid kW"),
]

_add = cc.entity_handler(
    "site",
    _SITE_KEYS,
    lambda a, s, actor: sites.add_site(
        s,
        actor,
        code=a.code,
        name=a.name,
        kind=a.kind,
        grid_limit_w=parse_power_w(a.grid_limit_kw, "grid_limit_kw"),
        timezone=a.timezone,
        commissioned_on=a.commissioned_on,
    ),
)
_list = cc.list_handler(
    "sites",
    _LIST_KEYS,
    lambda a, s: sites.list_sites(s, status=a.status, kind=a.kind, search=a.search or ""),
)
_show = cc.show_handler("site", _SITE_KEYS, sites.get_site)
_status = cc.status_handler("site", sites.set_site_status)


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
        [
            "kind",
            "status",
            "assets",
            ("rated_w", "rated W"),
            ("capacity_wh", "capacity Wh"),
        ],
    )
    return lines


_capacity = cc.lines_handler(
    "capacity",
    lambda a, s: sites.site_capacity(s, a.code),
    _capacity_lines,
    "over_grid_limit",
)


def register(sub: Any) -> None:
    cc.command_group(
        sub,
        "site",
        "generation sites",
        (
            (
                "add",
                "add a site",
                _add,
                (
                    cc.CODE_ARG,
                    cc.arg("--name", required=True),
                    cc.arg("--kind", required=True, choices=sites.SITE_KINDS),
                    cc.arg("--grid-limit-kw", required=True),
                    cc.arg("--timezone", default="UTC"),
                    cc.arg("--commissioned-on"),
                ),
            ),
            (
                "list",
                "list sites",
                _list,
                (
                    cc.arg("--status", choices=sites.SITE_STATUSES),
                    cc.arg("--kind", choices=sites.SITE_KINDS),
                    cc.arg("--search"),
                ),
            ),
            ("show", "show one site", _show, (cc.CODE_ARG,)),
            (
                "status",
                "move a site through its lifecycle",
                _status,
                (
                    cc.CODE_ARG,
                    cc.arg("status", choices=sites.SITE_STATUSES),
                ),
            ),
            ("capacity", "rated capacity vs grid limit", _capacity, (cc.CODE_ARG,)),
        ),
    )
