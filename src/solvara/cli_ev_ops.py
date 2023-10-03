"""CLI for EV charging sessions, V2G dispatches and depot energy.

Split from ``cli_ev`` (chargers and vehicles) at the operations seam:
sessions, dispatches and depot days are the daily operations surface,
while the charger/vehicle registers are the fleet inventory.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import ev_charging, ev_depot, ev_reports
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.cli_fields import FieldSpec
from solvara.render import Payload, table

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ, FROM_TO_FIELDS = _cf.REQ, _cf.FROM_TO_FIELDS
energy, or_empty = _cf.energy, _cf.or_empty
percent, power, price = _cf.percent, _cf.power, _cf.price
lines_report_command = _cf.lines_report_command

_SESSION: Columns = [
    "code",
    "charger",
    "vehicle",
    "site",
    "starts_at",
    "ends_at",
    ("energy_delivered_kwh", "delivered kWh"),
    ("energy_exported_kwh", "exported kWh"),
    ("cost_usd", "cost USD"),
    ("soc_start_percent", "soc start"),
    ("soc_end_percent", "soc end"),
    "status",
]
_DISPATCH: Columns = [
    "code",
    "vehicle",
    "charger",
    "starts_at",
    "ends_at",
    ("committed_kw", "committed kW"),
    "committed_wh",
    "delivered_wh",
    "fulfilment_bp",
    ("revenue_usd", "revenue USD"),
    "status",
    "approved_by",
]
_DEPOT: Columns = [
    "code",
    "site",
    "period_on",
    ("solar_self_consumed_kwh", "solar kWh"),
    ("grid_import_kwh", "import kWh"),
    ("grid_export_kwh", "export kWh"),
    ("fleet_consumption_kwh", "fleet kWh"),
    "self_sufficiency_bp",
    "status",
    "confirmed_by",
]


_CODE = _F("code")
_NOTE = _F("--note", conv=or_empty)
_ON = _F("--on")
_SITE_REQ = _F("--site", kw="site_code", **REQ)
_SITE_FILTER = _F("--site", kw="site_code")
_CHARGER_REQ = _F("--charger", kw="charger_code", **REQ)
_CHARGER_FILTER = _F("--charger", kw="charger_code")
_VEHICLE_REQ = _F("--vehicle", kw="vehicle_code", **REQ)
_VEHICLE_FILTER = _F("--vehicle", kw="vehicle_code")
_lifecycle = _cf.status_leaf


def _summary_lines(report: Payload) -> list[str]:
    head = (
        f"{report['sessions']} counted sessions delivered"
        f" {report['energy_delivered_kwh']} kWh, exported"
        f" {report['energy_exported_wh']} Wh, cost {report['cost_usd']} USD"
    )
    vehicles = table(
        list(report["vehicles"]),
        ["vehicle", "sessions", "energy_delivered_wh", "energy_exported_wh", "cost_cents"],
    )
    chargers = table(
        list(report["chargers"]),
        ["charger", "sessions", "energy_delivered_wh", "energy_exported_wh", "cost_cents"],
    )
    periods = table(
        list(report["periods"]),
        ["period", "sessions", "energy_delivered_wh", "cost_milli_cents"],
    )
    return [head, *vehicles, *chargers, *periods]


def _ledger_lines(report: Payload) -> list[str]:
    head = (
        f"{report['count']} sessions; delivered"
        f" {report['energy_delivered_wh']} Wh, cost"
        f" {report['cost_milli_cents']} milli-cents"
    )
    body = table(
        list(report["entries"]),
        [
            "date",
            "code",
            "charger",
            "vehicle",
            "energy_delivered_wh",
            "energy_exported_wh",
            "cost_cents",
            "status",
        ],
    )
    return [head, *body]


def _v2g_lines(report: Payload) -> list[str]:
    head = (
        f"delivered {report['delivered_kwh']} kWh of"
        f" {report['committed_wh']} Wh committed"
        f" ({report['fulfilment_bp']} bp), revenue {report['revenue_usd']} USD;"
        f" {report['failed_dispatches']} failed"
    )
    body = table(
        list(report["vehicles"]),
        ["vehicle", "dispatches", "committed_wh", "delivered_wh", "fulfilment_bp", "revenue_cents"],
    )
    return [head, *body]


def _depot_lines(report: Payload) -> list[str]:
    head = (
        f"{report['days']} confirmed days, fleet"
        f" {report['fleet_consumption_kwh']} kWh, self-sufficiency"
        f" {report['self_sufficiency_bp']} bp, {report['draft_days']} draft"
    )
    sites = table(
        list(report["sites"]),
        ["site", "days", "solar_self_consumed_wh", "grid_import_wh", "self_sufficiency_bp"],
    )
    periods = table(
        list(report["periods"]),
        ["period", "days", "fleet_consumption_wh", "self_sufficiency_bp"],
    )
    return [head, *sites, *periods]


def _close_fields() -> tuple[FieldSpec, ...]:
    return (
        _CODE,
        _F("--ends-at", **REQ),
        _F("--delivered-kwh", kw="delivered_wh", conv=energy("energy_delivered"), **REQ),
        _F(
            "--exported-kwh",
            kw="exported_wh",
            conv=_cf.opt(energy("energy_exported"), 0),
        ),
        _F("--soc-end-percent", kw="soc_end_bp", conv=percent("soc_end"), **REQ),
    )


def _charge_group(sub: SubParsers) -> None:
    session = ("charging_session", _SESSION)
    command_group(
        sub,
        "charge",
        "charging sessions, summary and ledger",
        (
            _E(
                "start",
                "start a session on an available charger",
                *session,
                ev_charging.start_session,
                (
                    _CODE,
                    _CHARGER_REQ,
                    _VEHICLE_REQ,
                    _F("--starts-at", **REQ),
                    _F("--soc-start-percent", kw="soc_start_bp", conv=percent("soc_start"), **REQ),
                    _F("--tariff", kw="tariff_code"),
                    _F(
                        "--price-usd-per-kwh",
                        kw="price_micro_cents_per_kwh",
                        conv=_cf.opt(price("price"), None),
                    ),
                    _NOTE,
                    _F(
                        "--export-price-usd-per-kwh",
                        kw="export_price_micro_cents_per_kwh",
                        conv=_cf.opt(price("export_price"), None),
                    ),
                ),
            ),
            _L(
                "list",
                "list charging sessions with energy and cost",
                "charging_sessions",
                _SESSION,
                ev_charging.list_sessions,
                (
                    _CHARGER_FILTER,
                    _VEHICLE_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=ev_charging.SESSION_STATUSES),
                ),
            ),
            _R("show", "show one charging session", *session, ev_charging.get_session, (_CODE,)),
            _E(
                "complete",
                "complete a session with delivered/exported energy and end SoC",
                *session,
                ev_charging.complete_session,
                _close_fields(),
            ),
            _E(
                "interrupt",
                "interrupt a session, recording partial energy and end SoC",
                *session,
                ev_charging.interrupt_session,
                _close_fields(),
            ),
            _E(
                "cancel",
                "cancel an active session with no recorded energy",
                *session,
                ev_charging.cancel_session,
                (_CODE, _F("--at")),
            ),
            lines_report_command(
                "summary",
                "sessions, energy and cost per vehicle/charger/period",
                "charging_summary",
                ev_reports.charging_summary,
                (_SITE_FILTER, _CHARGER_FILTER, _VEHICLE_FILTER, *FROM_TO_FIELDS),
                _summary_lines,
            ),
            lines_report_command(
                "ledger",
                "chronological session ledger export with totals",
                "session_ledger",
                ev_reports.session_ledger,
                (_SITE_FILTER, _CHARGER_FILTER, _VEHICLE_FILTER, *FROM_TO_FIELDS),
                _ledger_lines,
            ),
        ),
    )


def _v2g_group(sub: SubParsers) -> None:
    dispatch = ("v2g_dispatch", _DISPATCH)
    command_group(
        sub,
        "v2g",
        "vehicle-to-grid dispatches and fulfilment",
        (
            _E(
                "add",
                "schedule a v2g dispatch commitment",
                *dispatch,
                ev_charging.add_dispatch,
                (
                    _CODE,
                    _VEHICLE_REQ,
                    _CHARGER_REQ,
                    _F("--starts-at", **REQ),
                    _F("--ends-at", **REQ),
                    _F("--committed-kw", kw="committed_w", conv=power("committed"), **REQ),
                    _NOTE,
                    _F(
                        "--price-usd-per-kwh",
                        kw="price_micro_cents_per_kwh",
                        conv=price("price"),
                        **REQ,
                    ),
                ),
            ),
            _L(
                "list",
                "list v2g dispatches with fulfilment and revenue",
                "v2g_dispatches",
                _DISPATCH,
                ev_charging.list_dispatches,
                (
                    _VEHICLE_FILTER,
                    _CHARGER_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=ev_charging.DISPATCH_STATUSES),
                ),
            ),
            _R("show", "show one v2g dispatch", *dispatch, ev_charging.get_dispatch, (_CODE,)),
            _E(
                "dispatch",
                "approve and dispatch (second person)",
                *dispatch,
                ev_charging.dispatch_dispatch,
                (_CODE, _F("--at")),
            ),
            _E(
                "complete",
                "complete a dispatch with delivered energy",
                *dispatch,
                ev_charging.complete_dispatch,
                (
                    _CODE,
                    _F("--delivered-kwh", kw="delivered_wh", conv=energy("delivered"), **REQ),
                ),
            ),
            _E(
                "fail",
                "mark a dispatched commitment failed",
                *dispatch,
                ev_charging.fail_dispatch,
                (_CODE,),
            ),
            _E(
                "cancel",
                "cancel a scheduled or dispatched commitment",
                *dispatch,
                ev_charging.cancel_dispatch,
                (_CODE,),
            ),
            lines_report_command(
                "report",
                "committed vs delivered and revenue; exit 1 on failures",
                "v2g_report",
                ev_reports.v2g_report,
                (_SITE_FILTER, _CHARGER_FILTER, _VEHICLE_FILTER, *FROM_TO_FIELDS),
                _v2g_lines,
                negative="attention",
            ),
        ),
    )


def _depot_group(sub: SubParsers) -> None:
    depot = ("depot_energy", _DEPOT)
    command_group(
        sub,
        "depot",
        "depot daily energy balance and self-sufficiency",
        (
            _E(
                "add",
                "record one depot day (starts draft)",
                *depot,
                ev_depot.add_depot_energy,
                (
                    _CODE,
                    _SITE_REQ,
                    _F(
                        "--solar-kwh",
                        kw="solar_self_consumed_wh",
                        conv=energy("solar_self_consumed"),
                        **REQ,
                    ),
                    _F(
                        "--grid-import-kwh",
                        kw="grid_import_wh",
                        conv=energy("grid_import"),
                        **REQ,
                    ),
                    _F(
                        "--grid-export-kwh",
                        kw="grid_export_wh",
                        conv=energy("grid_export"),
                        **REQ,
                    ),
                    _F("--note", conv=or_empty),
                    _F(
                        "--fleet-kwh",
                        kw="fleet_consumption_wh",
                        conv=energy("fleet_consumption"),
                        **REQ,
                    ),
                    _F("--period-on", **REQ),
                ),
            ),
            _L(
                "list",
                "list depot days with self-sufficiency",
                "depot_energy",
                _DEPOT,
                ev_depot.list_depot_energy,
                (_SITE_FILTER, _F("--status", choices=ev_depot.DEPOT_STATUSES)),
            ),
            _R("show", "show one depot day", *depot, ev_depot.get_depot_energy, (_CODE,)),
            _lifecycle(
                "status",
                "draft -> confirmed (second person) -> locked",
                "depot_energy",
                ev_depot.set_depot_status,
                ev_depot.DEPOT_STATUSES,
                (_ON,),
            ),
            lines_report_command(
                "report",
                "self-sufficiency over confirmed depot days",
                "depot_report",
                ev_reports.depot_report,
                (_SITE_FILTER, *FROM_TO_FIELDS),
                _depot_lines,
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    _charge_group(sub)
    _v2g_group(sub)
    _depot_group(sub)
