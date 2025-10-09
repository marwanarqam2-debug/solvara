"""Repowering report: layout uplift, works and consent state.

One batched scan over projects with their live turbine layout,
open and overdue works, and assessment state as of the report
date. Capacity and count come from the same live turbine rows
the project register derives from, so the report can never
flatter a layout the register would not. An approved or
in-progress project is a concern (exit 1 through the CLI) when
its new capacity does not beat the old, its turbine count does
not fall, a work is overdue, an assessment is unverified or
verified failed, an in-progress project has no verified noise
assessment, or its target commercial-operation date has passed
uncompleted. Draft, completed and cancelled projects report
without concerns; they are not being built.
"""

from __future__ import annotations

from solvara import entity, sites
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import date_or_today
from solvara.units import ratio_bp


def project_report(store: Store, site_code: str | None = None, as_of: str | None = None) -> Payload:
    sites.require_site_filter(store, site_code)
    day = date_or_today(as_of, "as_of")
    as_of_text = day.isoformat()
    rows = store.fetch_all(
        "SELECT wrp_projects.code, wrp_projects.status,"
        " wrp_projects.grid_export_cap_w, wrp_projects.baseline_annual_wh,"
        " wrp_projects.target_annual_wh, wrp_projects.starts_on,"
        " wrp_projects.target_cod_on, sites.code AS site_code,"
        " (SELECT COUNT(*) FROM wrp_turbines WHERE project_id = wrp_projects.id"
        "   AND role = 'old' AND status <> 'void') AS old_turbines,"
        " (SELECT COUNT(*) FROM wrp_turbines WHERE project_id = wrp_projects.id"
        "   AND role = 'new' AND status <> 'void') AS new_turbines,"
        " (SELECT COALESCE(SUM(rated_w), 0) FROM wrp_turbines"
        "   WHERE project_id = wrp_projects.id AND role = 'old'"
        "   AND status <> 'void') AS old_capacity_w,"
        " (SELECT COALESCE(SUM(rated_w), 0) FROM wrp_turbines"
        "   WHERE project_id = wrp_projects.id AND role = 'new'"
        "   AND status <> 'void') AS new_capacity_w,"
        " (SELECT COUNT(*) FROM wrp_turbines WHERE project_id = wrp_projects.id"
        "   AND role = 'old' AND status = 'removed') AS removed_old,"
        " (SELECT COUNT(*) FROM wrp_turbines WHERE project_id = wrp_projects.id"
        "   AND role = 'new' AND status = 'commissioned') AS commissioned_new,"
        " (SELECT COUNT(*) FROM wrp_works WHERE project_id = wrp_projects.id"
        "   AND status IN ('planned','in_progress')) AS open_works,"
        " (SELECT COUNT(*) FROM wrp_works WHERE project_id = wrp_projects.id"
        "   AND status IN ('planned','in_progress')"
        "   AND planned_end_on < ?) AS overdue_works,"
        " (SELECT COUNT(*) FROM wrp_assessments"
        "   WHERE project_id = wrp_projects.id AND status = 'recorded')"
        "   AS unverified_assessments,"
        " (SELECT COUNT(*) FROM wrp_assessments"
        "   WHERE project_id = wrp_projects.id AND status = 'verified'"
        "   AND result = 'fail') AS failed_assessments,"
        " (SELECT COUNT(*) FROM wrp_assessments"
        "   WHERE project_id = wrp_projects.id AND status = 'verified'"
        "   AND kind = 'noise' AND assessed_on <= ?) AS verified_noise"
        " FROM wrp_projects"
        " JOIN sites ON sites.id = wrp_projects.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " ORDER BY wrp_projects.code",
        (as_of_text, as_of_text, site_code, site_code),
    )
    project_rows: list[Payload] = []
    for row in rows:
        status = str(row["status"])
        building = status in ("approved", "in_progress")
        old_w = int(row["old_capacity_w"])
        new_w = int(row["new_capacity_w"])
        no_uplift = building and new_w <= old_w
        count_not_reduced = (
            building
            and int(row["old_turbines"]) > 0
            and int(row["new_turbines"]) >= int(row["old_turbines"])
        )
        overdue = building and int(row["overdue_works"]) > 0
        unverified = building and int(row["unverified_assessments"]) > 0
        failed = building and int(row["failed_assessments"]) > 0
        no_noise = status == "in_progress" and not int(row["verified_noise"])
        cod_passed = status == "in_progress" and str(row["target_cod_on"]) < as_of_text
        concern = bool(
            no_uplift
            or count_not_reduced
            or overdue
            or unverified
            or failed
            or no_noise
            or cod_passed
        )
        project_rows.append(
            {
                "project": row["code"],
                "site": row["site_code"],
                "status": status,
                "starts_on": row["starts_on"],
                "target_cod_on": row["target_cod_on"],
                "old_turbines": int(row["old_turbines"]),
                "new_turbines": int(row["new_turbines"]),
                "count_reduction": int(row["old_turbines"]) - int(row["new_turbines"]),
                "old_capacity_w": old_w,
                "new_capacity_w": new_w,
                "capacity_uplift_bp": ratio_bp(new_w, old_w),
                "grid_export_cap_w": int(row["grid_export_cap_w"]),
                "grid_headroom_w": int(row["grid_export_cap_w"]) - new_w,
                "energy_uplift_bp": ratio_bp(
                    int(row["target_annual_wh"]), int(row["baseline_annual_wh"])
                ),
                "removed_old": int(row["removed_old"]),
                "commissioned_new": int(row["commissioned_new"]),
                "open_works": int(row["open_works"]),
                "overdue_works": int(row["overdue_works"]),
                "unverified_assessments": int(row["unverified_assessments"]),
                "failed_assessments": int(row["failed_assessments"]),
                "verified_noise": int(row["verified_noise"]),
                "no_capacity_uplift": no_uplift,
                "count_not_reduced": count_not_reduced,
                "overdue_work": overdue,
                "unverified_assessment": unverified,
                "failed_assessment": failed,
                "no_verified_noise": no_noise,
                "cod_passed": cod_passed,
                "concern": concern,
            }
        )
    return {
        "as_of": as_of_text,
        "site": site_code,
        "project_count": len(project_rows),
        "building_count": entity.count_where(project_rows, "status", "in_progress")
        + entity.count_where(project_rows, "status", "approved"),
        "concern_count": entity.count_flag(project_rows, "concern"),
        "old_capacity_w": entity.total_of(project_rows, "old_capacity_w"),
        "new_capacity_w": entity.total_of(project_rows, "new_capacity_w"),
        "removed_old": entity.total_of(project_rows, "removed_old"),
        "commissioned_new": entity.total_of(project_rows, "commissioned_new"),
        "open_works": entity.total_of(project_rows, "open_works"),
        "overdue_works": entity.total_of(project_rows, "overdue_works"),
        "has_wrp_concern": any(bool(r["concern"]) for r in project_rows),
        "projects": project_rows,
    }
