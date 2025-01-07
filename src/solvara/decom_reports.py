"""Decommissioning portfolio report: obligations still owed.

One batched scan over programs with their task, waste, bond and
survey aggregates as of a date. The report is a concern (exit 1
through the CLI) when an open program is past its planned end, has
overdue tasks, is under-assured against its budget, holds waste
shipped more than thirty days ago, or carries a verified failing
survey — the states where restoration is drifting from the promise
the bond was posted against.
"""

from __future__ import annotations

from datetime import timedelta

from solvara import entity, sites
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import date_or_today
from solvara.units import ratio_bp

_OPEN = ("draft", "active", "suspended")


def portfolio_report(
    store: Store, site_code: str | None = None, as_of: str | None = None
) -> Payload:
    sites.require_site_filter(store, site_code)
    day = date_or_today(as_of, "as_of")
    stale_before = (day - timedelta(days=30)).isoformat()
    rows = store.fetch_all(
        "SELECT decom_programs.code, decom_programs.status,"
        " decom_programs.target_land_use, decom_programs.planned_end_on,"
        " decom_programs.budget_cents, sites.code AS site_code,"
        " (SELECT COUNT(*) FROM decom_tasks"
        "   WHERE program_id = decom_programs.id"
        "   AND status IN ('planned','in_progress','blocked')"
        "   AND due_on < ?) AS overdue_tasks,"
        " (SELECT COALESCE(SUM(actual_cents), 0) FROM decom_tasks"
        "   WHERE program_id = decom_programs.id"
        "   AND status = 'completed') AS actual_cents,"
        " (SELECT COALESCE(SUM(amount_cents), 0) FROM decom_bonds"
        "   WHERE program_id = decom_programs.id"
        "   AND status = 'active' AND expires_on >= ?)"
        "   AS active_bond_cents,"
        " (SELECT COUNT(*) FROM decom_waste_manifests"
        "   WHERE program_id = decom_programs.id"
        "   AND status = 'shipped' AND shipped_on < ?)"
        "   AS stale_manifests,"
        " (SELECT COALESCE(SUM(mass_grams), 0)"
        "   FROM decom_waste_manifests"
        "   WHERE program_id = decom_programs.id"
        "   AND status IN ('received','closed')) AS waste_grams,"
        " (SELECT COALESCE(SUM(recycled_grams), 0)"
        "   FROM decom_waste_manifests"
        "   WHERE program_id = decom_programs.id"
        "   AND status IN ('received','closed')) AS recycled_grams,"
        " (SELECT COUNT(*) FROM decom_surveys"
        "   WHERE program_id = decom_programs.id"
        "   AND status = 'verified'"
        "   AND score_bp < threshold_bp) AS failed_surveys"
        " FROM decom_programs"
        " JOIN sites ON sites.id = decom_programs.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " ORDER BY decom_programs.planned_end_on, decom_programs.code",
        (day.isoformat(), day.isoformat(), stale_before, site_code, site_code),
    )
    programs: list[Payload] = []
    for row in rows:
        open_program = str(row["status"]) in _OPEN
        under_assured = open_program and int(row["active_bond_cents"]) < int(row["budget_cents"])
        past_end = open_program and str(row["planned_end_on"]) < day.isoformat()
        concern = bool(
            open_program
            and (
                past_end
                or under_assured
                or int(row["overdue_tasks"])
                or int(row["stale_manifests"])
                or int(row["failed_surveys"])
            )
        )
        programs.append(
            {
                "program": row["code"],
                "site": row["site_code"],
                "status": row["status"],
                "target_land_use": row["target_land_use"],
                "planned_end_on": row["planned_end_on"],
                "budget_cents": int(row["budget_cents"]),
                "actual_cents": int(row["actual_cents"]),
                "active_bond_cents": int(row["active_bond_cents"]),
                "bond_coverage_bp": ratio_bp(
                    int(row["active_bond_cents"]), int(row["budget_cents"])
                ),
                "overdue_tasks": int(row["overdue_tasks"]),
                "stale_manifests": int(row["stale_manifests"]),
                "failed_surveys": int(row["failed_surveys"]),
                "waste_grams": int(row["waste_grams"]),
                "recycled_grams": int(row["recycled_grams"]),
                "past_planned_end": past_end,
                "under_assured": under_assured,
                "concern": concern,
            }
        )
    waste = entity.total_of(programs, "waste_grams")
    recycled = entity.total_of(programs, "recycled_grams")
    return {
        "as_of": day.isoformat(),
        "site": site_code,
        "program_count": len(programs),
        "open_count": sum(1 for p in programs if p["status"] in _OPEN),
        "completed_count": entity.count_where(programs, "status", "completed"),
        "concern_count": entity.count_flag(programs, "concern"),
        "overdue_task_count": entity.total_of(programs, "overdue_tasks"),
        "budget_cents": entity.total_of(programs, "budget_cents"),
        "actual_cents": entity.total_of(programs, "actual_cents"),
        "active_bond_cents": entity.total_of(programs, "active_bond_cents"),
        "waste_grams": waste,
        "recycled_grams": recycled,
        "recycling_bp": ratio_bp(recycled, waste),
        "has_decom_concern": any(bool(p["concern"]) for p in programs),
        "programs": programs,
    }
