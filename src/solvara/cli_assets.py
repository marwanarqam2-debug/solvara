"""Asset commands."""

from __future__ import annotations

import argparse
from typing import Any

from solvara import assets
from solvara.render import Payload, kv, table
from solvara.store import Store
from solvara.units import parse_energy_wh, parse_power_w
from solvara.validate import require_actor

_ASSET_KEYS = [
    ("code", "code"), ("site", "site"), ("kind", "kind"), ("name", "name"),
    ("status", "status"), ("rated_kw", "rated kW"), ("capacity_kwh", "capacity kWh"),
    ("installed_on", "installed"),
]


def _add(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    asset = assets.add_asset(
        store,
        require_actor(args.actor),
        code=args.code,
        site_code=args.site,
        kind=args.kind,
        name=args.name,
        rated_power_w=parse_power_w(args.rated_kw, "rated_kw"),
        capacity_wh=parse_energy_wh(args.capacity_kwh, "capacity_kwh")
        if args.capacity_kwh
        else 0,
        installed_on=args.installed_on,
    )
    return {"asset": asset}, kv(asset, _ASSET_KEYS), 0


def _list(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    rows = assets.list_assets(store, site_code=args.site, kind=args.kind, status=args.status)
    lines = table(
        rows,
        [("code", "code"), ("site", "site"), ("kind", "kind"), ("status", "status"),
         ("rated_kw", "rated kW"), ("capacity_kwh", "capacity kWh")],
    )
    return {"assets": rows, "count": len(rows)}, lines, 0


def _show(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    row = assets.get_asset_row(store, args.code)
    rows = assets.list_assets(store, site_code=str(row["site_code"]))
    match = next(item for item in rows if item["code"] == args.code)
    return {"asset": match}, kv(match, _ASSET_KEYS), 0


def _status(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    asset = assets.set_asset_status(store, require_actor(args.actor), args.code, args.status)
    return {"asset": asset}, [f"{asset['code']} is now {asset['status']}"], 0


def register(sub: argparse._SubParsersAction[Any]) -> None:
    asset = sub.add_parser("asset", help="generation and storage assets")
    actions = asset.add_subparsers(dest="asset_action", required=True)
    add = actions.add_parser("add", help="add an asset")
    add.add_argument("code")
    add.add_argument("--site", required=True)
    add.add_argument("--kind", required=True, choices=assets.ASSET_KINDS)
    add.add_argument("--name", required=True)
    add.add_argument("--rated-kw", required=True)
    add.add_argument("--capacity-kwh")
    add.add_argument("--installed-on")
    add.set_defaults(handler=_add)
    listing = actions.add_parser("list", help="list assets")
    listing.add_argument("--site")
    listing.add_argument("--kind", choices=assets.ASSET_KINDS)
    listing.add_argument("--status", choices=assets.ASSET_STATUSES)
    listing.set_defaults(handler=_list)
    show = actions.add_parser("show", help="show one asset")
    show.add_argument("code")
    show.set_defaults(handler=_show)
    status = actions.add_parser("status", help="move an asset through its lifecycle")
    status.add_argument("code")
    status.add_argument("status", choices=assets.ASSET_STATUSES)
    status.set_defaults(handler=_status)
