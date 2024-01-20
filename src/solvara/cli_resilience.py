"""CLI for resilience drills, readiness checks and islanding events."""

from __future__ import annotations

from solvara import (
    cli_fields as _cf,
)
from solvara import (
    drill_remediations,
    drills,
    island_events,
    readiness,
    resilience_reports,
)
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.render import Payload

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ, FROM_TO_FIELDS = _cf.REQ, _cf.FROM_TO_FIELDS
energy, opt, or_empty, percent, power = (
    _cf.energy,
    _cf.opt,
    _cf.or_empty,
    _cf.percent,
    _cf.power,
)
lines_report_command = _cf.lines_report_command
headline_lines = _cf.headline_lines

_DRILL: Columns = [
    "code",
    "site",
    "zone",
    "sequence",
    "drill_kind",
    "scheduled_on",
    "conducted_on",
    "duration_minutes",
    "result",
    "status",
    "open_remediation_count",
]
_REMEDIATION: Columns = [
    "code",
    "drill",
    "site",
    "title",
    "owner",
    "due_on",
    "severity",
    "status",
    "closed_by",
]
_CHECK: Columns = [
    "code",
    "unit",
    "site",
    "checked_on",
    "checker",
    "level_bp",
    "min_reserve_bp",
    ("stored_energy_kwh", "stored kwh"),
    "runtime_minutes",
    "ready",
    "status",
]
_EVENT: Columns = [
    "code",
    "zone",
    "site",
    "cause",
    "started_at",
    "ended_at",
    ("peak_load_kw", "peak kw"),
    ("load_shed_kw", "shed kw"),
    "tiers_shed",
    ("served_kwh", "served kwh"),
    ("unserved_kwh", "unserved kwh"),
    "status",
]
_NOTE = _F("--note", conv=or_empty)
_ON = _F("--on")
_AT = _F("--at")
_CODE_ONLY = (_F("code"),)
_SITE_FILTER = _F("--site", kw="site_code")
_ZONE_FILTER = _F("--zone", kw="zone_code")


def _summary_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['passed_count']} of {report['conducted_count']} conducted"
        f" drills passed as of {report['as_of']};"
        f" {report['overdue_remediation_count']} overdue remediations,"
        f" {report['unremediated_count']} unremediated failures",
        (
            list(report["by_kind"]),
            ["drill_kind", "conducted_count", "passed_count", "failed_count", "pass_rate_bp"],
        ),
        (
            list(report["overdue_remediations"]),
            ["remediation", "drill", "severity", "owner", "due_on", "days_overdue"],
        ),
    )


def _ledger_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['event_count']} islanding events; served"
        f" {report['served_kwh']} kWh, unserved {report['unserved_kwh']} kWh,"
        f" {report['open_count']} open, {report['failed_count']} failed",
        (
            list(report["events"]),
            [
                "event",
                "zone",
                "cause",
                "started_at",
                "duration_seconds",
                "load_shed_kw",
                "tiers_shed",
                "served_share_bp",
                "status",
            ],
        ),
    )


def _coverage_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['covered_count']} of {report['site_count']} sites covered"
        f" as of {report['as_of']} (unit, sequence, passed drill)",
        (
            list(report["sites"]),
            [
                "site",
                "available_unit_count",
                "approved_sequence_count",
                "recent_passed_drill_count",
                "zone_count",
                "covered",
            ],
        ),
    )


