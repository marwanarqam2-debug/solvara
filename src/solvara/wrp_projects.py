"""Wind repowering projects: the swap envelope itself.

A project fixes what every turbine, work and assessment is
judged against: the site, the grid export cap the new layout
must fit under, baseline and target annual energy, the permit
reference, and the start and target commercial-operation dates.
Target energy must beat the baseline and may not promise more
than the export cap could carry in a full year. Approval is
second-person and needs a permit reference plus a layout that
already shows more new capacity than old; completion needs
every old turbine removed, every new turbine commissioned, no
open work and no unverified assessment. Capacity, count and
capacity-factor figures are derived from the turbine rows,
never typed. Distinct from the generic repowering ledger,
which re-rates existing assets and prices payback but knows
nothing of positions, geometry or permit limits.
"""

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp, require_positive

PROJECT_STATUSES = ("draft", "approved", "in_progress", "completed", "cancelled")
PROJECT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "cancelled"),
    "approved": ("in_progress", "cancelled"),
    "in_progress": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
OPEN_STATUSES = ("draft", "approved", "in_progress")
HOURS_PER_YEAR = 8760

_SELECT = (
    "SELECT wrp_projects.*, sites.code AS site_code,"
    " sites.status AS site_status FROM wrp_projects"
    " JOIN sites ON sites.id = wrp_projects.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "status",
    "grid_export_cap_w",
    entity.kw_field("grid_export_cap_kw", "grid_export_cap_w"),
    "baseline_annual_wh",
    entity.kwh_field("baseline_annual_kwh", "baseline_annual_wh"),
    "target_annual_wh",
    entity.kwh_field("target_annual_kwh", "target_annual_wh"),
    "permit_ref",
    "starts_on",
    "target_cod_on",
    "created_by",
    "approved_by",
    "approved_on",
    "completed_by",
    "completed_on",
    *entity.SPEC_TAIL,
)
project_row = entity.row_lookup(
    _SELECT, "wrp_projects", "wind repowering project", "wrp_project_not_found"
)


