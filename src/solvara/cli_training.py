"""Training and competency commands."""

from __future__ import annotations

import argparse
from typing import Any

from solvara import competency, competency_matrix, training, training_reports
from solvara.cli_common import (
    AS_OF_ARG,
    CODE_ARG,
    WITHIN_DAYS_ARG,
    Columns,
    arg,
    command_group,
    entity_handler,
    list_handler,
    read_handler,
    report_handler,
    status_handler,
)
from solvara.crew import CREW_ROLES
from solvara.render import Payload
from solvara.store import Store
from solvara.units import parse_milliunits, parse_percent_bp

_COURSE_COLS: Columns = ["code", "title", "provider", "kind", "level", "status"]
_RECORD_COLS: Columns = ["code", "crew", "course", "completed_on", "expires_on", "result"]
_REQ_COLS: Columns = ["code", "role", "kind", "level_required", "site", "status"]

_course_add = entity_handler(
    "course",
    [],
    lambda a, s, actor: training.add_course(
        s,
        actor,
        code=a.code,
        title=a.title,
        provider=a.provider,
        kind=a.kind,
        level=a.level,
        duration_hours_milli=parse_milliunits(a.duration_hours, "duration_hours"),
        validity_months=a.validity_months,
        note=a.note or "",
    ),
)
_course_list = list_handler(
    "courses", _COURSE_COLS, lambda a, s: training.list_courses(s, kind=a.kind, status=a.status)
)
_course_show = read_handler("course", [], lambda a, s: training.get_course(s, a.code))
_course_status = status_handler("course", training.set_course_status)

_record_add = entity_handler(
    "record",
    [],
    lambda a, s, actor: training.add_record(
        s,
        actor,
        code=a.code,
        crew_code=a.crew,
        course_code=a.course,
        completed_on=a.completed_on,
        assessor=a.assessor,
        result=a.result,
        score_bp=parse_percent_bp(a.score_percent, "score") if a.score_percent else None,
        note=a.note or "",
    ),
)
_record_list = list_handler(
    "records",
    _RECORD_COLS,
    lambda a, s: training.list_records(s, crew_code=a.crew, course_code=a.course, result=a.result),
)
_record_show = read_handler("record", [], lambda a, s: training.get_record(s, a.code))


