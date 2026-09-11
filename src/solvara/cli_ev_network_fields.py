"""CLI for EV hubs, connectors, tariffs, load caps, roaming, drivers.

Split from ``cli_ev_network`` at the head seam: field specs and report-line declarations
live here; mutations stay in ``cli_ev_network``, which
import surface.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import (
    ev_hubs,
    ev_network_reports,
)
from solvara.cli_common import Columns, SubParsers, command_group

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ, FROM_TO_FIELDS = _cf.REQ, _cf.FROM_TO_FIELDS
energy, money, or_empty = _cf.energy, _cf.money, _cf.or_empty
percent, power, price = _cf.percent, _cf.power, _cf.price
lines_report_command = _cf.lines_report_command
_lifecycle = _cf.status_leaf

_HUB: Columns = [
    "code",
    "site",
    "name",
    ("grid_connection_kw", "connection kW"),
    "status",
    "opened_on",
    ("charger_count", "chargers"),
    ("available_connectors", "connectors"),
    ("live_load_kw", "live kW"),
    ("load_utilisation_bp", "load bp"),
]
_CONNECTOR: Columns = [
    "code",
    "charger",
    "site",
    "hub",
    "connector_type",
    ("max_power_kw", "max kW"),
    "bidirectional",
    "status",
    ("session_count", "sessions"),
    ("energy_delivered_wh", "delivered Wh"),
]
_TARIFF: Columns = [
    "code",
    "site",
    "kind",
    ("price_usd_per_kwh", "price USD/kWh"),
    ("session_fee_usd", "fee USD"),
    "valid_from",
    "valid_to",
    "status",
    ("active_bands", "bands"),
]
_BAND: Columns = [
    "code",
    "tariff",
    "start_time",
    "end_time",
    ("price_usd_per_kwh", "USD/kWh"),
    "status",
]
_LOAD_CAP: Columns = [
    "code",
    "hub",
    "site",
    ("cap_kw", "cap kW"),
    "starts_at",
    "ends_at",
    "status",
    "approved_by",
]
_HUB_REQ, _HUB_FILTER = _cf.ref_fields("hub")
_CHARGER_REQ, _CHARGER_FILTER = _cf.ref_fields("charger")
_CONNECTOR_REQ, _CONNECTOR_FILTER = _cf.ref_fields("connector")
_VEHICLE_REQ, _VEHICLE_FILTER = _cf.ref_fields("vehicle")
_DRIVER_REQ, _DRIVER_FILTER = _cf.ref_fields("driver")
_PARTNER_REQ, _PARTNER_FILTER = _cf.ref_fields("partner")
_TARIFF_REQ, _TARIFF_FILTER = _cf.ref_fields("tariff")

_hub_lines = _cf.report_lines(
    "{hub_count} hubs, {sessions} counted sessions, {energy_delivered_wh} Wh delivered,"
    " {faulted_connectors} faulted connectors",
    (
        "hubs",
        [
            "hub",
            "site",
            "status",
            "chargers",
            "available_connectors",
            "sessions",
            "energy_delivered_wh",
            "live_load_w",
            "load_utilisation_bp",
        ],
    ),
)


def _hub_group(sub: SubParsers) -> None:
    hub = ("ev_hub", _HUB)
    command_group(
        sub,
        "evhub",
        "charging hubs behind one grid connection",
        (
            _E(
                "add",
                "register a hub at a site (starts planned)",
                *hub,
                ev_hubs.add_hub,
                (
                    _cf.CODE_FIELD,
                    _cf.SITE_FIELD,
                    _F("--name", **REQ),
                    _F(
                        "--grid-connection-kw",
                        kw="grid_connection_w",
                        conv=power("grid_connection"),
                        **REQ,
                    ),
                    _F("--opened-on"),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list hubs with charger, connector and load totals",
                "ev_hubs",
                _HUB,
                ev_hubs.list_hubs,
                (_cf.SITE_FILTER_FIELD, _F("--status", choices=ev_hubs.HUB_STATUSES)),
            ),
            _R("show", "show one hub", *hub, ev_hubs.get_hub, (_cf.CODE_FIELD,)),
            _lifecycle(
                "status",
                "planned/active/suspended/closed",
                "ev_hub",
                ev_hubs.set_hub_status,
                ev_hubs.HUB_STATUSES,
            ),
            lines_report_command(
                "report",
                "per-hub energy, cost and live load; exit 1 on faulted connectors",
                "hub_report",
                ev_network_reports.hub_report,
                (_cf.SITE_FILTER_FIELD, _HUB_FILTER, *FROM_TO_FIELDS),
                _hub_lines,
                negative="attention",
            ),
        ),
    )
