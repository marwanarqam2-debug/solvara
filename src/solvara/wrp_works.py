"""Repowering works: the physical sequence of the swap.

Works dismantle old turbines, build or extend foundations,
crane-lift new turbines into place, cable them, take the grid
outage, commission, and restore the ground. A work sits inside
its project window, names the turbine it acts on where the kind
has one, and may not overlap another open work on the same
turbine or repeat an open dismantle, lift or commissioning for
it. Completion is second-person with the actual cost, and
completing a dismantle, crane lift or commissioning work moves
its turbine to removed, installed or commissioned in the same
transaction -- the turbine register never claims an event no
work recorded.
"""

from __future__ import annotations

from datetime import date

from solvara import entity, errors, validate
from solvara import wrp_projects as projects
from solvara import wrp_turbines as turbines
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import require_non_negative

WORK_KINDS = (
    "dismantle",
    "foundation",
    "crane_lift",
    "cable",
    "grid_outage",
    "commissioning",
    "restoration",
)
WORK_STATUSES = ("planned", "in_progress", "completed", "cancelled")
WORK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("in_progress", "completed", "cancelled"),
    "in_progress": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
# Turbine event each work kind drives on completion, if any.
WORK_EVENTS = {
    "dismantle": "removed",
    "crane_lift": "installed",
    "commissioning": "commissioned",
}
# Role the named turbine must have, per kind; None means no turbine.
WORK_ROLES: dict[str, str | None] = {
    "dismantle": "old",
    "foundation": "new",
    "crane_lift": "new",
    "cable": None,
    "grid_outage": None,
    "commissioning": "new",
    "restoration": None,
}

_SELECT = (
    "SELECT wrp_works.*, wrp_projects.code AS project_code,"
    " wrp_projects.status AS project_status,"
    " wrp_projects.starts_on AS project_starts_on,"
    " wrp_projects.target_cod_on AS project_target_cod_on,"
    " wrp_turbines.code AS turbine_code, wrp_turbines.role AS turbine_role,"
    " sites.code AS site_code FROM wrp_works"
    " JOIN wrp_projects ON wrp_projects.id = wrp_works.project_id"
    " LEFT JOIN wrp_turbines ON wrp_turbines.id = wrp_works.turbine_id"
    " JOIN sites ON sites.id = wrp_projects.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("project", "project_code"),
    ("turbine", "turbine_code"),
    ("site", "site_code"),
    "kind",
    "contractor",
    "planned_start_on",
    "planned_end_on",
    "estimated_cents",
    entity.cents_field("estimated", "estimated_cents"),
    "actual_cents",
    entity.cents_field("actual", "actual_cents", optional=True),
    "status",
    "created_by",
    "completed_by",
    "completed_on",
    *entity.SPEC_TAIL,
)
work_row = entity.row_lookup(_SELECT, "wrp_works", "repowering work", "wrp_work_not_found")


