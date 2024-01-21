"""CLI for restoration sequences and their ordered steps."""

from __future__ import annotations

from solvara import (
    cli_fields as _cf,
)
from solvara import (
    resilience_reports,
    restoration,
    restoration_steps,
)
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.render import Payload

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
or_empty = _cf.or_empty
lines_report_command = _cf.lines_report_command
headline_lines = _cf.headline_lines

_SEQUENCE: Columns = [
    "code",
    "site",
    "zone",
    "name",
    "trigger_kind",
    "target_duration_minutes",
    "estimated_minutes",
    "step_count",
    "status",
    "approved_by",
]
_STEP: Columns = [
    "code",
    "sequence",
    "step_order",
    "action_kind",
    "unit",
    "zone",
    "load_tier",
    "estimated_minutes",
    "depends_on_order",
    "status",
]
_NOTE = _F("--note", conv=or_empty)
_ON = _F("--on")
_AT = _F("--at")
_CODE_ONLY = (_F("code"),)
_SITE_REQ = _F("--site", kw="site_code", **REQ)
_SITE_FILTER = _F("--site", kw="site_code")
_ZONE_FILTER = _F("--zone", kw="zone_code")
_UNIT_FILTER = _F("--unit", kw="unit_code")


def _plan_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"sequence {report['sequence']} ({report['status']}) estimates"
        f" {report['estimated_minutes']} min, critical path"
        f" {report['critical_path_minutes']} min against"
        f" {report['target_duration_minutes']} min target;"
        f" {report['approved_path_count']} approved paths",
        (
            list(report["steps"]),
            [
                "step_order",
                "step",
                "action_kind",
                "unit",
                "load_tier",
                "estimated_minutes",
                "depends_on_order",
                "status",
            ],
        ),
    )


def _sequence_group(sub: SubParsers) -> None:
    unit = ("restoration_sequence", _SEQUENCE)
    command_group(
        sub,
        "sequence",
        "restoration sequences and their plan",
        (
            _E(
                "add",
                "draft a restoration sequence",
                *unit,
                restoration.add_sequence,
                (
                    _F("code"),
                    _SITE_REQ,
                    _ZONE_FILTER,
                    _F("--name", **REQ),
                    _F("--trigger-kind", choices=restoration.TRIGGER_KINDS, **REQ),
                    _F("--target-minutes", kw="target_duration_minutes", type=int, **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list restoration sequences with step rollups",
                "restoration_sequences",
                _SEQUENCE,
                restoration.list_sequences,
                (
                    _SITE_FILTER,
                    _ZONE_FILTER,
                    _F("--status", choices=restoration.SEQUENCE_STATUSES),
                    _F("--trigger-kind", choices=restoration.TRIGGER_KINDS),
                ),
            ),
            _R(
                "show",
                "show one restoration sequence",
                *unit,
                restoration.get_sequence,
                _CODE_ONLY,
            ),
            _cf.status_leaf(
                "status",
                "draft/approved (second person)/active/completed/aborted/superseded",
                "restoration_sequence",
                restoration.set_sequence_status,
                restoration.SEQUENCE_STATUSES,
                (_ON, _AT),
            ),
            lines_report_command(
                "plan",
                "ordered steps, critical path and referenced plant",
                "sequence_plan",
                resilience_reports.sequence_plan,
                _CODE_ONLY,
                _plan_lines,
                negative="attention",
            ),
        ),
    )


def _step_group(sub: SubParsers) -> None:
    unit = ("restoration_step", _STEP)
    command_group(
        sub,
        "seqstep",
        "ordered steps inside restoration sequences",
        (
            _E(
                "add",
                "add a step to a draft sequence",
                *unit,
                restoration_steps.add_step,
                (
                    _F("code"),
                    _F("--sequence", kw="sequence_code", **REQ),
                    _F("--order", kw="step_order", type=int, **REQ),
                    _F("--action-kind", choices=restoration_steps.ACTION_KINDS, **REQ),
                    _F("--estimated-minutes", type=int, **REQ),
                    _UNIT_FILTER,
                    _ZONE_FILTER,
                    _F("--load-tier", type=int),
                    _F("--depends-on", kw="depends_on_order", type=int),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list restoration steps in execution order",
                "restoration_steps",
                _STEP,
                restoration_steps.list_steps,
                (
                    _F("--sequence", kw="sequence_code"),
                    _UNIT_FILTER,
                    _ZONE_FILTER,
                    _F("--status", choices=restoration_steps.STEP_STATUSES),
                    _F("--action-kind", choices=restoration_steps.ACTION_KINDS),
                ),
            ),
            _R(
                "show",
                "show one restoration step",
                *unit,
                restoration_steps.get_step,
                _CODE_ONLY,
            ),
            _cf.status_leaf(
                "status",
                "pending/in_progress/done/skipped/failed",
                "restoration_step",
                restoration_steps.set_step_status,
                restoration_steps.STEP_STATUSES,
                (_AT,),
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    _sequence_group(sub)
    _step_group(sub)
