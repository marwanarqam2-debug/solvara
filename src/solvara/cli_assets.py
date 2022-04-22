"""Asset commands."""

from __future__ import annotations

import argparse
from typing import Any

from solvara import assets
from solvara.cli_common import (
    CODE_ARG,
    SITE_ARG,
    arg,
    command_group,
    listing,
    show_handler,
    status_handler,
)
from solvara.render import Payload, kv
from solvara.store import Store
from solvara.units import parse_energy_wh, parse_power_w
from solvara.validate import require_actor

_ASSET_KEYS = [
    ("code", "code"),
    ("site", "site"),
    ("kind", "kind"),
    ("name", "name"),
    ("status", "status"),
    ("rated_kw", "rated kW"),
    ("capacity_kwh", "capacity kWh"),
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
        capacity_wh=parse_energy_wh(args.capacity_kwh, "capacity_kwh") if args.capacity_kwh else 0,
        installed_on=args.installed_on,
    )
    return {"asset": asset}, kv(asset, _ASSET_KEYS), 0


def _list(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    rows = assets.list_assets(store, site_code=args.site, kind=args.kind, status=args.status)
    columns = [
        ("code", "code"),
        ("site", "site"),
        ("kind", "kind"),
        ("status", "status"),
        ("rated_kw", "rated kW"),
        ("capacity_kwh", "capacity kWh"),
    ]
    return listing("assets", rows, columns)


_show = show_handler("asset", _ASSET_KEYS, assets.get_asset)


_status = status_handler("asset", assets.set_asset_status)


def register(sub: Any) -> None:
    command_group(
        sub,
        "asset",
        "generation and storage assets",
        (
            (
                "add",
                "add an asset",
                _add,
                (
                    CODE_ARG,
                    SITE_ARG,
                    arg("--kind", required=True, choices=assets.ASSET_KINDS),
                    arg("--name", required=True),
                    arg("--rated-kw", required=True),
                    arg("--capacity-kwh"),
                    arg("--installed-on"),
                ),
            ),
            (
                "list",
                "list assets",
                _list,
                (
                    arg("--site"),
                    arg("--kind", choices=assets.ASSET_KINDS),
                    arg("--status", choices=assets.ASSET_STATUSES),
                ),
            ),
            ("show", "show one asset", _show, (CODE_ARG,)),
            (
                "status",
                "move an asset through its lifecycle",
                _status,
                (
                    CODE_ARG,
                    arg("status", choices=assets.ASSET_STATUSES),
                ),
            ),
        ),
    )
