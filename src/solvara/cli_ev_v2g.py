"""CLI for vehicle-to-grid dispatch and depot energy.

Split from ``cli_ev`` at the V2G seam: chargers, vehicles and
charging sessions stay there, while the dispatch and depot groups
(their columns, report lines and registration) live here.
``cli_ev.register`` calls :func:`register` so the command surface
is unchanged.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import ev_charging, ev_depot, ev_reports
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.render import Payload, table

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ, FROM_TO_FIELDS = _cf.REQ, _cf.FROM_TO_FIELDS
energy, or_empty, percent, power, price = (
    _cf.energy,
    _cf.or_empty,
    _cf.percent,
    _cf.power,
    _cf.price,
)
lines_report_command = _cf.lines_report_command
_lifecycle = _cf.status_leaf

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
    _v2g_group(sub)
    _depot_group(sub)
