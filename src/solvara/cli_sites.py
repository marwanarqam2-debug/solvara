"""Site commands."""

from __future__ import annotations

import argparse
from typing import Any

from solvara import sites
from solvara.cli_common import arg, command_group, listing, showing, status_change
from solvara.render import Payload, kv, table
from solvara.store import Store
from solvara.units import parse_power_w
from solvara.validate import require_actor

_SITE_KEYS = [
    ("code", "code"),
    ("name", "name"),
    ("kind", "kind"),
    ("status", "status"),
    ("grid_limit_kw", "grid limit kW"),
    ("timezone", "timezone"),
    ("commissioned_on", "commissioned"),
]


def _add(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    site = sites.add_site(
        store,
        require_actor(args.actor),
        code=args.code,
        name=args.name,
        kind=args.kind,
        grid_limit_w=parse_power_w(args.grid_limit_kw, "grid_limit_kw"),
        timezone=args.timezone,
        commissioned_on=args.commissioned_on,
    )
    return {"site": site}, kv(site, _SITE_KEYS), 0


def _list(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    rows = sites.list_sites(store, status=args.status, kind=args.kind, search=args.search or "")
    columns = [
        ("code", "code"),
        ("name", "name"),
        ("kind", "kind"),
        ("status", "status"),
        ("grid_limit_kw", "grid kW"),
    ]
    return listing("sites", rows, columns)


def _show(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    return showing("site", sites.get_site(store, args.code), _SITE_KEYS)


def _status(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    return status_change(
        "site",
        args.actor,
        lambda actor: sites.set_site_status(store, actor, args.code, args.status),
    )


def _capacity(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = sites.site_capacity(store, args.code)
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
            ("kind", "kind"),
            ("status", "status"),
            ("assets", "assets"),
            ("rated_w", "rated W"),
            ("capacity_wh", "capacity Wh"),
        ],
    )
    return {"capacity": report}, lines, 1 if report["over_grid_limit"] else 0


def register(sub: Any) -> None:
    command_group(
        sub,
        "site",
        "generation sites",
        (
            (
                "add",
                "add a site",
                _add,
                (
                    arg("code"),
                    arg("--name", required=True),
                    arg("--kind", required=True, choices=sites.SITE_KINDS),
                    arg("--grid-limit-kw", required=True),
                    arg("--timezone", default="UTC"),
                    arg("--commissioned-on"),
                ),
            ),
            (
                "list",
                "list sites",
                _list,
                (
                    arg("--status", choices=sites.SITE_STATUSES),
                    arg("--kind", choices=sites.SITE_KINDS),
                    arg("--search"),
                ),
            ),
            ("show", "show one site", _show, (arg("code"),)),
            (
                "status",
                "move a site through its lifecycle",
                _status,
                (
                    arg("code"),
                    arg("status", choices=sites.SITE_STATUSES),
                ),
            ),
            ("capacity", "rated capacity vs grid limit", _capacity, (arg("code"),)),
        ),
    )
