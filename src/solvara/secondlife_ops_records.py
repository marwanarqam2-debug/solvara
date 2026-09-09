"""Repurposing lines and second-life batches.

Split from ``secondlife_ops`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``secondlife_ops``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, sites, validate
from solvara.entity_decisions import retirement_guard
from solvara.entity_lifecycle import PLANNED_ACTIVE_LIFECYCLE
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import require_positive

PROCESSES = ("disassembly", "testing", "reassembly", "full")
LINE_STATUSES = entity.PLANNED_STATUSES
LINE_TRANSITIONS = PLANNED_ACTIVE_LIFECYCLE
MIN_GRADES = ("A", "B", "C", "D")
APPLICATIONS = (
    "stationary_storage",
    "backup_power",
    "microgrid",
    "ev_charging_buffer",
    "telecom",
)
BATCH_STATUSES = ("planned", "in_progress", "completed", "certified", "cancelled")
BATCH_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("in_progress", "cancelled"),
    "in_progress": ("completed", "cancelled"),
    "completed": ("certified", "cancelled"),
    "certified": (),
    "cancelled": (),
}

_LINE_SELECT = (
    "SELECT sl_lines.*, sites.code AS site_code,"
    " sites.status AS site_status FROM sl_lines"
    " JOIN sites ON sites.id = sl_lines.site_id"
)
_LINE_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "process",
    "daily_capacity_modules",
    "min_grade",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
line_row = entity.row_lookup(_LINE_SELECT, "sl_lines", "repurposing line")
require_active_line = entity.status_guard(
    line_row,
    "repurposing line",
    forbidden={"retired": ("line_retired", "is retired")},
    required=("active", "line_not_active", "; batches need an active line"),
)


def present_line(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _LINE_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM sl_batches WHERE line_id = ?"
            "   AND status IN ('planned','in_progress')) AS open_batches,"
            " (SELECT COUNT(*) FROM sl_batches WHERE line_id = ?"
            "   AND status = 'certified') AS certified,"
            " (SELECT COUNT(*) FROM sl_batch_modules bm"
            "   JOIN sl_batches b ON b.id = bm.batch_id"
            "   WHERE b.line_id = ? AND b.status != 'cancelled') AS modules",
            (row["id"],) * 3,
        )
    )
    presented["open_batch_count"] = int(totals["open_batches"])
    presented["certified_batch_count"] = int(totals["certified"])
    presented["allocated_module_count"] = int(totals["modules"])
    return presented


get_line = entity.derived_presenter(line_row, present_line)
list_lines = entity.presenting_lister(
    "list_lines",
    _LINE_SELECT,
    _LINE_SPEC,
    "sl_lines.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "sl_lines.status", validate.choice_filter(LINE_STATUSES, "status")),
        ("process", "sl_lines.process", validate.choice_filter(PROCESSES, "process")),
    ),
    get_line,
)


def add_line(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    process: str,
    daily_capacity_modules: int,
    min_grade: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    process = validate.require_choice(process, PROCESSES, "process")
    require_positive(daily_capacity_modules, "daily_capacity")
    min_grade = validate.require_choice(min_grade, MIN_GRADES, "min_grade")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="sl_lines",
            label="repurposing line",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "process": process,
                "daily_capacity_modules": daily_capacity_modules,
                "min_grade": min_grade,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="slline.add",
            entity="sl_line",
            detail=f"{process} line at {site_code}, min grade {min_grade}",
            present_row=lambda s, c: get_line(s, c),
        )


_line_guard = retirement_guard(
    parent_status_column="site_status",
    parent_code_column="site_code",
    parent_label="site",
    parent_terminal_status="decommissioned",
    parent_error_code="site_closed",
    blocker_sql=(
        "SELECT code FROM sl_batches WHERE line_id = ?"
        " AND status IN ('planned','in_progress','completed')"
        " ORDER BY code LIMIT 1"
    ),
    blocker_message="repurposing line {code} still has open batch {blocker}",
    blocker_error_code="line_batches_open",
)


set_line_status = entity.status_setter(
    LINE_STATUSES,
    table="sl_lines",
    label="repurposing line",
    lookup=line_row,
    transitions=LINE_TRANSITIONS,
    audit_action="slline.status",
    entity="sl_line",
    get_one=get_line,
    guard_factory=_line_guard,
)

_BATCH_SELECT = (
    "SELECT sl_batches.*, sl_lines.code AS line_code,"
    " sl_lines.status AS line_status, sl_lines.min_grade AS line_min_grade"
    " FROM sl_batches JOIN sl_lines ON sl_lines.id = sl_batches.line_id"
)
_BATCH_SPEC: entity.Spec = (
    "code",
    ("line", "line_code"),
    "name",
    "application",
    "target_capacity_wh",
    entity.kwh_field("target_capacity_kwh", "target_capacity_wh"),
    "min_soh_bp",
    entity.bp_field("min_soh_percent", "min_soh_bp"),
    "status",
    "created_by",
    "certified_by",
    "certified_on",
    *entity.SPEC_TAIL,
)
batch_row = entity.row_lookup(_BATCH_SELECT, "sl_batches", "second-life batch")


def batch_totals(store: Store, batch_id: object) -> Row:
    return entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS modules,"
            " COALESCE(SUM(m.usable_wh), 0) AS usable_wh,"
            " COALESCE(SUM(m.nominal_wh), 0) AS nominal_wh"
            " FROM sl_batch_modules bm JOIN sl_modules m ON m.id = bm.module_id"
            " WHERE bm.batch_id = ?",
            (batch_id,),
        )
    )
