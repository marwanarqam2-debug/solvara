"""CLI for noise/flicker complaints and mitigation actions.

Split from cli_noise.py at the complaint seam, mirroring the domain
split between noise.py and complaints.py/mitigations.py.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import complaints, mitigations, noise_reports
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.render import Payload

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
money, opt, or_empty = _cf.money, _cf.opt, _cf.or_empty
lines_report_command = _cf.lines_report_command
headline_lines = _cf.headline_lines

_COMPLAINT: Columns = [
    "code",
    "receptor",
    "received_on",
    "category",
    "severity",
    "status",
    "ack_due_on",
    "resolve_due_on",
    "resolved_on",
]
_MITIGATION: Columns = [
    "code",
    "receptor",
    "complaint",
    "reading",
    "action_type",
    "planned_on",
    "due_on",
    "cost",
    "status",
]

_NOTE = _F("--note", conv=or_empty)
_ON = _F("--on")
_CODE_ONLY = (_F("code"),)
_SITE_FILTER = _F("--site", kw="site_code")
_RECEPTOR_REQ = _F("--receptor", kw="receptor_code", **REQ)
_RECEPTOR_FILTER = _F("--receptor", kw="receptor_code")


def _sla_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['open_count']} open complaints as of {report['as_of']},"
        f" {report['overdue_count']} overdue"
        f" ({report['ack_overdue_count']} acknowledgement,"
        f" {report['resolve_overdue_count']} resolution);"
        f" {report['resolved_late_count']} resolved late",
        (
            list(report["complaints"]),
            [
                "complaint",
                "receptor",
                "severity",
                "status",
                "received_on",
                "age_days",
                "resolve_due_on",
                "days_overdue",
            ],
        ),
    )


def _complaint_group(sub: SubParsers) -> None:
    unit = ("complaint", _COMPLAINT)
    command_group(
        sub,
        "complaint",
        "noise and flicker complaints with SLA",
        (
            _E(
                "add",
                "log a complaint against a receptor",
                *unit,
                complaints.add_complaint,
                (
                    _F("code"),
                    _RECEPTOR_REQ,
                    _F("--received-on", **REQ),
                    _F("--complainant", **REQ),
                    _F("--channel", choices=complaints.CHANNELS, **REQ),
                    _F("--category", choices=complaints.CATEGORIES, **REQ),
                    _F("--severity", choices=complaints.SEVERITIES, **REQ),
                    _F("--description", **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list complaints",
                "complaints",
                _COMPLAINT,
                complaints.list_complaints,
                (
                    _RECEPTOR_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=complaints.COMPLAINT_STATUSES),
                    _F("--category", choices=complaints.CATEGORIES),
                    _F("--severity", choices=complaints.SEVERITIES),
                ),
            ),
            _R("show", "show one complaint", *unit, complaints.get_complaint, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "received/acknowledged/investigating/resolved/closed/rejected",
                "complaint",
                complaints.set_complaint_status,
                complaints.COMPLAINT_STATUSES,
                (_ON, _F("--findings", conv=or_empty)),
            ),
            lines_report_command(
                "sla",
                "open complaints against SLA deadlines; exit 1 while any is overdue",
                "complaint_sla",
                noise_reports.complaint_sla,
                (_F("--as-of", **REQ), _SITE_FILTER, _RECEPTOR_FILTER),
                _sla_lines,
                negative="overdue_found",
            ),
        ),
    )


def _mitigation_group(sub: SubParsers) -> None:
    unit = ("mitigation", _MITIGATION)
    command_group(
        sub,
        "mitigation",
        "mitigation actions for complaints and exceedances",
        (
            _E(
                "add",
                "plan a mitigation action at a receptor",
                *unit,
                mitigations.add_mitigation,
                (
                    _F("code"),
                    _RECEPTOR_REQ,
                    _F("--action-type", choices=mitigations.ACTION_TYPES, **REQ),
                    _F("--description", **REQ),
                    _F("--planned-on", **REQ),
                    _F("--due-on", **REQ),
                    _F("--complaint", kw="complaint_code"),
                    _F("--reading", kw="reading_code"),
                    _F("--cost", kw="cost_cents", conv=opt(money("cost"), 0)),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list mitigation actions",
                "mitigations",
                _MITIGATION,
                mitigations.list_mitigations,
                (
                    _RECEPTOR_FILTER,
                    _SITE_FILTER,
                    _F("--complaint", kw="complaint_code"),
                    _F("--reading", kw="reading_code"),
                    _F("--status", choices=mitigations.MITIGATION_STATUSES),
                    _F("--action-type", choices=mitigations.ACTION_TYPES),
                ),
            ),
            _R("show", "show one mitigation action", *unit, mitigations.get_mitigation, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "planned/in_progress/completed/verified (second person)/cancelled",
                "mitigation",
                mitigations.set_mitigation_status,
                mitigations.MITIGATION_STATUSES,
                (_ON,),
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    _complaint_group(sub)
    _mitigation_group(sub)