def _expiring(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = training_reports.expiring_training(
        store, as_of=args.as_of, within_days=args.within_days
    )
    lines = [
        f"{report['count']} latest passes expired or expiring by {report['horizon']}"
        f" ({report['expired_count']} already expired)"
    ]
    lines += [
        f"{item['crew']} {item['course']} expires {item['expires_on']}"
        f" ({item['days_left']} days, {item['state']})"
        for item in report["records"]
    ]
    return {"expiring": report}, lines, 1 if report["count"] else 0


def _stats(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = training_reports.course_stats(store, as_of=args.as_of)
    lines = [
        f"{report['attempts']} attempts, {report['passes']} passes,"
        f" {report['valid_passes']} valid, {report['expired_passes']} expired"
    ]
    lines += [
        f"{item['course']}: {item['passes']}/{item['attempts']} passed"
        f" ({item['pass_rate']}), {item['valid_passes']} currently valid"
        for item in report["courses"]
    ]
    return {"stats": report}, lines, 1 if report["expired_passes"] else 0


_requirement_add = entity_handler(
    "requirement",
    [],
    lambda a, s, actor: competency.add_requirement(
        s,
        actor,
        code=a.code,
        role=a.role,
        kind=a.kind,
        level_required=a.level,
        site_code=a.site,
        note=a.note or "",
    ),
)
_requirement_list = list_handler(
    "requirements",
    _REQ_COLS,
    lambda a, s: competency.list_requirements(
        s, role=a.role, kind=a.kind, status=a.status, site_code=a.site
    ),
)
_requirement_show = read_handler(
    "requirement", [], lambda a, s: competency.get_requirement(s, a.code)
)
_requirement_status = status_handler("requirement", competency.set_requirement_status)


def _matrix_lines(report: Payload, cells_key: str) -> list[str]:
    lines = [
        f"{report['satisfied_count']}/{report['cell_count']} cells satisfied"
        f" ({report['coverage']}), {report['gap_count']} gaps"
        f" ({report['expired_count']} expired, {report['missing_count']} missing)"
    ]
    lines += [
        f"{cell['crew']} {cell['requirement']} {cell['kind']} level"
        f" {cell['level_required']}: {cell['state']} ({cell['reason']})"
        for cell in report[cells_key]
    ]
    return lines


def _scope(args: argparse.Namespace) -> competency_matrix.MatrixFilters:
    return competency_matrix.MatrixFilters(
        site_code=args.site,
        role=args.role,
        crew_code=args.crew,
        include_inactive=bool(args.include_inactive),
    )


def _matrix_like(
    args: argparse.Namespace, store: Store, *, gaps_only: bool
) -> tuple[Payload, list[str], int]:
    build = competency_matrix.gaps_report if gaps_only else competency_matrix.matrix
    report = build(store, as_of=args.as_of, filters=_scope(args))
    key = "gaps" if gaps_only else "matrix"
    lines = _matrix_lines(report, "gaps" if gaps_only else "cells")
    return {key: report}, lines, 1 if report["gap_count"] else 0


def _matrix(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    return _matrix_like(args, store, gaps_only=False)


def _gaps(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    return _matrix_like(args, store, gaps_only=True)


_crew_summary = report_handler(
    "competency",
    lambda a, s: competency_matrix.crew_summary(s, as_of=a.as_of, crew_code=a.code),
    "gap_count",
)

_MATRIX_ARGS = (
    AS_OF_ARG,
    arg("--site"),
    arg("--role", choices=CREW_ROLES),
    arg("--crew"),
    arg("--include-inactive", action="store_true"),
)
_KIND_ARG = arg("--kind", required=True, choices=training.COMPETENCY_KINDS)


def register(sub: Any) -> None:
    command_group(
        sub,
        "training",
        "training courses and assessed records",
        (
            (
                "course-add",
                "add a training course",
                _course_add,
                (
                    CODE_ARG,
                    arg("--title", required=True),
                    arg("--provider", required=True),
                    _KIND_ARG,
                    arg("--level", type=int, default=1),
                    arg("--duration-hours", required=True),
                    arg("--validity-months", type=int, default=0),
                    arg("--note"),
                ),
            ),
            (
                "course-list",
                "list training courses",
                _course_list,
                (
                    arg("--kind", choices=training.COMPETENCY_KINDS),
                    arg("--status", choices=training.COURSE_STATUSES),
                ),
            ),
            ("course-show", "show one course with record counts", _course_show, (CODE_ARG,)),
            (
                "course-status",
                "retire or reactivate a course",
                _course_status,
                (CODE_ARG, arg("status", choices=training.COURSE_STATUSES)),
            ),
            (
                "record-add",
                "record an assessed training attempt",
                _record_add,
                (
                    CODE_ARG,
                    arg("--crew", required=True),
                    arg("--course", required=True),
                    arg("--completed-on", required=True),
                    arg("--assessor", required=True),
                    arg("--result", required=True, choices=training.RESULTS),
                    arg("--score-percent"),
                    arg("--note"),
                ),
            ),
            (
                "record-list",
                "list training records",
                _record_list,
                (arg("--crew"), arg("--course"), arg("--result", choices=training.RESULTS)),
            ),
            ("record-show", "show one training record", _record_show, (CODE_ARG,)),
            (
                "expiring",
                "latest passes expired or expiring soon",
                _expiring,
                (AS_OF_ARG, WITHIN_DAYS_ARG),
            ),
            ("stats", "course completion statistics", _stats, (AS_OF_ARG,)),
        ),
    )
    command_group(
        sub,
        "competency",
        "competency requirements and matrix",
        (
            (
                "requirement-add",
                "add a competency requirement",
                _requirement_add,
                (
                    CODE_ARG,
                    arg("--role", required=True, choices=CREW_ROLES),
                    _KIND_ARG,
                    arg("--level", type=int, default=1),
                    arg("--site"),
                    arg("--note"),
                ),
            ),
            (
                "requirement-list",
                "list competency requirements",
                _requirement_list,
                (
                    arg("--role", choices=CREW_ROLES),
                    arg("--kind", choices=training.COMPETENCY_KINDS),
                    arg("--status", choices=competency.REQUIREMENT_STATUSES),
                    arg("--site"),
                ),
            ),
            ("requirement-show", "show one requirement", _requirement_show, (CODE_ARG,)),
            (
                "requirement-status",
                "retire or restore a requirement",
                _requirement_status,
                (CODE_ARG, arg("status", choices=competency.REQUIREMENT_STATUSES)),
            ),
            ("matrix", "crew-by-requirement competency matrix", _matrix, _MATRIX_ARGS),
            ("gaps", "only the unsatisfied competency cells", _gaps, _MATRIX_ARGS),
            ("crew", "one crew member's competency position", _crew_summary, (CODE_ARG, AS_OF_ARG)),
        ),
    )
