"""Plant decommissioning and site-restoration programs.

Asset-level plans (``decommissioning.py``) retire one asset; a
restoration program is the plant-level obligation that remains:
dismantle what is left, manifest the waste, restore the land to a
declared target use, and prove it with surveys. A program may be
planned while the site still operates and may also be opened for an
already-decommissioned site, because restoration usually starts
exactly then. Activation needs real work on file and financial
assurance covering the budget through the planned end; completion
is second-person and needs every task closed, no waste in transit,
a verified passing final survey, and every asset at the site
decommissioned, so a program can never paper over a live plant.
"""

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day, today_iso
from solvara.units import ratio_bp, require_non_negative, require_positive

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
    presented["recycling_bp"] = ratio_bp(
        int(totals["recycled_grams"]), int(totals["waste_grams"])
    )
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


def require_active_program(store: Store, row: Row, action: str) -> None:
    """Physical work (starting tasks, shipping waste) needs active."""
    if row["status"] != "active":
        raise errors.ConflictError(
            f"restoration program {row['code']} is {row['status']};"
            f" {action} needs an active program",
            code="decom_program_not_active",
        )


def add_program(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    target_land_use: str,
    planned_start_on: str,
    planned_end_on: str,
    area_m2: int,
    budget_cents: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    target_land_use = validate.require_choice(target_land_use, TARGET_LAND_USES, "target_land_use")
    start = parse_day(planned_start_on, "planned_start_on").isoformat()
    end = parse_day(planned_end_on, "planned_end_on").isoformat()
    if end <= start:
        raise errors.ValidationError(
            "planned_end_on must fall after planned_start_on", code="decom_window_invalid"
        )
    require_positive(area_m2, "area_m2")
    require_non_negative(budget_cents, "budget")
    note = validate.optional_text(note, "note")
    with store.transaction():
        # Deliberately not require_open_site: restoration is planned
        # before closure and executed after it.
        site = sites.get_site_row(store, site_code)
        clash = store.fetch_one(
            "SELECT code FROM decom_programs WHERE site_id = ?"
            " AND status IN ('draft','active','suspended') LIMIT 1",
            (site["id"],),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"site {site_code} already has open restoration"
                f" program {clash['code']}",
                code="decom_program_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="decom_programs",
            label="restoration program",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "target_land_use": target_land_use,
                "status": "draft",
                "planned_start_on": start,
                "planned_end_on": end,
                "area_m2": area_m2,
                "budget_cents": budget_cents,
                "created_by": actor,
                "note": note,
            },
            audit_action="decomprog.add",
            entity="decom_program",
            detail=f"{site_code} -> {target_land_use} by {end}",
            present_row=lambda s, c: get_program(s, c),
        )


def _activation_guard(store: Store, row: Row) -> None:
    task = store.fetch_one(
        "SELECT code FROM decom_tasks WHERE program_id = ?"
        " AND status != 'cancelled' LIMIT 1",
        (row["id"],),
    )
    if task is None:
        raise errors.ConflictError(
            f"restoration program {row['code']} has no tasks on file",
            code="decom_tasks_missing",
        )
    covered = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(amount_cents), 0) AS cents FROM decom_bonds"
            " WHERE program_id = ? AND status = 'active'"
            " AND expires_on >= ?",
            (row["id"], row["planned_end_on"]),
        )
    )
    if int(covered["cents"]) < int(row["budget_cents"]):
        raise errors.ConflictError(
            f"restoration program {row['code']} needs active assurance"
            f" covering its budget through {row['planned_end_on']};"
            f" {covered['cents']} of {row['budget_cents']} cents covered",
            code="decom_assurance_short",
        )


def _completion_guard(store: Store, actor: str, row: Row, on: str) -> None:
    entity.require_second_person(
        row["created_by"],
        actor,
        "the person who created the restoration program cannot complete it",
    )
    if on < str(row["planned_start_on"]):
        raise errors.ValidationError(
            "completion date precedes planned_start_on", code="decom_completed_before_start"
        )
    blockers = (
        (
            "SELECT code FROM decom_tasks WHERE program_id = ?"
            " AND status IN ('planned','in_progress','blocked')"
            " ORDER BY code LIMIT 1",
            "decom_tasks_open",
            "still has open task",
        ),
        (
            "SELECT code FROM decom_waste_manifests WHERE program_id = ?"
            " AND status IN ('planned','shipped','rejected')"
            " ORDER BY code LIMIT 1",
            "decom_waste_open",
            "still has unsettled waste manifest",
        ),
        (
            "SELECT code FROM assets WHERE site_id = ?"
            " AND status != 'decommissioned' ORDER BY code LIMIT 1",
            "decom_assets_live",
            "site still has live asset",
        ),
    )
    for sql, error_code, label in blockers:
        key = row["site_id"] if "assets" in sql else row["id"]
        found = store.fetch_one(sql, (key,))
        if found is not None:
            raise errors.ConflictError(
                f"restoration program {row['code']} {label} {found['code']}",
                code=error_code,
            )
    done = store.fetch_one(
        "SELECT code FROM decom_tasks WHERE program_id = ?"
        " AND status = 'completed' LIMIT 1",
        (row["id"],),
    )
    if done is None:
        raise errors.ConflictError(
            f"restoration program {row['code']} has no completed task",
            code="decom_tasks_missing",
        )
    final = store.fetch_one(
        "SELECT code FROM decom_surveys WHERE program_id = ?"
        " AND kind = 'final' AND status = 'verified'"
        " AND score_bp >= threshold_bp LIMIT 1",
        (row["id"],),
    )
    if final is None:
        raise errors.ConflictError(
            f"restoration program {row['code']} has no verified"
            " passing final survey",
            code="decom_final_survey_missing",
        )


def set_program_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, PROGRAM_STATUSES, "status")
    completed_on = day_or_today(on, "on") if target == "completed" else None
    if on is not None and target != "completed":
        parse_day(on, "on")

    def guard(row: Row) -> None:
        if target == "active":
            _activation_guard(store, row)
        elif target == "completed":
            _completion_guard(store, actor, row, str(completed_on))
        elif target == "cancelled":
            shipped = store.fetch_one(
                "SELECT code FROM decom_waste_manifests"
                " WHERE program_id = ? AND status = 'shipped' LIMIT 1",
                (row["id"],),
            )
            if shipped is not None:
                raise errors.ConflictError(
                    f"restoration program {code} has waste in transit"
                    f" on manifest {shipped['code']}",
                    code="decom_waste_open",
                )

    extra: dict[str, object] = {}
    if target == "completed":
        extra = {"completed_by": actor, "completed_on": completed_on}
    with store.transaction():
        row = program_row(store, code)
        entity.apply_status_change(
            store,
            actor,
            table="decom_programs",
            label="restoration program",
            row=row,
            target=target,
            transitions=PROGRAM_TRANSITIONS,
            audit_action="decomprog.status",
            entity="decom_program",
            guard=lambda: guard(row),
            extra=extra,
        )
        return get_program(store, code)
