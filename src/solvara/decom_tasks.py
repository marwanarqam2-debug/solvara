"""Restoration work packages under a decommissioning program.

A task is one bounded piece of physical work — disconnect,
dismantle, pull foundations and cables, remediate soil, regrade,
revegetate — with its own window inside the program window, area
no larger than the program's, an estimate, and an actual cost that
lands only on completion (refused, never defaulted from the
estimate). Starting work needs an active program; planning tasks
against a draft is how activation earns its task-on-file guard.
"""

from __future__ import annotations

from solvara import decom_programs as programs
from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import require_non_negative, require_positive

TASK_KINDS = (
    "disconnect",
    "dismantle",
    "foundation_removal",
    "cable_removal",
    "road_removal",
    "soil_remediation",
    "regrading",
    "revegetation",
    "fencing",
    "other",
)
TASK_STATUSES = ("planned", "in_progress", "blocked", "completed", "cancelled")
TASK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("in_progress", "cancelled"),
    "in_progress": ("blocked", "completed", "cancelled"),
    "blocked": ("in_progress", "cancelled"),
    "completed": (),
    "cancelled": (),
}

_SELECT = (
    "SELECT decom_tasks.*, decom_programs.code AS program_code,"
    " decom_programs.status AS program_status FROM decom_tasks"
    " JOIN decom_programs ON decom_programs.id = decom_tasks.program_id"
)
_SPEC: entity.Spec = (
    "code",
    ("program", "program_code"),
    "program_status",
    "kind",
    "title",
    "contractor",
    "status",
    "planned_start_on",
    "due_on",
    "area_m2",
    "estimated_cents",
    entity.cents_field("estimated_usd", "estimated_cents"),
    "actual_cents",
    entity.cents_field("actual_usd", "actual_cents", optional=True),
    "completed_by",
    "completed_on",
    "created_by",
    *entity.SPEC_TAIL,
)
task_row = entity.row_lookup(_SELECT, "decom_tasks", "restoration task", "decom_task_not_found")
get_task = entity.presenter(task_row, _SPEC)
list_tasks = entity.lister(
    "list_tasks",
    _SELECT,
    _SPEC,
    "decom_tasks.due_on, decom_tasks.code",
    (
        ("program_code", "decom_programs.code", validate.optional_code),
        ("status", "decom_tasks.status", validate.choice_filter(TASK_STATUSES, "status")),
        ("kind", "decom_tasks.kind", validate.choice_filter(TASK_KINDS, "kind")),
    ),
)


def add_task(
    store: Store,
    actor: str,
    *,
    code: str,
    program_code: str,
    kind: str,
    title: str,
    planned_start_on: str,
    due_on: str,
    area_m2: int,
    estimated_cents: int,
    contractor: str = "",
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, TASK_KINDS, "kind")
    title = validate.require_name(title, "title")
    contractor = validate.optional_text(contractor, "contractor", max_len=160)
    start = parse_day(planned_start_on, "planned_start_on").isoformat()
    due = parse_day(due_on, "due_on").isoformat()
    if due < start:
        raise errors.ValidationError(
            "due_on precedes planned_start_on", code="decom_window_invalid"
        )
    require_positive(area_m2, "area_m2")
    require_non_negative(estimated_cents, "estimated")
    note = validate.optional_text(note, "note")
    with store.transaction():
        program = programs.require_program(store, program_code)
        if start < str(program["planned_start_on"]) or due > str(program["planned_end_on"]):
            raise errors.ValidationError(
                f"task window {start}..{due} falls outside program"
                f" {program_code} window {program['planned_start_on']}"
                f"..{program['planned_end_on']}",
                code="decom_task_outside_window",
            )
        if area_m2 > int(program["area_m2"]):
            raise errors.ValidationError(
                f"task area {area_m2} m2 exceeds program area"
                f" {program['area_m2']} m2; refused, not clamped",
                code="decom_task_area_above_program",
            )
        return entity.create_row(
            store,
            actor,
            table="decom_tasks",
            label="restoration task",
            values={
                "code": code,
                "program_id": program["id"],
                "kind": kind,
                "title": title,
                "contractor": contractor,
                "status": "planned",
                "planned_start_on": start,
                "due_on": due,
                "area_m2": area_m2,
                "estimated_cents": estimated_cents,
                "created_by": actor,
                "note": note,
            },
            audit_action="decomtask.add",
            entity="decom_task",
            detail=f"{program_code} {kind} due {due}",
            lookup=task_row,
            spec=_SPEC,
        )


def set_task_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    on: str | None = None,
    actual_cents: int | None = None,
) -> Payload:
    target = validate.require_choice(status, TASK_STATUSES, "status")
    completed_on = day_or_today(on, "on") if target == "completed" else None
    if on is not None and target != "completed":
        parse_day(on, "on")
    if target == "completed":
        if actual_cents is None:
            raise errors.ValidationError(
                "completing a task needs its actual cost", code="decom_actual_required"
            )
        require_non_negative(actual_cents, "actual")
    elif actual_cents is not None:
        raise errors.ValidationError(
            "actual cost lands only on completion", code="decom_actual_early"
        )
    with store.transaction():
        row: Row = task_row(store, code)
        program = programs.program_row(store, str(row["program_code"]))

        def guard() -> None:
            if target in ("in_progress", "completed"):
                programs.require_active_program(store, program, f"task {target}")
            if target == "completed" and str(completed_on) < str(row["planned_start_on"]):
                raise errors.ValidationError(
                    "completion date precedes planned_start_on",
                    code="decom_completed_before_start",
                )

        extra: dict[str, object] = {}
        if target == "completed":
            extra = {
                "actual_cents": actual_cents,
                "completed_by": actor,
                "completed_on": completed_on,
            }
        entity.apply_status_change(
            store,
            actor,
            table="decom_tasks",
            label="restoration task",
            row=row,
            target=target,
            transitions=TASK_TRANSITIONS,
            audit_action="decomtask.status",
            entity="decom_task",
            guard=guard,
            extra=extra,
        )
        return get_task(store, code)
