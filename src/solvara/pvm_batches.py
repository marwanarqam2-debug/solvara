"""PV module batches, flash-test results and defect records.

A batch is one production run of one module model on one line: the
planned module count, nameplate watts per module, the warranty
years and the warranted degradation rate later claims are judged
against. A batch starts only on an active line, may be put on QC
hold and released back to production, and completes only once
verified flash tests cover at least the planned modules — a batch
cannot be declared finished on untested output. Completion stamps
the date shipments and warranty ageing count from.

Flash tests and defects live in ``pvm_quality``; only verified
flash tests count toward the yield, completion and shipment
figures derived here.
"""

from __future__ import annotations

from solvara import entity, errors, pvm_lines, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today
from solvara.units import ratio_bp, require_non_negative, require_positive

BATCH_STATUSES = (
    "planned",
    "in_production",
    "qc_hold",
    "completed",
    "shipped",
    "closed",
    "cancelled",
)
BATCH_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("in_production", "cancelled"),
    "in_production": ("qc_hold", "completed", "cancelled"),
    "qc_hold": ("in_production", "cancelled"),
    "completed": ("shipped", "closed"),
    "shipped": ("closed",),
    "closed": (),
    "cancelled": (),
}
MAX_WARRANTY_YEARS = 40
MAX_DEGRADATION_BP = 1000

_BATCH_SELECT = (
    "SELECT pvm_batches.*, pvm_lines.code AS line_code,"
    " pvm_lines.status AS line_status, sites.code AS site_code"
    " FROM pvm_batches"
    " JOIN pvm_lines ON pvm_lines.id = pvm_batches.line_id"
    " JOIN sites ON sites.id = pvm_lines.site_id"
)
_BATCH_SPEC: entity.Spec = (
    "code",
    ("line", "line_code"),
    ("site", "site_code"),
    "model",
    "module_power_w",
    "planned_modules",
    "warranty_years",
    "degradation_bp_per_year",
    entity.bp_field("degradation_percent_per_year", "degradation_bp_per_year"),
    "status",
    "started_on",
    "completed_on",
    "created_by",
    *entity.SPEC_TAIL,
)
batch_row = entity.row_lookup(_BATCH_SELECT, "pvm_batches", "module batch")