def _drill_group(sub: SubParsers) -> None:
    unit = ("resilience_drill", _DRILL)
    command_group(
        sub,
        "drill",
        "resilience drills and drill reporting",
        (
            _E(
                "add",
                "schedule a resilience drill",
                *unit,
                drills.add_drill,
                (
                    _F("code"),
                    _F("--site", kw="site_code", **REQ),
                    _ZONE_FILTER,
                    _F("--sequence", kw="sequence_code"),
                    _F("--drill-kind", choices=drills.DRILL_KINDS, **REQ),
                    _F("--scheduled-on", **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list resilience drills with remediation rollups",
                "resilience_drills",
                _DRILL,
                drills.list_drills,
                (
                    _SITE_FILTER,
                    _ZONE_FILTER,
                    _F("--sequence", kw="sequence_code"),
                    _F("--status", choices=drills.DRILL_STATUSES),
                    _F("--drill-kind", choices=drills.DRILL_KINDS),
                    _F("--result", choices=drills.DRILL_RESULTS),
                ),
            ),
            _R("show", "show one resilience drill", *unit, drills.get_drill, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "scheduled/conducted/signed_off (second person)/cancelled",
                "resilience_drill",
                drills.set_drill_status,
                drills.DRILL_STATUSES,
                (
                    _ON,
                    _F("--result", choices=drills.DRILL_RESULTS),
                    _F("--duration-minutes", type=int),
                ),
            ),
            lines_report_command(
                "summary",
                "pass rate and overdue remediations; exit 1 on attention",
                "drill_summary",
                resilience_reports.drill_summary,
                (_F("--as-of", **REQ), _SITE_FILTER, *FROM_TO_FIELDS),
                _summary_lines,
                negative="attention",
            ),
        ),
    )


def _remediation_group(sub: SubParsers) -> None:
    unit = ("drill_remediation", _REMEDIATION)
    command_group(
        sub,
        "remediation",
        "remediation actions from failed drills",
        (
            _E(
                "add",
                "raise a remediation against a conducted drill",
                *unit,
                drill_remediations.add_remediation,
                (
                    _F("code"),
                    _F("--drill", kw="drill_code", **REQ),
                    _F("--title", **REQ),
                    _F("--owner", **REQ),
                    _F("--due-on", **REQ),
                    _F(
                        "--severity",
                        choices=drill_remediations.REMEDIATION_SEVERITIES,
                        default="major",
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list drill remediations by due date",
                "drill_remediations",
                _REMEDIATION,
                drill_remediations.list_remediations,
                (
                    _F("--drill", kw="drill_code"),
                    _SITE_FILTER,
                    _F("--status", choices=drill_remediations.REMEDIATION_STATUSES),
                    _F("--severity", choices=drill_remediations.REMEDIATION_SEVERITIES),
                ),
            ),
            _R(
                "show",
                "show one drill remediation",
                *unit,
                drill_remediations.get_remediation,
                _CODE_ONLY,
            ),
            _cf.status_leaf(
                "status",
                "open/in_progress/completed/waived (second person)",
                "drill_remediation",
                drill_remediations.set_remediation_status,
                drill_remediations.REMEDIATION_STATUSES,
                (_ON,),
            ),
        ),
    )


def _readiness_group(sub: SubParsers) -> None:
    unit = ("readiness_check", _CHECK)
    command_group(
        sub,
        "readiness",
        "fuel and charge readiness checks",
        (
            _E(
                "add",
                "record a readiness check for a unit",
                *unit,
                readiness.add_check,
                (
                    _F("code"),
                    _F("--unit", kw="unit_code", **REQ),
                    _F("--checked-on", **REQ),
                    _F("--checker", **REQ),
                    _F(
                        "--stored-kwh",
                        kw="stored_energy_wh",
                        conv=energy("stored_kwh"),
                        **REQ,
                    ),
                    _F(
                        "--fuel-percent",
                        kw="fuel_level_bp",
                        conv=opt(percent("fuel_level"), None),
                    ),
                    _F(
                        "--charge-percent",
                        kw="charge_level_bp",
                        conv=opt(percent("charge_level"), None),
                    ),
                    _F("--runtime-minutes", type=int, default=0),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list readiness checks with derived pass/fail",
                "readiness_checks",
                _CHECK,
                readiness.list_checks,
                (
                    _F("--unit", kw="unit_code"),
                    _SITE_FILTER,
                    _F("--status", choices=readiness.CHECK_STATUSES),
                ),
            ),
            _R(
                "show",
                "show one readiness check",
                *unit,
                readiness.get_check,
                _CODE_ONLY,
            ),
            _cf.status_leaf(
                "status",
                "recorded/verified (second person)/void",
                "readiness_check",
                readiness.set_check_status,
                readiness.CHECK_STATUSES,
                (_ON,),
            ),
        ),
    )


def _event_group(sub: SubParsers) -> None:
    unit = ("islanding_event", _EVENT)
    command_group(
        sub,
        "islandevent",
        "islanding events with load-shed accounting",
        (
            _E(
                "add",
                "start an islanding event for a zone",
                *unit,
                island_events.add_event,
                (
                    _F("code"),
                    _F("--zone", kw="zone_code", **REQ),
                    _F("--cause", choices=island_events.EVENT_CAUSES, **REQ),
                    _F("--started-at", **REQ),
                    _F("--peak-load-kw", kw="peak_load_w", conv=power("peak_load_kw"), **REQ),
                    _F(
                        "--load-shed-kw",
                        kw="load_shed_w",
                        conv=power("load_shed_kw"),
                        default="0",
                    ),
                    _F("--tiers-shed", type=int, default=0),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list islanding events with served share",
                "islanding_events",
                _EVENT,
                island_events.list_events,
                (
                    _ZONE_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=island_events.EVENT_STATUSES),
                    _F("--cause", choices=island_events.EVENT_CAUSES),
                ),
            ),
            _R(
                "show",
                "show one islanding event",
                *unit,
                island_events.get_event,
                _CODE_ONLY,
            ),
            _cf.status_leaf(
                "status",
                "islanded/resynchronised/failed with energy account",
                "islanding_event",
                island_events.set_event_status,
                island_events.EVENT_STATUSES,
                (
                    _AT,
                    _F(
                        "--served-kwh",
                        kw="served_energy_wh",
                        conv=energy("served_kwh"),
                        default="0",
                    ),
                    _F(
                        "--unserved-kwh",
                        kw="unserved_energy_wh",
                        conv=energy("unserved_kwh"),
                        default="0",
                    ),
                    _F(
                        "--load-shed-kw",
                        kw="load_shed_w",
                        conv=opt(power("load_shed_kw"), None),
                    ),
                    _F("--tiers-shed", type=int),
                ),
            ),
            lines_report_command(
                "ledger",
                "islanding history; exit 1 while open or failed events exist",
                "event_ledger",
                resilience_reports.event_ledger,
                (_SITE_FILTER, _ZONE_FILTER, *FROM_TO_FIELDS),
                _ledger_lines,
                negative="attention",
            ),
        ),
    )


def _coverage_group(sub: SubParsers) -> None:
    command_group(
        sub,
        "resilience",
        "black-start coverage reporting",
        (
            lines_report_command(
                "coverage",
                "per-site unit/sequence/drill coverage; exit 1 while uncovered",
                "coverage_report",
                resilience_reports.coverage_report,
                (_F("--as-of", **REQ), _F("--within-days", type=int, default=365)),
                _coverage_lines,
                negative="uncovered",
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    _drill_group(sub)
    _remediation_group(sub)
    _readiness_group(sub)
    _event_group(sub)
    _coverage_group(sub)
