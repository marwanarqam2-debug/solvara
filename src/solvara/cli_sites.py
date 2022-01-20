"""Site commands."""

from __future__ import annotations

import argparse
from typing import Any

from solvara import sites
from solvara.render import Payload, kv, table
from solvara.store import Store
from solvara.units import parse_power_w
from solvara.validate import require_actor

_SITE_KEYS = [
    ("code", "code"), ("name", "name"), ("kind", "kind"), ("status", "status"),
    ("grid_limit_kw", "grid limit kW"), ("timezone", "timezone"),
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
    lines = table(
        rows,
        [("code", "code"), ("name", "name"), ("kind", "kind"), ("status", "status"),
         ("grid_limit_kw", "grid kW")],
    )
    return {"sites": rows, "count": len(rows)}, lines, 0


def _show(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    rows = [s for s in sites.list_sites(store) if s["code"] == args.code]
    if not rows:
        from solvara.errors import NotFoundError

        raise NotFoundError(f"site not found: {args.code}", code="site_not_found")
    return {"site": rows[0]}, kv(rows[0], _SITE_KEYS), 0


def _status(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    site = sites.set_site_status(store, require_actor(args.actor), args.code, args.status)
    return {"site": site}, [f"{site['code']} is now {site['status']}"], 0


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
        [("kind", "kind"), ("status", "status"), ("assets", "assets"),
         ("rated_w", "rated W"), ("capacity_wh", "capacity Wh")],
    )
    return {"capacity": report}, lines, 1 if report["over_grid_limit"] else 0


def register(sub: argparse._SubParsersAction[Any]) -> None:
    site = sub.add_parser("site", help="generation sites")
    actions = site.add_subparsers(dest="site_action", required=True)
    add = actions.add_parser("add", help="add a site")
    add.add_argument("code")
    add.add_argument("--name", required=True)
    add.add_argument("--kind", required=True, choices=sites.SITE_KINDS)
    add.add_argument("--grid-limit-kw", required=True)
    add.add_argument("--timezone", default="UTC")
    add.add_argument("--commissioned-on")
    add.set_defaults(handler=_add)
    listing = actions.add_parser("list", help="list sites")
    listing.add_argument("--status", choices=sites.SITE_STATUSES)
    listing.add_argument("--kind", choices=sites.SITE_KINDS)
    listing.add_argument("--search")
    listing.set_defaults(handler=_list)
    show = actions.add_parser("show", help="show one site")
    show.add_argument("code")
    show.set_defaults(handler=_show)
    status = actions.add_parser("status", help="move a site through its lifecycle")
    status.add_argument("code")
    status.add_argument("status", choices=sites.SITE_STATUSES)
    status.set_defaults(handler=_status)
    capacity = actions.add_parser("capacity", help="rated capacity vs grid limit")
    capacity.add_argument("code")
    capacity.set_defaults(handler=_capacity)