def layout_totals(store: Store, project_id: object) -> Row:
    """Old/new counts and capacity from live (non-void) turbines."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " COALESCE(SUM(role = 'old'), 0) AS old_turbines,"
            " COALESCE(SUM(role = 'new'), 0) AS new_turbines,"
            " COALESCE(SUM(CASE WHEN role = 'old' THEN rated_w END), 0)"
            "   AS old_capacity_w,"
            " COALESCE(SUM(CASE WHEN role = 'new' THEN rated_w END), 0)"
            "   AS new_capacity_w,"
            " COALESCE(SUM(role = 'old' AND status = 'removed'), 0)"
            "   AS removed_old,"
            " COALESCE(SUM(role = 'new' AND status = 'commissioned'), 0)"
            "   AS commissioned_new"
            " FROM wrp_turbines WHERE project_id = ? AND status <> 'void'",
            (project_id,),
        )
    )


def present_project(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    layout = layout_totals(store, row["id"])
    counts = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM wrp_works WHERE project_id = ?"
            "   AND status IN ('planned','in_progress')) AS open_works,"
            " (SELECT COUNT(*) FROM wrp_works WHERE project_id = ?"
            "   AND status = 'completed') AS completed_works,"
            " (SELECT COALESCE(SUM(estimated_cents), 0) FROM wrp_works"
            "   WHERE project_id = ? AND status <> 'cancelled')"
            "   AS works_estimated_cents,"
            " (SELECT COALESCE(SUM(actual_cents), 0) FROM wrp_works"
            "   WHERE project_id = ? AND status = 'completed')"
            "   AS works_actual_cents,"
            " (SELECT COUNT(*) FROM wrp_assessments WHERE project_id = ?"
            "   AND status = 'recorded') AS unverified_assessments,"
            " (SELECT COUNT(*) FROM wrp_assessments WHERE project_id = ?"
            "   AND status = 'verified' AND result = 'fail')"
            "   AS failed_assessments",
            (row["id"],) * 6,
        )
    )
    presented.update(
        entity.int_totals(
            layout,
            "old_turbines",
            "new_turbines",
            "old_capacity_w",
            "new_capacity_w",
            "removed_old",
            "commissioned_new",
        )
    )
    presented.update(
        entity.int_totals(
            counts,
            "open_works",
            "completed_works",
            "works_estimated_cents",
            "works_actual_cents",
            "unverified_assessments",
            "failed_assessments",
        )
    )
    old_w = int(layout["old_capacity_w"])
    new_w = int(layout["new_capacity_w"])
    cap_w = int(row["grid_export_cap_w"])
    presented["count_reduction"] = int(layout["old_turbines"]) - int(layout["new_turbines"])
    presented["capacity_uplift_bp"] = ratio_bp(new_w, old_w)
    presented["grid_headroom_w"] = cap_w - new_w
    presented["grid_claimed_bp"] = ratio_bp(new_w, cap_w)
    presented["energy_uplift_bp"] = ratio_bp(
        int(row["target_annual_wh"]), int(row["baseline_annual_wh"])
    )
    presented["baseline_cf_bp"] = ratio_bp(int(row["baseline_annual_wh"]), old_w * HOURS_PER_YEAR)
    presented["target_cf_bp"] = ratio_bp(int(row["target_annual_wh"]), new_w * HOURS_PER_YEAR)
    return presented


get_project = entity.derived_presenter(project_row, present_project)
list_projects = entity.presenting_lister(
    "list_projects",
    _SELECT,
    _SPEC,
    "wrp_projects.starts_on, wrp_projects.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "wrp_projects.status", validate.choice_filter(PROJECT_STATUSES, "status")),
    ),
    get_project,
)


def require_open_project(store: Store, code: str) -> Row:
    """Project row for a child record; closed projects take none."""
    row = project_row(store, code)
    if row["status"] not in OPEN_STATUSES:
        raise errors.ConflictError(
            f"wind repowering project {code} is {row['status']}",
            code="wrp_project_closed",
        )
    return row


def add_project(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    grid_export_cap_w: int,
    baseline_annual_wh: int,
    target_annual_wh: int,
    starts_on: str,
    target_cod_on: str,
    permit_ref: str = "",
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    require_positive(grid_export_cap_w, "grid_export_cap")
    require_positive(baseline_annual_wh, "baseline_annual")
    require_positive(target_annual_wh, "target_annual")
    if target_annual_wh <= baseline_annual_wh:
        raise errors.ValidationError(
            "target annual energy must beat the baseline it replaces",
            code="wrp_target_not_above_baseline",
        )
    if target_annual_wh > grid_export_cap_w * HOURS_PER_YEAR:
        raise errors.ValidationError(
            "target annual energy exceeds what the grid export cap" " could carry in a full year",
            code="wrp_target_above_grid_cap",
        )
    starts = parse_day(starts_on, "starts_on").isoformat()
    cod = parse_day(target_cod_on, "target_cod_on").isoformat()
    if cod <= starts:
        raise errors.ValidationError(
            "target_cod_on must fall after starts_on", code="wrp_cod_not_after_start"
        )
    permit_ref = validate.optional_text(permit_ref, "permit_ref", max_len=80)
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="wrp_projects",
            label="wind repowering project",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "status": "draft",
                "grid_export_cap_w": grid_export_cap_w,
                "baseline_annual_wh": baseline_annual_wh,
                "target_annual_wh": target_annual_wh,
                "permit_ref": permit_ref,
                "starts_on": starts,
                "target_cod_on": cod,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "completed_by": None,
                "completed_on": None,
                "note": note,
            },
            audit_action="wrpproj.add",
            entity="wrp_project",
            detail=f"{site_code} cap {grid_export_cap_w}W cod {cod}",
            present_row=lambda s, c: get_project(s, c),
        )


def _approval_guard(store: Store, row: Row) -> None:
    if not str(row["permit_ref"]).strip():
        raise errors.ConflictError(
            f"wind repowering project {row['code']} has no permit_ref",
            code="wrp_permit_ref_missing",
        )
    layout = layout_totals(store, row["id"])
    if not int(layout["old_turbines"]) or not int(layout["new_turbines"]):
        raise errors.ConflictError(
            f"wind repowering project {row['code']} needs old and new" " turbines before approval",
            code="wrp_layout_incomplete",
        )
    if int(layout["new_capacity_w"]) <= int(layout["old_capacity_w"]):
        raise errors.ConflictError(
            f"new capacity {layout['new_capacity_w']}W does not beat old"
            f" capacity {layout['old_capacity_w']}W",
            code="wrp_no_capacity_uplift",
        )


def _completion_guard(store: Store, row: Row) -> None:
    layout = layout_totals(store, row["id"])
    if int(layout["removed_old"]) < int(layout["old_turbines"]):
        raise errors.ConflictError(
            f"wind repowering project {row['code']} still has old" " turbines standing",
            code="wrp_old_turbines_standing",
        )
    if int(layout["commissioned_new"]) < int(layout["new_turbines"]):
        raise errors.ConflictError(
            f"wind repowering project {row['code']} still has new" " turbines uncommissioned",
            code="wrp_new_turbines_uncommissioned",
        )
    blockers = (
        (
            "SELECT code FROM wrp_works WHERE project_id = ?"
            " AND status IN ('planned','in_progress')"
            " ORDER BY code LIMIT 1",
            "open work",
            "wrp_works_open",
        ),
        (
            "SELECT code FROM wrp_assessments WHERE project_id = ?"
            " AND status = 'recorded' ORDER BY code LIMIT 1",
            "unverified assessment",
            "wrp_assessments_unverified",
        ),
    )
    for sql, label, error_code in blockers:
        found = store.fetch_one(sql, (row["id"],))
        if found is not None:
            raise errors.ConflictError(
                f"wind repowering project {row['code']} still has" f" {label} {found['code']}",
                code=error_code,
            )


def set_project_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, PROJECT_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = project_row(store, code)
        entity.check_transition(
            "wind repowering project", code, str(row["status"]), target, PROJECT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "approved":
            entity.second_person(
                row,
                "created_by",
                actor,
                "wind repowering project",
                code,
                "drafted",
                "approve it",
            )
            _approval_guard(store, row)
            extra = {"approved_by": actor, "approved_on": day}
        if target == "in_progress" and row["site_status"] == "decommissioned":
            raise errors.ConflictError(
                f"site {row['site_code']} is decommissioned", code="site_closed"
            )
        if target == "completed":
            entity.second_person(
                row,
                "created_by",
                actor,
                "wind repowering project",
                code,
                "drafted",
                "complete it",
            )
            if day < str(row["starts_on"]):
                raise errors.ValidationError(
                    f"completed_on {day} precedes starts_on {row['starts_on']}",
                    code="wrp_completed_before_start",
                )
            _completion_guard(store, row)
            extra = {"completed_by": actor, "completed_on": day}
        if target == "cancelled":
            live = store.fetch_one(
                "SELECT code FROM wrp_works WHERE project_id = ?"
                " AND status = 'in_progress' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if live is not None:
                raise errors.ConflictError(
                    f"wind repowering project {code} has work {live['code']}"
                    " in progress; cancel the work first",
                    code="wrp_works_in_progress",
                )
        entity.apply_status_change(
            store,
            actor,
            table="wrp_projects",
            label="wind repowering project",
            row=row,
            target=target,
            transitions=PROJECT_TRANSITIONS,
            audit_action="wrpproj.status",
            entity="wrp_project",
            extra=extra,
        )
        return get_project(store, code)
