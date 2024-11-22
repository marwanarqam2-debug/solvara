"""Repurposing lines and second-life batches.

A line declares the process it runs, its daily module capacity and
the worst pack grade it accepts. A batch on a line promises a
target capacity for one application at a minimum module state of
health; modules allocate only when passed with verified usable
capacity, from packs graded at or above the line minimum, and the
batch completes only when allocated usable watt-hours reach the
target exactly as recorded — never by rounding a shortfall up.
Certification is second-person. Cancelling a batch releases its
modules back to passed in the same transaction.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, sites, validate
from solvara.entity_decisions import (
    status_guard,
    status_setter,
)
from solvara.entity_lifecycle import (
    PLANNED_ACTIVE_LIFECYCLE,
    apply_status_change,
    check_transition,
    second_person,
)
from solvara.entity_present import (
    Spec,
    bp_field,
    derived_presenter,
    kwh_field,
    present,
)
from solvara.render import Payload
from solvara.secondlife_packs import (
    grade_rank,
    latest_verified_grade,
    module_row,
    open_critical_incident,
)
from solvara.store import Row, Store
from solvara.timeutil import day_or_today
from solvara.units import format_kwh, ratio_bp, require_bp, require_positive

PROCESSES = ("disassembly", "testing", "reassembly", "full")
LINE_STATUSES = ("planned", "active", "maintenance", "retired")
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
_LINE_SPEC: Spec = (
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
require_active_line = status_guard(
    line_row,
    "repurposing line",
    forbidden={"retired": ("line_retired", "is retired")},
    required=("active", "line_not_active", "; batches need an active line"),
)


def present_line(store: Store, row: Row) -> Payload:
    presented = present(row, _LINE_SPEC)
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


get_line = derived_presenter(line_row, present_line)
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


def _line_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and row["site_status"] == "decommissioned":
            raise errors.ConflictError(
                f"site {row['site_code']} is decommissioned", code="site_closed"
            )
        if target == "retired":
            found = store.fetch_one(
                "SELECT code FROM sl_batches WHERE line_id = ?"
                " AND status IN ('planned','in_progress','completed')"
                " ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if found is not None:
                raise errors.ConflictError(
                    f"repurposing line {code} still has open batch {found['code']}",
                    code="line_batches_open",
                )

    return guard


set_line_status = status_setter(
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
_BATCH_SPEC: Spec = (
    "code",
    ("line", "line_code"),
    "name",
    "application",
    "target_capacity_wh",
    kwh_field("target_capacity_kwh", "target_capacity_wh"),
    "min_soh_bp",
    bp_field("min_soh_percent", "min_soh_bp"),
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


def present_batch(store: Store, row: Row) -> Payload:
    presented = present(row, _BATCH_SPEC)
    totals = batch_totals(store, row["id"])
    usable = int(totals["usable_wh"])
    presented["module_count"] = int(totals["modules"])
    presented["usable_capacity_wh"] = usable
    presented["usable_capacity_kwh"] = format_kwh(usable)
    presented["nominal_capacity_wh"] = int(totals["nominal_wh"])
    presented["target_met"] = usable >= int(row["target_capacity_wh"])
    presented["fill_bp"] = ratio_bp(usable, int(row["target_capacity_wh"]))
    presented["modules"] = [
        str(r["code"])
        for r in store.fetch_all(
            "SELECT m.code FROM sl_batch_modules bm"
            " JOIN sl_modules m ON m.id = bm.module_id"
            " WHERE bm.batch_id = ? ORDER BY m.code",
            (row["id"],),
        )
    ]
    return presented


get_batch = derived_presenter(batch_row, present_batch)
list_batches = entity.presenting_lister(
    "list_batches",
    _BATCH_SELECT,
    _BATCH_SPEC,
    "sl_batches.code",
    (
        ("line_code", "sl_lines.code", validate.optional_code),
        ("status", "sl_batches.status", validate.choice_filter(BATCH_STATUSES, "status")),
        (
            "application",
            "sl_batches.application",
            validate.choice_filter(APPLICATIONS, "application"),
        ),
    ),
    get_batch,
)


def add_batch(
    store: Store,
    actor: str,
    *,
    code: str,
    line_code: str,
    name: str,
    application: str,
    target_capacity_wh: int,
    min_soh_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    application = validate.require_choice(application, APPLICATIONS, "application")
    require_positive(target_capacity_wh, "target_capacity")
    require_bp(min_soh_bp, "min_soh", code="min_soh_out_of_range", positive=True)
    note = validate.optional_text(note, "note")
    with store.transaction():
        line = require_active_line(store, line_code)
        return entity.create_row(
            store,
            actor,
            table="sl_batches",
            label="second-life batch",
            values={
                "code": code,
                "line_id": line["id"],
                "name": name,
                "application": application,
                "target_capacity_wh": target_capacity_wh,
                "min_soh_bp": min_soh_bp,
                "status": "planned",
                "created_by": actor,
                "certified_by": None,
                "certified_on": None,
                "note": note,
            },
            audit_action="slbatch.add",
            entity="sl_batch",
            detail=f"{application} batch on {line_code}",
            present_row=lambda s, c: get_batch(s, c),
        )


def allocate_module(
    store: Store,
    actor: str,
    *,
    code: str,
    module_code: str,
    allocated_on: str | None = None,
) -> Payload:
    """Allocate one passed module to an open batch, exactly once."""
    day = day_or_today(allocated_on, "allocated_on")
    with store.transaction():
        batch = batch_row(store, code)
        if batch["status"] not in ("planned", "in_progress"):
            raise errors.ConflictError(
                f"second-life batch {code} is {batch['status']}; allocation is closed",
                code="batch_allocation_closed",
            )
        module = module_row(store, module_code)
        if module["status"] != "passed" or int(module["usable_wh"]) <= 0:
            raise errors.ConflictError(
                f"battery module {module_code} is {module['status']}"
                " without verified usable capacity",
                code="module_not_passed",
            )
        soh = ratio_bp(int(module["usable_wh"]), int(module["nominal_wh"])) or 0
        if soh < int(batch["min_soh_bp"]):
            raise errors.ConflictError(
                f"battery module {module_code} SoH {soh} bp is below batch"
                f" minimum {batch['min_soh_bp']} bp",
                code="module_soh_below_minimum",
            )
        grade = latest_verified_grade(store, module["pack_id"])
        if grade is None or grade_rank(str(grade["grade"])) < grade_rank(
            str(batch["line_min_grade"])
        ):
            raise errors.ConflictError(
                f"battery module {module_code} pack grade"
                f" {grade['grade'] if grade else 'none'} is below line"
                f" minimum {batch['line_min_grade']}",
                code="pack_grade_below_line_minimum",
            )
        incident = open_critical_incident(store, pack_id=module["pack_id"])
        if incident is not None:
            raise errors.ConflictError(
                f"battery module {module_code} pack has open critical"
                f" incident {incident['code']}",
                code="pack_incident_open",
            )
        existing = store.fetch_one(
            "SELECT bm.id, b.code AS batch_code FROM sl_batch_modules bm"
            " JOIN sl_batches b ON b.id = bm.batch_id WHERE bm.module_id = ?",
            (module["id"],),
        )
        if existing is not None:
            raise errors.ConflictError(
                f"battery module {module_code} is already allocated"
                f" to {existing['batch_code']}",
                code="module_already_allocated",
            )
        from solvara.timeutil import now_stamp

        stamp = now_stamp()
        store.execute(
            "INSERT INTO sl_batch_modules(batch_id, module_id, allocated_on,"
            " created_by, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (batch["id"], module["id"], day, actor, stamp, stamp),
        )
        store.execute("UPDATE sl_modules SET status = 'allocated' WHERE id = ?", (module["id"],))
        store.audit(actor, "slbatch.module_add", "sl_batch", code, f"allocated {module_code}")
        return get_batch(store, code)


def remove_module(store: Store, actor: str, *, code: str, module_code: str) -> Payload:
    """Release one module from an open batch back to passed."""
    with store.transaction():
        batch = batch_row(store, code)
        if batch["status"] not in ("planned", "in_progress"):
            raise errors.ConflictError(
                f"second-life batch {code} is {batch['status']}; allocation is closed",
                code="batch_allocation_closed",
            )
        module = module_row(store, module_code)
        link = store.fetch_one(
            "SELECT id FROM sl_batch_modules WHERE batch_id = ? AND module_id = ?",
            (batch["id"], module["id"]),
        )
        if link is None:
            raise errors.ConflictError(
                f"battery module {module_code} is not allocated to batch {code}",
                code="module_not_in_batch",
            )
        store.execute("DELETE FROM sl_batch_modules WHERE id = ?", (link["id"],))
        store.execute("UPDATE sl_modules SET status = 'passed' WHERE id = ?", (module["id"],))
        store.audit(actor, "slbatch.module_remove", "sl_batch", code, f"released {module_code}")
        return get_batch(store, code)


def set_batch_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, BATCH_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = batch_row(store, code)
        check_transition("second-life batch", code, str(row["status"]), target, BATCH_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "in_progress" and row["line_status"] != "active":
            raise errors.ConflictError(
                f"repurposing line {row['line_code']} is {row['line_status']}",
                code="line_not_active",
            )
        if target == "completed":
            totals = batch_totals(store, row["id"])
            if int(totals["usable_wh"]) < int(row["target_capacity_wh"]):
                raise errors.ConflictError(
                    f"second-life batch {code} usable {totals['usable_wh']} Wh"
                    f" is below target {row['target_capacity_wh']} Wh",
                    code="batch_target_not_met",
                )
        if target == "certified":
            second_person(
                row, "created_by", actor, "second-life batch", code, "created", "certify it"
            )
            extra = {"certified_by": actor, "certified_on": day}
        if target == "cancelled":
            live = store.fetch_one(
                "SELECT code FROM sl_deployments WHERE batch_id = ?"
                " AND status IN ('planned','active','suspended') LIMIT 1",
                (row["id"],),
            )
            if live is not None:
                raise errors.ConflictError(
                    f"second-life batch {code} has live deployment {live['code']}",
                    code="batch_deployed",
                )
        apply_status_change(
            store,
            actor,
            table="sl_batches",
            label="second-life batch",
            row=row,
            target=target,
            transitions=BATCH_TRANSITIONS,
            audit_action="slbatch.status",
            entity="sl_batch",
            extra=extra,
        )
        if target == "cancelled":
            store.execute(
                "UPDATE sl_modules SET status = 'passed' WHERE id IN"
                " (SELECT module_id FROM sl_batch_modules WHERE batch_id = ?)",
                (row["id"],),
            )
            store.execute("DELETE FROM sl_batch_modules WHERE batch_id = ?", (row["id"],))
        return get_batch(store, code)
