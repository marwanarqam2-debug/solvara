"""CLI for resilience drills, readiness checks and islanding events.

Split from ``cli_resilience`` at the head seam: field specs and report-line declarations
live here; mutations stay in ``cli_resilience``, which
import surface.
"""

from __future__ import annotations

from solvara import (
    cli_fields as _cf,
)
from solvara import (
    drills,
    resilience_reports,
)
from solvara.cli_common import Columns, SubParsers, command_group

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
_AT = _F("--at")
_ZONE_FILTER = _F("--zone", kw="zone_code")


_summary_lines = _cf.report_lines(
    "{passed_count} of {conducted_count} conducted drills passed as of {as_of}; "
    "{overdue_remediation_count} overdue remediations, {unremediated_count} unremediated "
    "failures",
    ("by_kind", ["drill_kind", "conducted_count", "passed_count", "failed_count", "pass_rate_bp"]),
    (
        "overdue_remediations",
        ["remediation", "drill", "severity", "owner", "due_on", "days_overdue"],
    ),
)


_ledger_lines = _cf.report_lines(
    "{event_count} islanding events; served {served_kwh} kWh, unserved {unserved_kwh} kWh, "
    "{open_count} open, {failed_count} failed",
    (
        "events",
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


_coverage_lines = _cf.report_lines(
    "{covered_count} of {site_count} sites covered as of {as_of} (unit, sequence, passed " "drill)",
    (
        "sites",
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
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list resilience drills with remediation rollups",
                "resilience_drills",
                _DRILL,
                drills.list_drills,
                (
                    _cf.SITE_FILTER_FIELD,
                    _ZONE_FILTER,
                    _F("--sequence", kw="sequence_code"),
                    _F("--status", choices=drills.DRILL_STATUSES),
                    _F("--drill-kind", choices=drills.DRILL_KINDS),
                    _F("--result", choices=drills.DRILL_RESULTS),
                ),
            ),
            _R("show", "show one resilience drill", *unit, drills.get_drill, _cf.CODE_ONLY_FIELDS),
            _cf.status_leaf(
                "status",
                "scheduled/conducted/signed_off (second person)/cancelled",
                "resilience_drill",
                drills.set_drill_status,
                drills.DRILL_STATUSES,
                (
                    _cf.ON_FIELD,
                    _F("--result", choices=drills.DRILL_RESULTS),
                    _F("--duration-minutes", type=int),
                ),
            ),
            lines_report_command(
                "summary",
                "pass rate and overdue remediations; exit 1 on attention",
                "drill_summary",
                resilience_reports.drill_summary,
                (_F("--as-of", **REQ), _cf.SITE_FILTER_FIELD, *FROM_TO_FIELDS),
                _summary_lines,
                negative="attention",
            ),
        ),
    )