def present_work(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    start = date.fromisoformat(str(row["planned_start_on"]))
    end = date.fromisoformat(str(row["planned_end_on"]))
    presented["planned_days"] = (end - start).days + 1
    actual = row["actual_cents"]
    presented["variance_cents"] = (
        None if actual is None else int(actual) - int(row["estimated_cents"])
    )
    presented["turbine_role"] = row["turbine_role"]
    presented["project_status"] = row["project_status"]
    return presented


get_work = entity.derived_presenter(work_row, present_work)
list_works = entity.presenting_lister(
    "list_works",
    _SELECT,
    _SPEC,
    "wrp_works.planned_start_on, wrp_works.code",
    (
        ("project_code", "wrp_projects.code", validate.optional_code),
        ("turbine_code", "wrp_turbines.code", validate.optional_code),
        ("kind", "wrp_works.kind", validate.choice_filter(WORK_KINDS, "kind")),
        ("status", "wrp_works.status", validate.choice_filter(WORK_STATUSES, "status")),
    ),
    get_work,
)


def _resolve_turbine(store: Store, project: Row, kind: str, turbine_code: str | None) -> Row | None:
    role = WORK_ROLES[kind]
    if kind in ("grid_outage", "restoration"):
        if turbine_code is not None:
            raise errors.ValidationError(
                f"a {kind} work acts on the project, not one turbine",
                code="wrp_work_turbine_forbidden",
            )
        return None
    if turbine_code is None:
        if kind == "cable":
            return None
        raise errors.ValidationError(
            f"a {kind} work must name its turbine", code="wrp_work_turbine_required"
        )
    turbine = turbines.turbine_row(store, turbine_code)
    if int(turbine["project_id"]) != int(project["id"]):
        raise errors.ValidationError(
            f"turbine {turbine_code} belongs to project"
            f" {turbine['project_code']}, not {project['code']}",
            code="wrp_work_turbine_project_mismatch",
        )
    if turbine["status"] == "void":
        raise errors.ConflictError(
            f"repowering turbine {turbine_code} is void", code="wrp_turbine_void"
        )
    if role is not None and turbine["role"] != role:
        raise errors.ValidationError(
            f"a {kind} work acts on a {role} turbine, not {turbine_code}",
            code="wrp_work_turbine_role_mismatch",
        )
    return turbine


def add_work(
    store: Store,
    actor: str,
    *,
    code: str,
    project_code: str,
    kind: str,
    contractor: str,
    planned_start_on: str,
    planned_end_on: str,
    estimated_cents: int,
    turbine_code: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, WORK_KINDS, "kind")
    contractor = validate.require_name(contractor, "contractor")
    starts = parse_day(planned_start_on, "planned_start_on").isoformat()
    ends = parse_day(planned_end_on, "planned_end_on").isoformat()
    if ends < starts:
        raise errors.ValidationError(
            "planned_end_on must not precede planned_start_on",
            code="wrp_work_window_inverted",
        )
    require_non_negative(estimated_cents, "estimated")
    note = validate.optional_text(note, "note")
    with store.transaction():
        project = projects.require_open_project(store, project_code)
        if starts < str(project["starts_on"]) or ends > str(project["target_cod_on"]):
            raise errors.ValidationError(
                f"work window {starts}..{ends} sits outside project"
                f" {project_code} {project['starts_on']}.."
                f"{project['target_cod_on']}; refused, not clamped",
                code="wrp_work_outside_project",
            )
        turbine = _resolve_turbine(store, project, kind, turbine_code)
        if turbine is not None:
            clash = store.fetch_one(
                "SELECT code FROM wrp_works WHERE turbine_id = ?"
                " AND status IN ('planned','in_progress')"
                " AND planned_start_on <= ? AND planned_end_on >= ?"
                " ORDER BY code LIMIT 1",
                (turbine["id"], ends, starts),
            )
            if clash is not None:
                raise errors.ConflictError(
                    f"turbine {turbine_code} already has open work"
                    f" {clash['code']} overlapping {starts}..{ends}",
                    code="wrp_work_overlap",
                )
            if kind in WORK_EVENTS:
                duplicate = store.fetch_one(
                    "SELECT code FROM wrp_works WHERE turbine_id = ?"
                    " AND kind = ? AND status IN ('planned','in_progress')"
                    " ORDER BY code LIMIT 1",
                    (turbine["id"], kind),
                )
                if duplicate is not None:
                    raise errors.ConflictError(
                        f"turbine {turbine_code} already has open {kind}"
                        f" work {duplicate['code']}",
                        code="wrp_work_duplicate",
                    )
        return entity.create_row(
            store,
            actor,
            table="wrp_works",
            label="repowering work",
            values={
                "code": code,
                "project_id": project["id"],
                "turbine_id": None if turbine is None else turbine["id"],
                "kind": kind,
                "contractor": contractor,
                "planned_start_on": starts,
                "planned_end_on": ends,
                "estimated_cents": estimated_cents,
                "actual_cents": None,
                "status": "planned",
                "completed_by": None,
                "completed_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="wrpwork.add",
            entity="wrp_work",
            detail=f"{kind} in {project_code} {starts}..{ends}",
            present_row=lambda s, c: get_work(s, c),
        )


def set_work_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    on: str | None = None,
    actual_cents: int | None = None,
) -> Payload:
    target = validate.require_choice(status, WORK_STATUSES, "status")
    day = day_or_today(on, "completed_on")
    if target == "completed":
        if actual_cents is None:
            raise errors.ValidationError(
                "completing a repowering work needs its actual cost",
                code="wrp_actual_cost_required",
            )
        require_non_negative(actual_cents, "actual")
    elif actual_cents is not None:
        raise errors.ValidationError(
            "actual cost is recorded on completion only",
            code="wrp_actual_cost_on_completion_only",
        )
    with store.transaction():
        row = work_row(store, code)
        entity.check_transition(
            "repowering work", code, str(row["status"]), target, WORK_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target in ("in_progress", "completed") and row["project_status"] != "in_progress":
            raise errors.ConflictError(
                f"wind repowering project {row['project_code']} is"
                f" {row['project_status']}; works execute in progress",
                code="wrp_project_not_in_progress",
            )
        if target == "completed":
            entity.second_person(
                row,
                "created_by",
                actor,
                "repowering work",
                code,
                "planned",
                "complete it",
            )
            if day < str(row["planned_start_on"]):
                raise errors.ValidationError(
                    f"completed_on {day} precedes planned start" f" {row['planned_start_on']}",
                    code="wrp_completed_before_start",
                )
            extra = {
                "actual_cents": actual_cents,
                "completed_by": actor,
                "completed_on": day,
            }
        entity.apply_status_change(
            store,
            actor,
            table="wrp_works",
            label="repowering work",
            row=row,
            target=target,
            transitions=WORK_TRANSITIONS,
            audit_action="wrpwork.status",
            entity="wrp_work",
            extra=extra,
        )
        event = WORK_EVENTS.get(str(row["kind"]))
        if target == "completed" and event is not None:
            turbine = turbines.turbine_row(store, str(row["turbine_code"]))
            turbines.apply_turbine_event(store, actor, turbine, event, day)
        return get_work(store, code)
