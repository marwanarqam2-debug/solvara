"""Meter and reading commands."""

from __future__ import annotations

import argparse
from typing import Any

from solvara import metering
from solvara.cli_common import listing, showing
from solvara.render import Payload, kv, table
from solvara.store import Store
from solvara.timeutil import parse_instant
from solvara.units import parse_energy_wh
from solvara.validate import require_actor

_METER_KEYS = [
    ("code", "code"),
    ("site", "site"),
    ("asset", "asset"),
    ("kind", "kind"),
    ("status", "status"),
    ("multiplier", "multiplier"),
    ("installed_on", "installed"),
]


def _meter_add(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    meter = metering.add_meter(
        store,
        require_actor(args.actor),
        code=args.code,
        site_code=args.site,
        kind=args.kind,
        asset_code=args.asset,
        multiplier=args.multiplier,
        installed_on=args.installed_on,
    )
    return {"meter": meter}, kv(meter, _METER_KEYS), 0


def _meter_list(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    rows = metering.list_meters(store, site_code=args.site, kind=args.kind, status=args.status)
    columns = [
        ("code", "code"),
        ("site", "site"),
        ("asset", "asset"),
        ("kind", "kind"),
        ("status", "status"),
        ("multiplier", "x"),
    ]
    return listing("meters", rows, columns)


def _meter_show(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    return showing("meter", metering.get_meter(store, args.code), _METER_KEYS)


def _meter_retire(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    meter = metering.retire_meter(store, require_actor(args.actor), args.code)
    return {"meter": meter}, [f"{meter['code']} is now retired"], 0


def _reading_add(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    reading = metering.add_reading(
        store,
        require_actor(args.actor),
        meter_code=args.meter,
        at=args.at,
        cumulative_wh=parse_energy_wh(args.cumulative_kwh, "cumulative_kwh"),
        quality=args.quality,
        is_reset=args.reset,
        note=args.note or "",
    )
    lines = [
        f"{reading['meter']} at {reading['at']}: {reading['cumulative_kwh']} kWh"
        f" delta {reading['delta_kwh']} kWh"
    ]
    return {"reading": reading}, lines, 0


def _reading_list(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    rows = metering.list_readings(store, args.meter, since=args.since, until=args.until)
    columns = [
        ("at", "at"),
        ("cumulative_kwh", "cumulative kWh"),
        ("delta_kwh", "delta kWh"),
        ("quality", "quality"),
        ("partial", "partial"),
    ]
    return listing("readings", rows, columns)


def _energy(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = metering.energy_between(
        store,
        site_code=args.site,
        kind=args.kind,
        start=parse_instant(args.from_at, "from"),
        end=parse_instant(args.to_at, "to"),
    )
    lines = [
        f"{report['site']} {report['kind']} {report['from']}..{report['to']}:"
        f" {report['energy_kwh']} kWh over {report['intervals']} intervals"
        + (" (partial)" if report["partial"] else "")
    ]
    lines += table(
        list(report["meters"]),
        [("meter", "meter"), ("energy_wh", "Wh"), ("partial", "partial")],
    )
    return {"energy": report}, lines, 1 if report["partial"] else 0


def register(sub: Any) -> None:
    meter = sub.add_parser("meter", help="meters")
    actions = meter.add_subparsers(dest="meter_action", required=True)
    add = actions.add_parser("add", help="add a meter")
    add.add_argument("code")
    add.add_argument("--site", required=True)
    add.add_argument("--kind", required=True, choices=metering.METER_KINDS)
    add.add_argument("--asset")
    add.add_argument("--multiplier", type=int, default=1)
    add.add_argument("--installed-on")
    add.set_defaults(handler=_meter_add)
    listing_parser = actions.add_parser("list", help="list meters")
    listing_parser.add_argument("--site")
    listing_parser.add_argument("--kind", choices=metering.METER_KINDS)
    listing_parser.add_argument("--status", choices=metering.METER_STATUSES)
    listing_parser.set_defaults(handler=_meter_list)
    show = actions.add_parser("show", help="show one meter")
    show.add_argument("code")
    show.set_defaults(handler=_meter_show)
    retire = actions.add_parser("retire", help="retire a meter")
    retire.add_argument("code")
    retire.set_defaults(handler=_meter_retire)

    reading = sub.add_parser("reading", help="cumulative meter readings")
    reading_actions = reading.add_subparsers(dest="reading_action", required=True)
    radd = reading_actions.add_parser("add", help="record a reading")
    radd.add_argument("meter")
    radd.add_argument("--at", required=True)
    radd.add_argument("--cumulative-kwh", required=True)
    radd.add_argument("--quality", choices=metering.READING_QUALITIES, default="actual")
    radd.add_argument("--reset", action="store_true")
    radd.add_argument("--note")
    radd.set_defaults(handler=_reading_add)
    rlist = reading_actions.add_parser("list", help="list readings with deltas")
    rlist.add_argument("meter")
    rlist.add_argument("--since")
    rlist.add_argument("--until")
    rlist.set_defaults(handler=_reading_list)

    energy = sub.add_parser("energy", help="energy by meter kind over a window")
    energy.add_argument("--site", required=True)
    energy.add_argument("--kind", required=True, choices=metering.METER_KINDS)
    energy.add_argument("--from", dest="from_at", required=True)
    energy.add_argument("--to", dest="to_at", required=True)
    energy.set_defaults(handler=_energy)
