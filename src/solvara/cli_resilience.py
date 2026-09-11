"""CLI for resilience drills, readiness checks and islanding events."""

from __future__ import annotations  # noqa: I001

from solvara import (
    cli_fields as _cf,
)
from solvara import (
    drill_remediations,
    island_events,
    readiness,
    resilience_reports,
)
from solvara.cli_common import SubParsers, command_group

from solvara.cli_resilience_fields import (
    _E as _E,
    _L as _L,
    _R as _R,
    _F as _F,
    REQ as REQ,
    FROM_TO_FIELDS as FROM_TO_FIELDS,
    energy as energy,
    opt as opt,
    or_empty as or_empty,
    percent as percent,
    power as power,
    lines_report_command as lines_report_command,
    headline_lines as headline_lines,
    _DRILL as _DRILL,
    _REMEDIATION as _REMEDIATION,
    _CHECK as _CHECK,
    _EVENT as _EVENT,
    _AT as _AT,
    _ZONE_FILTER as _ZONE_FILTER,
    _summary_lines as _summary_lines,
    _ledger_lines as _ledger_lines,
    _coverage_lines as _coverage_lines,
    _drill_group as _drill_group,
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
                    _cf.NOTE_FIELD,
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
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=drill_remediations.REMEDIATION_STATUSES),
                    _F("--severity", choices=drill_remediations.REMEDIATION_SEVERITIES),
                ),
            ),
            _R(
                "show",
                "show one drill remediation",
                *unit,
                drill_remediations.get_remediation,
                _cf.CODE_ONLY_FIELDS,
            ),
            _cf.status_leaf(
                "status",
                "open/in_progress/completed/waived (second person)",
                "drill_remediation",
                drill_remediations.set_remediation_status,
                drill_remediations.REMEDIATION_STATUSES,
                (_cf.ON_FIELD,),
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
                    _cf.NOTE_FIELD,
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
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=readiness.CHECK_STATUSES),
                ),
            ),
            _R(
                "show",
                "show one readiness check",
                *unit,
                readiness.get_check,
                _cf.CODE_ONLY_FIELDS,
            ),
            _cf.status_leaf(
                "status",
                "recorded/verified (second person)/void",
                "readiness_check",
                readiness.set_check_status,
                readiness.CHECK_STATUSES,
                (_cf.ON_FIELD,),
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
                    _cf.NOTE_FIELD,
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
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=island_events.EVENT_STATUSES),
                    _F("--cause", choices=island_events.EVENT_CAUSES),
                ),
            ),
            _R(
                "show",
                "show one islanding event",
                *unit,
                island_events.get_event,
                _cf.CODE_ONLY_FIELDS,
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
                (_cf.SITE_FILTER_FIELD, _ZONE_FILTER, *FROM_TO_FIELDS),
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
