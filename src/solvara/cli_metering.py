"""Meter and reading commands."""

from __future__ import annotations

from typing import Any

from solvara import metering
from solvara.cli_common import (
    CODE_ARG,
    FROM_ARG,
    NOTE_ARG,
    SITE_ARG,
    TO_ARG,
    Columns,
    arg,
    command_group,
    entity_handler,
    list_handler,
    message_handler,
    show_handler,
    single_command,
    window_lines_handler,
)
from solvara.render import Payload, table
from solvara.units import parse_energy_wh

_METER_KEYS: Columns = [
    "code",
    "site",
    "asset",
    "kind",
    "status",
    "multiplier",
    ("installed_on", "installed"),
]


_meter_add = entity_handler(
    "meter",
    _METER_KEYS,
    lambda a, s, actor: metering.add_meter(
        s,
        actor,
        code=a.code,
        site_code=a.site,
        kind=a.kind,
        asset_code=a.asset,
        multiplier=a.multiplier,
        installed_on=a.installed_on,
    ),
)
_meter_list = list_handler(
    "meters",
    ["code", "site", "asset", "kind", "status", ("multiplier", "x")],
    lambda a, s: metering.list_meters(s, site_code=a.site, kind=a.kind, status=a.status),
)
_meter_show = show_handler("meter", _METER_KEYS, metering.get_meter)
_meter_retire = message_handler(
    "meter",
    lambda a, s, actor: metering.retire_meter(s, actor, a.code),
    lambda meter: f"{meter['code']} is now retired",
)
_reading_add = message_handler(
    "reading",
    lambda a, s, actor: metering.add_reading(
        s,
        actor,
        meter_code=a.meter,
        at=a.at,
        cumulative_wh=parse_energy_wh(a.cumulative_kwh, "cumulative_kwh"),
        quality=a.quality,
        is_reset=a.reset,
        note=a.note or "",
    ),
    lambda r: f"{r['meter']} at {r['at']}: {r['cumulative_kwh']} kWh delta {r['delta_kwh']} kWh",
)
_reading_list = list_handler(
    "readings",
    ["at", ("cumulative_kwh", "cumulative kWh"), ("delta_kwh", "delta kWh"), "quality", "partial"],
    lambda a, s: metering.list_readings(s, a.meter, since=a.since, until=a.until),
)


def _energy_lines(report: Payload) -> list[str]:
    lines = [
        f"{report['site']} {report['kind']} {report['from']}..{report['to']}:"
        f" {report['energy_kwh']} kWh over {report['intervals']} intervals"
        + (" (partial)" if report["partial"] else "")
    ]
    lines += table(list(report["meters"]), ["meter", ("energy_wh", "Wh"), ("partial", "partial")])
    return lines


_energy = window_lines_handler(
    "energy",
    lambda a, s, start, end: metering.energy_between(
        s, site_code=a.site, kind=a.kind, start=start, end=end
    ),
    _energy_lines,
    "partial",
)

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
                    CODE_ARG,
                    SITE_ARG,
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
            ("show", "show one meter", _meter_show, (CODE_ARG,)),
            ("retire", "retire a meter", _meter_retire, (CODE_ARG,)),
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
                    NOTE_ARG,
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
            SITE_ARG,
            arg("--kind", required=True, choices=metering.METER_KINDS),
            FROM_ARG,
            TO_ARG,
        ),
    )