def batch_totals(store: Store, batch_id: int) -> Row:
    """Verified flash, defect, shipment and claim totals for a batch."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COALESCE(SUM(sample_modules), 0) FROM pvm_flash_tests"
            "   WHERE batch_id = ? AND status = 'verified')"
            "   AS tested_modules,"
            " (SELECT COALESCE(SUM(passed_modules), 0) FROM pvm_flash_tests"
            "   WHERE batch_id = ? AND status = 'verified')"
            "   AS passed_modules,"
            " (SELECT COALESCE(SUM(failed_modules), 0) FROM pvm_flash_tests"
            "   WHERE batch_id = ? AND status = 'verified')"
            "   AS failed_modules,"
            " (SELECT COUNT(*) FROM pvm_flash_tests WHERE batch_id = ?"
            "   AND status = 'recorded') AS recorded_flash_tests,"
            " (SELECT COALESCE(SUM(quantity), 0) FROM pvm_defects"
            "   WHERE batch_id = ? AND status IN ('open','contained'))"
            "   AS open_defect_modules,"
            " (SELECT COALESCE(SUM(quantity), 0) FROM pvm_defects"
            "   WHERE batch_id = ? AND disposition = 'rework'"
            "   AND status IN ('resolved','closed')) AS reworked_modules,"
            " (SELECT COALESCE(SUM(quantity), 0) FROM pvm_defects"
            "   WHERE batch_id = ? AND disposition = 'scrap'"
            "   AND status IN ('resolved','closed')) AS scrapped_modules,"
            " (SELECT COALESCE(SUM(modules), 0) FROM pvm_shipments"
            "   WHERE batch_id = ? AND status IN"
            "   ('dispatched','in_transit','delivered')) AS shipped_modules,"
            " (SELECT COUNT(*) FROM pvm_claims WHERE batch_id = ?"
            "   AND status IN ('submitted','under_review','approved',"
            "   'rma_issued')) AS open_claims",
            (batch_id,) * 9,
        )
    )


def present_batch(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _BATCH_SPEC)
    totals = batch_totals(store, int(row["id"]))
    presented.update(
        entity.int_totals(
            totals,
            "tested_modules",
            "passed_modules",
            "failed_modules",
            "recorded_flash_tests",
            "open_defect_modules",
            "reworked_modules",
            "scrapped_modules",
            "shipped_modules",
            "open_claims",
        )
    )
    planned = int(row["planned_modules"])
    presented["nameplate_w"] = planned * int(row["module_power_w"])
    presented["yield_bp"] = ratio_bp(presented["passed_modules"], presented["tested_modules"])
    presented["scrap_bp"] = ratio_bp(presented["scrapped_modules"], planned)
    presented["available_modules"] = presented["passed_modules"] - presented["shipped_modules"]
    presented["test_coverage_bp"] = ratio_bp(presented["tested_modules"], planned)
    return presented


get_batch = entity.derived_presenter(batch_row, present_batch)
list_batches = entity.presenting_lister(
    "list_batches",
    _BATCH_SELECT,
    _BATCH_SPEC,
    "pvm_batches.code",
    (
        ("line_code", "pvm_lines.code", validate.optional_code),
        ("status", "pvm_batches.status", validate.choice_filter(BATCH_STATUSES, "status")),
        ("model", "pvm_batches.model", validate.name_filter("model")),
    ),
    get_batch,
)


def add_batch(
    store: Store,
    actor: str,
    *,
    code: str,
    line_code: str,
    model: str,
    module_power_w: int,
    planned_modules: int,
    warranty_years: int,
    degradation_bp_per_year: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    model = validate.require_name(model, "model")
    require_positive(module_power_w, "module_power")
    require_positive(planned_modules, "planned_modules")
    require_positive(warranty_years, "warranty_years")
    if warranty_years > MAX_WARRANTY_YEARS:
        raise errors.ValidationError(
            f"warranty_years must not exceed {MAX_WARRANTY_YEARS}",
            code="warranty_out_of_range",
        )
    require_non_negative(degradation_bp_per_year, "degradation")
    if degradation_bp_per_year > MAX_DEGRADATION_BP:
        raise errors.ValidationError(
            f"degradation must not exceed {MAX_DEGRADATION_BP} bp per year",
            code="degradation_out_of_range",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        line = pvm_lines.line_row(store, line_code)
        if line["status"] == "retired":
            raise errors.ConflictError(
                f"production line {line_code} is retired", code="line_retired"
            )
        if planned_modules > int(line["capacity_modules_per_day"]) * 365:
            raise errors.ValidationError(
                f"planned {planned_modules} modules exceeds a year of"
                f" line capacity {line['capacity_modules_per_day']}/day",
                code="batch_over_capacity",
            )
        return entity.create_row(
            store,
            actor,
            table="pvm_batches",
            label="module batch",
            values={
                "code": code,
                "line_id": line["id"],
                "model": model,
                "module_power_w": module_power_w,
                "planned_modules": planned_modules,
                "warranty_years": warranty_years,
                "degradation_bp_per_year": degradation_bp_per_year,
                "status": "planned",
                "started_on": None,
                "completed_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="pvbatch.add",
            entity="pvm_batch",
            detail=f"{planned_modules} x {model} on {line_code}",
            present_row=lambda s, c: get_batch(s, c),
        )


def set_batch_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """planned -> in_production -> qc_hold/completed -> shipped/closed.

    Starting needs an active line and stamps started_on; completing
    needs verified flash coverage of the full plan and no open
    critical defect, and stamps completed_on; shipping is a marker
    the first dispatched shipment also sets, refused before any
    shipment has actually left.
    """
    target = validate.require_choice(status, BATCH_STATUSES, "status")
    day = day_or_today(on)
    with store.transaction():
        row = batch_row(store, code)
        entity.check_transition("module batch", code, str(row["status"]), target, BATCH_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "in_production" and row["status"] == "planned":
            pvm_lines.require_active_line(store, str(row["line_code"]))
            extra = {"started_on": day}
        if target == "completed":
            totals = batch_totals(store, int(row["id"]))
            if int(totals["tested_modules"]) < int(row["planned_modules"]):
                raise errors.ConflictError(
                    f"batch {code} has verified flash tests for"
                    f" {totals['tested_modules']} of"
                    f" {row['planned_modules']} planned modules",
                    code="batch_not_fully_tested",
                )
            critical = store.fetch_one(
                "SELECT code FROM pvm_defects WHERE batch_id = ?"
                " AND severity = 'critical'"
                " AND status IN ('open','contained') ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if critical is not None:
                raise errors.ConflictError(
                    f"batch {code} still has open critical defect" f" {critical['code']}",
                    code="batch_critical_defect_open",
                )
            if day < str(row["started_on"]):
                raise errors.ValidationError(
                    f"completed_on {day} precedes started_on" f" {row['started_on']}",
                    code="completed_before_started",
                )
            extra = {"completed_on": day}
        if target == "shipped":
            totals = batch_totals(store, int(row["id"]))
            if int(totals["shipped_modules"]) == 0:
                raise errors.ConflictError(
                    f"batch {code} has no dispatched shipment yet",
                    code="batch_not_shipped",
                )
        if target == "closed":
            open_claim = store.fetch_one(
                "SELECT code FROM pvm_claims WHERE batch_id = ?"
                " AND status IN ('submitted','under_review','approved',"
                "'rma_issued') ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if open_claim is not None:
                raise errors.ConflictError(
                    f"batch {code} still has open claim {open_claim['code']}",
                    code="batch_claims_open",
                )
        entity.apply_status_change(
            store,
            actor,
            table="pvm_batches",
            label="module batch",
            row=row,
            target=target,
            transitions=BATCH_TRANSITIONS,
            audit_action="pvbatch.status",
            entity="pvm_batch",
            extra=extra,
        )
        return get_batch(store, code)
