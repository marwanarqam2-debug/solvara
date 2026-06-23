"""CLI for maritime green-corridor bunkering operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import gcb_calls, gcb_parcels, gcb_reports, gcb_safety, gcb_terminals
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_TERMINAL_REQ, _TERMINAL_FILTER = _cf.ref_fields("terminal")
_PARCEL_REQ, _PARCEL_FILTER = _cf.ref_fields("parcel")

_report_lines = _cf.report_lines(
    "{terminal_count} bunkering terminals ({active_count} active) "
    "as of {as_of}: {concern_count} with concerns, "
    "{call_count} vessel calls, "
    "{verified_energy_mj_milli} verified milli-MJ delivered, "
    "{failed_call_count} failed calls, "
    "{failed_check_count} failed safety checks, "
    "{unverified_count} unverified records",
    (
        "terminals",
        [
            "terminal",
            "site",
            "fuel_kind",
            "delivery_mode",
            "status",
            "calls",
            "latest_carbon_grade",
            "latest_health",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "gcbterminal",
        "bunkering terminal",
        "gcb_terminal",
        ["code", "site", "fuel_kind", "delivery_mode", "status", "calls"],
        add=(
            gcb_terminals.add_terminal,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--port-ref", **REQ),
                _F("--terminal-ref", **REQ),
                _F("--fuel-kind", choices=gcb_terminals.FUEL_KINDS, **REQ),
                _F("--delivery-mode", choices=gcb_terminals.DELIVERY_MODES, **REQ),
                _F("--commissioned-on", **REQ),
                _F("--storage-capacity-kg-milli", conv=int, **REQ),
                _F("--max-rate-kg-min-milli", conv=int, **REQ),
                _F("--max-carbon-milli-g-mj", conv=int, **REQ),
                _F("--min-purity-bp", conv=int, **REQ),
                _F("--max-draft-milli-m", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--fuel-kind", choices=gcb_terminals.FUEL_KINDS),
            _F("--delivery-mode", choices=gcb_terminals.DELIVERY_MODES),
            _F("--status", choices=gcb_terminals.TERMINAL_STATUSES),
            _F("--port-ref"),
        ),
        get_one=gcb_terminals.get_terminal,
        list_fn=gcb_terminals.list_terminals,
        status=(
            gcb_terminals.set_terminal_status,
            gcb_terminals.TERMINAL_STATUSES,
            (_ON,),
        ),
        extra=(
            _cf.lines_report_command(
                "report",
                "parcel call carbon-grade and safety concerns",
                "gcb_terminal_report",
                gcb_reports.terminal_report,
                (
                    _F("--fuel-kind", choices=gcb_terminals.FUEL_KINDS),
                    _F("--as-of"),
                ),
                _report_lines,
                negative="has_gcb_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "gcbparcel",
        "fuel parcel",
        "gcb_parcel",
        ["code", "terminal", "fuel_kind", "grade", "result", "status"],
        add=(
            gcb_parcels.add_parcel,
            (
                _F("code"),
                _TERMINAL_REQ,
                _F("--parcel-ref", **REQ),
                _F("--fuel-kind", choices=gcb_terminals.FUEL_KINDS, **REQ),
                _F("--received-on", **REQ),
                _F("--quantity-kg-milli", conv=int, **REQ),
                _F("--purity-bp", conv=int, **REQ),
                _F("--water-bp", conv=int, **REQ),
                _F("--carbon-milli-g-mj", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _TERMINAL_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--fuel-kind", choices=gcb_terminals.FUEL_KINDS),
            _F("--grade", choices=gcb_parcels.GRADES),
            _F("--result", choices=gcb_parcels.RESULTS),
            _F("--status", choices=gcb_parcels.PARCEL_STATUSES),
        ),
        get_one=gcb_parcels.get_parcel,
        list_fn=gcb_parcels.list_parcels,
        status=(
            gcb_parcels.set_parcel_status,
            gcb_parcels.PARCEL_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "gcbcall",
        "vessel call",
        "gcb_call",
        ["code", "terminal", "vessel_ref", "carbon_grade", "result", "status"],
        add=(
            gcb_calls.add_call,
            (
                _F("code"),
                _TERMINAL_REQ,
                _PARCEL_REQ,
                _F("--vessel-ref", **REQ),
                _F("--call-ref", **REQ),
                _F("--called-on", **REQ),
                _F("--delivered-kg-milli", conv=int, **REQ),
                _F("--vessel-capacity-kg-milli", conv=int, **REQ),
                _F("--duration-minutes", conv=int, **REQ),
                _F("--draft-milli-m", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _TERMINAL_FILTER,
            _PARCEL_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--carbon-grade", choices=gcb_calls.CARBON_GRADES),
            _F("--result", choices=gcb_calls.RESULTS),
            _F("--status", choices=gcb_calls.CALL_STATUSES),
        ),
        get_one=gcb_calls.get_call,
        list_fn=gcb_calls.list_calls,
        status=(
            gcb_calls.set_call_status,
            gcb_calls.CALL_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "gcbsafety",
        "safety check",
        "gcb_safety_check",
        ["code", "terminal", "health", "result", "status"],
        add=(
            gcb_safety.add_check,
            (
                _F("code"),
                _TERMINAL_REQ,
                _F("--checked-on", **REQ),
                _F("--leak-ppm", conv=int, **REQ),
                _F("--detector-coverage-bp", conv=int, **REQ),
                _F("--esd-response-seconds", conv=int, **REQ),
                _F("--hose-pressure-milli-bar", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _TERMINAL_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--health", choices=gcb_safety.HEALTHS),
            _F("--result", choices=gcb_safety.RESULTS),
            _F("--status", choices=gcb_safety.CHECK_STATUSES),
        ),
        get_one=gcb_safety.get_check,
        list_fn=gcb_safety.list_checks,
        status=(
            gcb_safety.set_check_status,
            gcb_safety.CHECK_STATUSES,
            (_ON,),
        ),
    )
