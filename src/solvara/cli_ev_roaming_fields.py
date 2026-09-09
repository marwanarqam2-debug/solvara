"""CLI for EV roaming, drivers and connector reservations.

Split from ``cli_ev_roaming`` at the head seam: field specs and report-line declarations
live here; mutations stay in ``cli_ev_roaming``, which
import surface.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import ev_network_reports, ev_roaming
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.ev_roaming_settlements import (
    SETTLEMENT_STATUSES,
    add_settlement,
    get_settlement,
    list_settlements,
    set_settlement_status,
)

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ, FROM_TO_FIELDS = _cf.REQ, _cf.FROM_TO_FIELDS
energy, money = _cf.energy, _cf.money
percent = _cf.percent
lines_report_command = _cf.lines_report_command
_lifecycle = _cf.status_leaf

_PARTNER: Columns = [
    "code",
    "name",
    "country_code",
    ("commission_percent", "commission %"),
    "starts_on",
    "ends_on",
    "status",
    ("usage_count", "records"),
    ("net_usd", "net USD"),
]
_USAGE: Columns = [
    "code",
    "partner",
    "vehicle",
    "external_ref",
    "starts_at",
    ("energy_kwh", "kWh"),
    ("amount_usd", "USD"),
    "commission_cents",
    "net_cents",
    "status",
]
_SETTLEMENT: Columns = [
    "code",
    "partner",
    "period_start",
    "period_end",
    "usage_count",
    ("energy_kwh", "kWh"),
    ("gross_usd", "gross USD"),
    "commission_cents",
    ("net_usd", "net USD"),
    "status",
]
_DRIVER: Columns = [
    "code",
    "name",
    "fleet_name",
    "licence_expires_on",
    "status",
    ("live_assignments", "assigned"),
    ("active_cards", "cards"),
]
_ASSIGNMENT: Columns = ["code", "driver", "vehicle", "starts_on", "ends_on", "status", "closed_on"]
_CARD: Columns = ["code", "driver", "token_ref", "issued_on", "expires_on", "status"]
_RESERVATION: Columns = [
    "code",
    "connector",
    "charger",
    "hub",
    "vehicle",
    "driver",
    "starts_at",
    "ends_at",
    "status",
]


_CONNECTOR_REQ, _CONNECTOR_FILTER = _cf.ref_fields("connector")
_VEHICLE_REQ, _VEHICLE_FILTER = _cf.ref_fields("vehicle")
_DRIVER_REQ, _DRIVER_FILTER = _cf.ref_fields("driver")
_PARTNER_REQ, _PARTNER_FILTER = _cf.ref_fields("partner")

_roaming_lines = _cf.report_lines(
    "{records} roaming records ({recorded} unverified), {energy_kwh} kWh,"
    " net {net_usd} USD, outstanding {outstanding_cents} cents",
    (
        "partners",
        ["partner", "records", "recorded", "verified", "settled", "energy_wh", "net_cents"],
    ),
)
_driver_lines = _cf.report_lines(
    "{driver_count} drivers as of {as_of}: {expired_count} licences expired,"
    " {expiring_soon_count} expiring within {within_days} days",
    (
        "drivers",
        [
            "driver",
            "fleet",
            "status",
            "licence_expires_on",
            "licence_days_left",
            "live_assignments",
        ],
    ),
)


def _roaming_group(sub: SubParsers) -> None:
    partner = ("roaming_partner", _PARTNER)
    usage = ("roaming_usage", _USAGE)
    settlement = ("roaming_settlement", _SETTLEMENT)
    command_group(
        sub,
        "roaming",
        "roaming partners, usage records and settlements",
        (
            _E(
                "partner-add",
                "register a roaming partner (starts draft)",
                *partner,
                ev_roaming.add_partner,
                (
                    _cf.CODE_FIELD,
                    _F("--name", **REQ),
                    _F("--country", kw="country_code", **REQ),
                    _F(
                        "--commission-percent",
                        kw="commission_bp",
                        conv=percent("commission"),
                        **REQ,
                    ),
                    _F("--starts-on", **REQ),
                    _F("--ends-on"),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "partner-list",
                "list partners with usage and money totals",
                "roaming_partners",
                _PARTNER,
                ev_roaming.list_partners,
                (
                    _F("--status", choices=ev_roaming.PARTNER_STATUSES),
                    _F("--country", kw="country_code"),
                ),
            ),
            _R(
                "partner-show",
                "show one partner",
                *partner,
                ev_roaming.get_partner,
                (_cf.CODE_FIELD,),
            ),
            _lifecycle(
                "partner-status",
                "draft/active/suspended/terminated",
                "roaming_partner",
                ev_roaming.set_partner_status,
                ev_roaming.PARTNER_STATUSES,
            ),
            _E(
                "usage-add",
                "record partner charge detail (starts recorded)",
                *usage,
                ev_roaming.add_usage,
                (
                    _cf.CODE_FIELD,
                    _PARTNER_REQ,
                    _F("--external-ref", **REQ),
                    _F("--starts-at", **REQ),
                    _F("--ends-at", **REQ),
                    _F("--energy-kwh", kw="energy_wh", conv=energy("energy"), **REQ),
                    _F("--amount", kw="amount_cents", conv=money("amount"), **REQ),
                    _VEHICLE_FILTER,
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "usage-list",
                "list roaming usage records",
                "roaming_usage",
                _USAGE,
                ev_roaming.list_usage,
                (
                    _PARTNER_FILTER,
                    _VEHICLE_FILTER,
                    _F("--status", choices=ev_roaming.USAGE_STATUSES),
                ),
            ),
            _R(
                "usage-show",
                "show one usage record",
                *usage,
                ev_roaming.get_usage,
                (_cf.CODE_FIELD,),
            ),
            _E(
                "usage-status",
                "recorded/verified/settled/void (verification second-person)",
                *usage,
                ev_roaming.set_usage_status,
                (
                    _cf.CODE_FIELD,
                    _F("status", choices=ev_roaming.USAGE_STATUSES),
                    _cf.ON_FIELD,
                ),
            ),
            _E(
                "settlement-add",
                "gather verified usage in a period into a draft settlement",
                *settlement,
                add_settlement,
                (
                    _cf.CODE_FIELD,
                    _PARTNER_REQ,
                    _F("--period-start", **REQ),
                    _F("--period-end", **REQ),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "settlement-list",
                "list roaming settlements",
                "roaming_settlements",
                _SETTLEMENT,
                list_settlements,
                (_PARTNER_FILTER, _F("--status", choices=SETTLEMENT_STATUSES)),
            ),
            _R(
                "settlement-show",
                "show one settlement",
                *settlement,
                get_settlement,
                (_cf.CODE_FIELD,),
            ),
            _E(
                "settlement-status",
                "draft/confirmed/paid/void (confirmation second-person)",
                *settlement,
                set_settlement_status,
                (
                    _cf.CODE_FIELD,
                    _F("status", choices=SETTLEMENT_STATUSES),
                    _cf.ON_FIELD,
                ),
            ),
            lines_report_command(
                "report",
                "usage and settlement money per partner; exit 1 on unverified",
                "roaming_report",
                ev_network_reports.roaming_report,
                (_PARTNER_FILTER, *FROM_TO_FIELDS),
                _roaming_lines,
                negative="attention",
            ),
        ),
    )
