"""CLI for green ammonia shipping corridor terminal ops."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import nh3_calls, nh3_checks, nh3_reports, nh3_spheres, nh3_terminals
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_TERMINAL_REQ, _TERMINAL_FILTER = _cf.ref_fields("terminal")
_SPHERE_REQ, _SPHERE_FILTER = _cf.ref_fields("sphere")

_report_lines = _cf.report_lines(
    "{terminal_count} ammonia terminals ({active_count} active) "
    "as of {as_of}: {concern_count} with concerns, "
    "{call_count} loading calls, "
    "{verified_loaded_tonnes} verified tonnes loaded, "
    "{failed_call_count} failed calls, "
    "{failed_check_count} failed safety checks, "
    "{unverified_count} unverified records",
    (
        "terminals",
        [
            "terminal",
            "site",
            "role",
            "transfer_mode",
            "status",
            "calls",
            "latest_loading_grade",
            "latest_health",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "nh3terminal",
        "ammonia terminal",
        "nh3_terminal",
        ["code", "site", "role", "transfer_mode", "status", "calls"],
        add=(
            nh3_terminals.add_terminal,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--corridor-ref", **REQ),
                _F("--terminal-ref", **REQ),
                _F("--role", choices=nh3_terminals.ROLES, **REQ),
                _F("--transfer-mode", choices=nh3_terminals.TRANSFER_MODES, **REQ),
                _F("--commissioned-on", **REQ),
                _F("--berth-count", conv=int, **REQ),
                _F("--storage-capacity-tonnes", conv=int, **REQ),
                _F("--max-loading-rate-tph", conv=int, **REQ),
                _F("--max-turnaround-hours", conv=int, **REQ),
                _F("--min-purity-bp", conv=int, **REQ),
                _F("--max-water-ppm", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--role", choices=nh3_terminals.ROLES),
            _F("--transfer-mode", choices=nh3_terminals.TRANSFER_MODES),
            _F("--status", choices=nh3_terminals.TERMINAL_STATUSES),
            _F("--corridor-ref"),
        ),
        get_one=nh3_terminals.get_terminal,
        list_fn=nh3_terminals.list_terminals,
        status=(
            nh3_terminals.set_terminal_status,
            nh3_terminals.TERMINAL_STATUSES,
            (_ON,),
        ),
        extra=(
            _cf.lines_report_command(
                "report",
                "sphere call loading and safety concerns",
                "nh3_terminal_report",
                nh3_reports.terminal_report,
                (
                    _F("--role", choices=nh3_terminals.ROLES),
                    _F("--as-of"),
                ),
                _report_lines,
                negative="has_nh3_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "nh3sphere",
        "storage sphere",
        "nh3_sphere",
        ["code", "terminal", "grade", "result", "status"],
        add=(
            nh3_spheres.add_sphere,
            (
                _F("code"),
                _TERMINAL_REQ,
                _F("--sphere-ref", **REQ),
                _F("--filled-on", **REQ),
                _F("--capacity-tonnes", conv=int, **REQ),
                _F("--inventory-tonnes", conv=int, **REQ),
                _F("--purity-bp", conv=int, **REQ),
                _F("--water-ppm", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _TERMINAL_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--grade", choices=nh3_spheres.GRADES),
            _F("--result", choices=nh3_spheres.RESULTS),
            _F("--status", choices=nh3_spheres.SPHERE_STATUSES),
        ),
        get_one=nh3_spheres.get_sphere,
        list_fn=nh3_spheres.list_spheres,
        status=(
            nh3_spheres.set_sphere_status,
            nh3_spheres.SPHERE_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "nh3call",
        "loading call",
        "nh3_call",
        ["code", "terminal", "call_ref", "loading_grade", "result", "status"],
        add=(
            nh3_calls.add_call,
            (
                _F("code"),
                _TERMINAL_REQ,
                _SPHERE_REQ,
                _F("--call-ref", **REQ),
                _F("--loaded-on", **REQ),
                _F("--loaded-tonnes", conv=int, **REQ),
                _F("--duration-hours-milli", conv=int, **REQ),
                _F("--purity-bp", conv=int, **REQ),
                _F("--water-ppm", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _TERMINAL_FILTER,
            _SPHERE_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--loading-grade", choices=nh3_calls.LOADING_GRADES),
            _F("--result", choices=nh3_calls.RESULTS),
            _F("--status", choices=nh3_calls.CALL_STATUSES),
        ),
        get_one=nh3_calls.get_call,
        list_fn=nh3_calls.list_calls,
        list_key="nh3_calls",
        status=(
            nh3_calls.set_call_status,
            nh3_calls.CALL_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "nh3check",
        "safety check",
        "nh3_check",
        ["code", "terminal", "health", "result", "status"],
        add=(
            nh3_checks.add_check,
            (
                _F("code"),
                _TERMINAL_REQ,
                _F("--checked-on", **REQ),
                _F("--detector-coverage-bp", conv=int, **REQ),
                _F("--max-nh3-ppm", conv=int, **REQ),
                _F("--relief-coverage-bp", conv=int, **REQ),
                _F("--exclusion-breaches", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _TERMINAL_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--health", choices=nh3_checks.HEALTHS),
            _F("--result", choices=nh3_checks.RESULTS),
            _F("--status", choices=nh3_checks.CHECK_STATUSES),
        ),
        get_one=nh3_checks.get_check,
        list_fn=nh3_checks.list_checks,
        status=(
            nh3_checks.set_check_status,
            nh3_checks.CHECK_STATUSES,
            (_ON,),
        ),
    )
