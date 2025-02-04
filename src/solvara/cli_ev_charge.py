"""CLI for EV charging sessions.

Split from ``cli_ev`` at the session seam, mirroring the domain
split of ``ev_charging`` out of ``ev_fleet``: chargers and vehicles
stay in ``cli_ev``, v2g and depot energy in ``cli_ev_v2g``.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import ev_charging, ev_reports, ev_session_quality
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.cli_fields import FieldSpec

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ, FROM_TO_FIELDS = _cf.REQ, _cf.FROM_TO_FIELDS
energy, or_empty, percent, price = _cf.energy, _cf.or_empty, _cf.percent, _cf.price
lines_report_command = _cf.lines_report_command

_SESSION: Columns = [
    "code",
    "charger",
    "connector",
    "hub",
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


_CHARGER_REQ, _CHARGER_FILTER = _cf.ref_fields("charger")
_VEHICLE_REQ, _VEHICLE_FILTER = _cf.ref_fields("vehicle")


_summary_lines = _cf.report_lines(
    "{sessions} counted sessions delivered {energy_delivered_kwh} kWh, exported"
    " {energy_exported_wh} Wh, cost {cost_usd} USD",
    (
        "vehicles",
        ["vehicle", "sessions", "energy_delivered_wh", "energy_exported_wh", "cost_cents"],
    ),
    (
        "chargers",
        ["charger", "sessions", "energy_delivered_wh", "energy_exported_wh", "cost_cents"],
    ),
    ("periods", ["period", "sessions", "energy_delivered_wh", "cost_milli_cents"]),
)


_quality_lines = _cf.report_lines(
    "{attempts} attempts {from}..{to}: {completed_sessions} completed, "
    "{interrupted_sessions} interrupted, {cancelled_sessions} cancelled; "
    "failure {failure_rate_bp} bp, mean delivered {mean_delivered_wh} Wh, "
    "idle-after-charge {idle_after_charge_seconds} s",
    (
        "chargers",
        [
            "charger",
            "site",
            "attempts",
            "success_rate_bp",
            "interruption_rate_bp",
            "failure_rate_bp",
            "mean_delivered_wh",
            "median_delivered_wh",
            "idle_after_charge_seconds",
            "idle_sessions",
        ],
    ),
    (
        "sites",
        [
            "site",
            "charger_count",
            "attempts",
            "success_rate_bp",
            "failure_rate_bp",
            "mean_delivered_wh",
            "idle_after_charge_seconds",
            "idle_share_bp",
        ],
    ),
)


_ledger_lines = _cf.report_lines(
    "{count} sessions; delivered {energy_delivered_wh} Wh, cost {cost_milli_cents} " "milli-cents",
    (
        "entries",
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
    ),
)


def _close_fields() -> tuple[FieldSpec, ...]:
    return (
        _cf.CODE_FIELD,
        _F("--ends-at", **REQ),
        _F("--delivered-kwh", kw="delivered_wh", conv=energy("energy_delivered"), **REQ),
        _F(
            "--exported-kwh",
            kw="exported_wh",
            conv=_cf.opt(energy("energy_exported"), 0),
        ),
        _F("--soc-end-percent", kw="soc_end_bp", conv=percent("soc_end"), **REQ),
    )


def register_charge(sub: SubParsers) -> None:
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
                    _cf.CODE_FIELD,
                    _CHARGER_REQ,
                    _VEHICLE_REQ,
                    _F("--starts-at", **REQ),
                    _F("--soc-start-percent", kw="soc_start_bp", conv=percent("soc_start"), **REQ),
                    _F("--tariff", kw="tariff_code"),
                    _F("--ev-tariff", kw="ev_tariff_code"),
                    _F("--connector", kw="connector_code"),
                    _F("--reservation", kw="reservation_code"),
                    _F(
                        "--price-usd-per-kwh",
                        kw="price_micro_cents_per_kwh",
                        conv=_cf.opt(price("price"), None),
                    ),
                    _cf.NOTE_FIELD,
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
                    _F("--connector", kw="connector_code"),
                    _F("--hub", kw="hub_code"),
                    _VEHICLE_FILTER,
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=ev_charging.SESSION_STATUSES),
                ),
            ),
            _R(
                "show",
                "show one charging session",
                *session,
                ev_charging.get_session,
                (_cf.CODE_FIELD,),
            ),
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
                (_cf.CODE_FIELD, _F("--at")),
            ),
            lines_report_command(
                "summary",
                "sessions, energy and cost per vehicle/charger/period",
                "charging_summary",
                ev_reports.charging_summary,
                (_cf.SITE_FILTER_FIELD, _CHARGER_FILTER, _VEHICLE_FILTER, *FROM_TO_FIELDS),
                _summary_lines,
            ),
            lines_report_command(
                "session-quality",
                "session success/interruption, energy per session and "
                "idle-after-charge per charger/site; exit 1 above the "
                "failure-rate threshold",
                "session_quality",
                ev_session_quality.session_quality,
                (
                    _F("--from", dest="from_on", kw="from_on", **REQ),
                    _F("--to", dest="to_on", kw="to_on", **REQ),
                    _cf.SITE_FILTER_FIELD,
                    _F(
                        "--max-failure-percent",
                        kw="max_failure_bp",
                        conv=_cf.opt(percent("max_failure"), 1_000),
                    ),
                    _F("--idle-allowance-minutes", type=int, default=15),
                ),
                _quality_lines,
                negative="attention",
            ),
            lines_report_command(
                "ledger",
                "chronological session ledger export with totals",
                "session_ledger",
                ev_reports.session_ledger,
                (_cf.SITE_FILTER_FIELD, _CHARGER_FILTER, _VEHICLE_FILTER, *FROM_TO_FIELDS),
                _ledger_lines,
            ),
        ),
    )
