"""Wind repowering projects: the swap envelope itself.

Split from ``wrp_projects`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``wrp_projects``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import ratio_bp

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
