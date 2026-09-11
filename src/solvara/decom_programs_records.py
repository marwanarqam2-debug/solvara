"""Plant decommissioning and site-restoration programs.

Split from ``decom_programs`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``decom_programs``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import today_iso
from solvara.units import ratio_bp

TARGET_LAND_USES = (
    "agriculture",
    "grazing",
    "habitat",
    "wetland",
    "solar_repower",
    "industrial",
    "other",
)
PROGRAM_STATUSES = ("draft", "active", "suspended", "completed", "cancelled")
PROGRAM_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "cancelled"),
    "active": ("suspended", "completed", "cancelled"),
    "suspended": ("active", "cancelled"),
    "completed": (),
    "cancelled": (),
}
# Programs still holding the site's restoration obligation.
OPEN_STATUSES = ("draft", "active", "suspended")

_SELECT = (
    "SELECT decom_programs.*, sites.code AS site_code,"
    " sites.status AS site_status FROM decom_programs"
    " JOIN sites ON sites.id = decom_programs.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "site_status",
    "name",
    "target_land_use",
    "status",
    "planned_start_on",
    "planned_end_on",
    "area_m2",
    "budget_cents",
    entity.cents_field("budget_usd", "budget_cents"),
    "created_by",
    "completed_by",
    "completed_on",
    *entity.SPEC_TAIL,
)
program_row = entity.row_lookup(
    _SELECT, "decom_programs", "restoration program", "decom_program_not_found"
)


def present_program(store: Store, row: Row) -> Payload:
    """Program with derived task, waste, bond and survey totals."""
    presented = entity.present(row, _SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM decom_tasks WHERE program_id = ?"
            "   AND status != 'cancelled') AS tasks_total,"
            " (SELECT COUNT(*) FROM decom_tasks WHERE program_id = ?"
            "   AND status = 'completed') AS tasks_completed,"
            " (SELECT COUNT(*) FROM decom_tasks WHERE program_id = ?"
            "   AND status IN ('planned','in_progress','blocked')"
            "   AND due_on < ?) AS tasks_overdue,"
            " (SELECT COALESCE(SUM(actual_cents), 0) FROM decom_tasks"
            "   WHERE program_id = ? AND status = 'completed')"
            "   AS actual_cents,"
            " (SELECT COALESCE(SUM(mass_grams), 0)"
            "   FROM decom_waste_manifests WHERE program_id = ?"
            "   AND status IN ('received','closed')) AS waste_grams,"
            " (SELECT COALESCE(SUM(recycled_grams), 0)"
            "   FROM decom_waste_manifests WHERE program_id = ?"
            "   AND status IN ('received','closed')) AS recycled_grams,"
            " (SELECT COALESCE(SUM(amount_cents), 0) FROM decom_bonds"
            "   WHERE program_id = ? AND status = 'active'"
            "   AND expires_on >= ?) AS active_bond_cents,"
            " (SELECT COUNT(*) FROM decom_surveys WHERE program_id = ?"
            "   AND status = 'verified'"
            "   AND score_bp >= threshold_bp) AS surveys_passed,"
            " (SELECT COUNT(*) FROM assets WHERE site_id = ?"
            "   AND status != 'decommissioned') AS live_assets",
            (
                row["id"],
                row["id"],
                row["id"],
                today_iso(),
                row["id"],
                row["id"],
                row["id"],
                row["id"],
                today_iso(),
                row["id"],
                row["site_id"],
            ),
        )
    )
    presented.update(
        entity.int_totals(
            totals,
            "tasks_total",
            "tasks_completed",
            "tasks_overdue",
            "actual_cents",
            "waste_grams",
            "recycled_grams",
            "active_bond_cents",
            "surveys_passed",
            "live_assets",
        )
    )
    presented["bond_coverage_bp"] = ratio_bp(
        int(totals["active_bond_cents"]), int(row["budget_cents"])
    )
    presented["recycling_bp"] = ratio_bp(int(totals["recycled_grams"]), int(totals["waste_grams"]))
    presented["budget_remaining_cents"] = int(row["budget_cents"]) - int(totals["actual_cents"])
    return presented


get_program = entity.derived_presenter(program_row, present_program)
list_programs = entity.presenting_lister(
    "list_programs",
    _SELECT,
    _SPEC,
    "decom_programs.planned_end_on, decom_programs.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "decom_programs.status", validate.choice_filter(PROGRAM_STATUSES, "status")),
        (
            "target_land_use",
            "decom_programs.target_land_use",
            validate.choice_filter(TARGET_LAND_USES, "target_land_use"),
        ),
    ),
    get_program,
)


def require_program(store: Store, code: str, *, allow_completed: bool = False) -> Row:
    """Program row for child records; closed programs take no new work.

    Surveys pass ``allow_completed`` because post-restoration
    monitoring continues after completion; nothing may be added to
    a cancelled program.
    """
    row = program_row(store, code)
    if row["status"] == "cancelled" or (row["status"] == "completed" and not allow_completed):
        raise errors.ConflictError(
            f"restoration program {code} is {row['status']}",
            code="decom_program_closed",
        )
    return row
