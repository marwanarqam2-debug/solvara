"""Meter and reading commands."""

from __future__ import annotations

import argparse
from typing import Any

from solvara import metering
from solvara.cli_common import arg, command_group, listing, showing, single_command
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
    command_group(
        sub,
        "meter",
        "meters",
        (
            (
                "add",
                "add a meter",
                _meter_add,
                (
                    arg("code"),
                    arg("--site", required=True),
                    arg("--kind", required=True, choices=metering.METER_KINDS),
                    arg("--asset"),
                    arg("--multiplier", type=int, default=1),
                    arg("--installed-on"),
                ),
            ),
            (
                "list",
                "list meters",
                _meter_list,
                (
                    arg("--site"),
                    arg("--kind", choices=metering.METER_KINDS),
                    arg("--status", choices=metering.METER_STATUSES),
                ),
            ),
            ("show", "show one meter", _meter_show, (arg("code"),)),
            ("retire", "retire a meter", _meter_retire, (arg("code"),)),
        ),
    )
    command_group(
        sub,
        "reading",
        "cumulative meter readings",
        (
            (
                "add",
                "record a reading",
                _reading_add,
                (
                    arg("meter"),
                    arg("--at", required=True),
                    arg("--cumulative-kwh", required=True),
                    arg("--quality", choices=metering.READING_QUALITIES, default="actual"),
                    arg("--reset", action="store_true"),
                    arg("--note"),
                ),
            ),
            (
                "list",
                "list readings with deltas",
                _reading_list,
                (
                    arg("meter"),
                    arg("--since"),
                    arg("--until"),
                ),
            ),
        ),
    )
    single_command(
        sub,
        "energy",
        "energy by meter kind over a window",
        _energy,
        (
            arg("--site", required=True),
            arg("--kind", required=True, choices=metering.METER_KINDS),
            arg("--from", dest="from_at", required=True),
            arg("--to", dest="to_at", required=True),
        ),
    )
