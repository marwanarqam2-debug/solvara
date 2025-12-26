"""CLI for EV hubs, connectors, tariffs, load caps, roaming, drivers.

The network layer over the charger/vehicle registers in ``cli_ev``:
hubs group chargers behind one grid connection, connectors are the
charge points on a charger, EV tariffs price sessions with
time-of-use bands, load caps bound hub load, roaming partners settle
third-party charging, and drivers hold vehicle assignments, charge
cards and connector reservations.
"""

from __future__ import annotations

from solvara import (
    cli_ev_roaming,
    ev_connectors,
    ev_hubs,
    ev_load_caps,
    ev_network_reports,
    ev_tariffs,
)
from solvara import cli_fields as _cf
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


def _connector_group(sub: SubParsers) -> None:
    connector = ("ev_connector", _CONNECTOR)
    command_group(
        sub,
        "evconnector",
        "charge-point connectors on chargers",
        (
            _E(
                "add",
                "register a connector on a charger (starts planned)",
                *connector,
                ev_connectors.add_connector,
                (
                    _cf.CODE_FIELD,
                    _CHARGER_REQ,
                    _F("--type", kw="connector_type", choices=ev_hubs.CONNECTOR_TYPES, **REQ),
                    _F("--max-power-kw", kw="max_power_w", conv=power("max_power"), **REQ),
                    _F("--bidirectional", action="store_true"),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list connectors with session totals",
                "ev_connectors",
                _CONNECTOR,
                ev_connectors.list_connectors,
                (
                    _CHARGER_FILTER,
                    _cf.SITE_FILTER_FIELD,
                    _HUB_FILTER,
                    _F("--status", choices=ev_hubs.CONNECTOR_STATUSES),
                    _F("--type", kw="connector_type", choices=ev_hubs.CONNECTOR_TYPES),
                ),
            ),
            _R(
                "show",
                "show one connector",
                *connector,
                ev_connectors.get_connector,
                (_cf.CODE_FIELD,),
            ),
            _lifecycle(
                "status",
                "planned/available/faulted/maintenance/retired",
                "ev_connector",
                ev_connectors.set_connector_status,
                ev_hubs.CONNECTOR_STATUSES,
            ),
        ),
    )


def _tariff_group(sub: SubParsers) -> None:
    tariff = ("ev_tariff", _TARIFF)
    band = ("ev_tariff_band", _BAND)
    command_group(
        sub,
        "evtariff",
        "EV charging tariffs and time-of-use bands",
        (
            _E(
                "add",
                "register a tariff at a site (starts draft)",
                *tariff,
                ev_tariffs.add_tariff,
                (
                    _cf.CODE_FIELD,
                    _cf.SITE_FIELD,
                    _F("--kind", choices=ev_tariffs.TARIFF_KINDS, **REQ),
                    _F(
                        "--price-usd-per-kwh",
                        kw="price_micro_cents_per_kwh",
                        conv=price("price"),
                        **REQ,
                    ),
                    _F(
                        "--export-price-usd-per-kwh",
                        kw="export_price_micro_cents_per_kwh",
                        conv=_cf.opt(price("export_price"), None),
                    ),
                    _F(
                        "--session-fee",
                        kw="session_fee_cents",
                        conv=_cf.opt(money("session_fee"), 0),
                    ),
                    _F("--valid-from", **REQ),
                    _F("--valid-to"),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list tariffs with band and session totals",
                "ev_tariffs",
                _TARIFF,
                ev_tariffs.list_tariffs,
                (
                    _cf.SITE_FILTER_FIELD,
                    _F("--kind", choices=ev_tariffs.TARIFF_KINDS),
                    _F("--status", choices=ev_tariffs.TARIFF_STATUSES),
                ),
            ),
            _R("show", "show one tariff", *tariff, ev_tariffs.get_tariff, (_cf.CODE_FIELD,)),
            _lifecycle(
                "status",
                "draft/active/suspended/retired (active kinds never overlap)",
                "ev_tariff",
                ev_tariffs.set_tariff_status,
                ev_tariffs.TARIFF_STATUSES,
            ),
            _E(
                "band-add",
                "add a time-of-use price band (HH:MM, UTC)",
                *band,
                ev_tariffs.add_band,
                (
                    _cf.CODE_FIELD,
                    _TARIFF_REQ,
                    _F(
                        "--from-time",
                        kw="start_minute",
                        conv=lambda v: ev_tariffs.parse_minute(str(v), "from_time"),
                        **REQ,
                    ),
                    _F(
                        "--to-time",
                        kw="end_minute",
                        conv=lambda v: ev_tariffs.parse_minute(str(v), "to_time"),
                        **REQ,
                    ),
                    _F(
                        "--price-usd-per-kwh",
                        kw="price_micro_cents_per_kwh",
                        conv=price("price"),
                        **REQ,
                    ),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "band-list",
                "list time-of-use bands",
                "ev_tariff_bands",
                _BAND,
                ev_tariffs.list_bands,
                (
                    _TARIFF_FILTER,
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=ev_tariffs.BAND_STATUSES),
                ),
            ),
            _R("band-show", "show one band", *band, ev_tariffs.get_band, (_cf.CODE_FIELD,)),
            _lifecycle(
                "band-status",
                "active/retired",
                "ev_tariff_band",
                ev_tariffs.set_band_status,
                ev_tariffs.BAND_STATUSES,
            ),
        ),
    )


def _load_cap_group(sub: SubParsers) -> None:
    cap = ("ev_load_cap", _LOAD_CAP)
    command_group(
        sub,
        "evloadcap",
        "hub load-management caps",
        (
            _E(
                "add",
                "draft a load cap for a hub window",
                *cap,
                ev_load_caps.add_load_cap,
                (
                    _cf.CODE_FIELD,
                    _HUB_REQ,
                    _F("--cap-kw", kw="cap_w", conv=power("cap"), **REQ),
                    _F("--starts-at", **REQ),
                    _F("--ends-at", **REQ),
                    _F("--reason", **REQ),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list load caps",
                "ev_load_caps",
                _LOAD_CAP,
                ev_load_caps.list_load_caps,
                (
                    _HUB_FILTER,
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=ev_hubs.LOAD_CAP_STATUSES),
                ),
            ),
            _R("show", "show one load cap", *cap, ev_load_caps.get_load_cap, (_cf.CODE_FIELD,)),
            _E(
                "status",
                "draft/active/cancelled (activation is second-person)",
                *cap,
                ev_load_caps.set_load_cap_status,
                (
                    _cf.CODE_FIELD,
                    _F("status", choices=ev_hubs.LOAD_CAP_STATUSES),
                    _F("--at"),
                ),
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    _hub_group(sub)
    _connector_group(sub)
    _tariff_group(sub)
    _load_cap_group(sub)
    cli_ev_roaming.register_roaming(sub)
