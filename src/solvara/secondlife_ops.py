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

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, validate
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

from solvara.secondlife_ops_records import (
    PROCESSES as PROCESSES,
    LINE_STATUSES as LINE_STATUSES,
    LINE_TRANSITIONS as LINE_TRANSITIONS,
    MIN_GRADES as MIN_GRADES,
    APPLICATIONS as APPLICATIONS,
    BATCH_STATUSES as BATCH_STATUSES,
    BATCH_TRANSITIONS as BATCH_TRANSITIONS,
    _LINE_SELECT as _LINE_SELECT,
    _LINE_SPEC as _LINE_SPEC,
    line_row as line_row,
    require_active_line as require_active_line,
    present_line as present_line,
    get_line as get_line,
    list_lines as list_lines,
    add_line as add_line,
    _line_guard as _line_guard,
    set_line_status as set_line_status,
    _BATCH_SELECT as _BATCH_SELECT,
    _BATCH_SPEC as _BATCH_SPEC,
    batch_row as batch_row,
    batch_totals as batch_totals,
)


def present_batch(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _BATCH_SPEC)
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


get_batch = entity.derived_presenter(batch_row, present_batch)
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
        entity.check_transition(
            "second-life batch", code, str(row["status"]), target, BATCH_TRANSITIONS
        )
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
            entity.second_person(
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
        entity.apply_status_change(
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
