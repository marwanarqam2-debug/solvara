"""Tandem batches: finished cells measured against the target.

A batch is one measured quantity of tandem cells from one
verified coating run on one line. The efficiency is derived,
never typed: open-circuit voltage, short-circuit current
density and fill factor give the output power density against
the 100 mW/cm2 reference irradiance, in basis points of
efficiency. The A/B/C/D grade is derived from that efficiency
against the line's target on the exact ratio -- A beats the
target by a twentieth, D misses it by more than a twentieth.
The pass/fail result needs the efficiency at target and the
good-cell share at the line's yield floor, each compared
exactly. Cells measured across live batches may not exceed
the good substrates the run produced, so the same substrate
is never measured into two batches. Approval is second-person,
and a failed or D-grade batch may not be approved: it is
rejected, not aged. One live batch reference per line.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import ptan_lines as lines
from solvara import ptan_runs as runs
from solvara.ptan_lines import require_range
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import half_up_div, ratio_bp

BATCH_STATUSES = ("received", "approved", "rejected")
BATCH_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "received": ("approved", "rejected"),
    "approved": ("rejected",),
    "rejected": (),
}
RESULTS = ("pass", "fail")
GRADES = ("A", "B", "C", "D")
# Grade floors as a share of the line efficiency target, bp,
# inclusive: A beats the target, D misses it by over 5%.
GRADE_FLOORS_BP = (("A", 10_500), ("B", 10_000), ("C", 9_500))
# Reference irradiance the efficiency is measured against,
# mW/cm2 (one sun, AM1.5G).
REFERENCE_IRRADIANCE_MW_CM2 = 100

_SELECT = (
    "SELECT ptan_batches.*, ptan_lines.code AS line_code,"
    " ptan_coating_runs.code AS run_code,"
    " ptan_coating_runs.grade AS run_grade,"
    " sites.code AS site_code"
    " FROM ptan_batches"
    " JOIN ptan_lines ON ptan_lines.id = ptan_batches.line_id"
    " JOIN ptan_coating_runs ON ptan_coating_runs.id = ptan_batches.run_id"
    " JOIN sites ON sites.id = ptan_lines.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("line", "line_code"),
    ("run", "run_code"),
    ("site", "site_code"),
    "batch_ref",
    "status",
    "measured_on",
    "cell_count",
    "good_cells",
    "voc_mv",
    "jsc_ma_cm2_milli",
    "fill_factor_bp",
    "efficiency_bp",
    "grade",
    "run_grade",
    "result",
    "created_by",
    "approved_by",
    "approved_on",
    *entity.SPEC_TAIL,
)
batch_row = entity.row_lookup(_SELECT, "ptan_batches", "tandem batch", "ptan_batch_not_found")


def efficiency_bp(voc_mv: int, jsc_ma_cm2_milli: int, fill_factor_bp: int) -> int:
    """Tandem efficiency from the measured cell figures.

    Output power density is Voc x Jsc x fill factor; against
    the 100 mW/cm2 reference that is, in efficiency bp,
    voc_mv x jsc_milli x fill_factor_bp / 100,000,000, half-up.
    """
    return half_up_div(voc_mv * jsc_ma_cm2_milli * fill_factor_bp, 100_000_000)


def efficiency_grade(measured_efficiency_bp: int, target_efficiency_bp: int) -> str:
    """A/B/C/D from efficiency against the target, compared on
    the exact ratio so rounding cannot manufacture a grade."""
    for grade, floor_bp in GRADE_FLOORS_BP:
        if measured_efficiency_bp * 10_000 >= target_efficiency_bp * floor_bp:
            return grade
    return "D"


def cell_yield_bp(good_cells: int, cell_count: int) -> int:
    """Good cells as a share of those measured, in bp."""
    share = ratio_bp(good_cells, cell_count)
    return share if share is not None else 0


def derive_result(
    measured_efficiency_bp: int,
    measured_cell_yield_bp: int,
    target_efficiency_bp: int,
    min_yield_bp: int,
) -> str:
    """Pass only at target efficiency and yield floor, exactly."""
    return (
        "pass"
        if measured_efficiency_bp >= target_efficiency_bp
        and measured_cell_yield_bp >= min_yield_bp
        else "fail"
    )


def present_batch(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["cell_yield_bp"] = cell_yield_bp(int(row["good_cells"]), int(row["cell_count"]))
    presented["passed"] = row["result"] == "pass"
    return presented


get_batch = entity.derived_presenter(batch_row, present_batch)
list_batches = entity.presenting_lister(
    "list_batches",
    _SELECT,
    _SPEC,
    "ptan_batches.measured_on, ptan_batches.code",
    (
        ("line_code", "ptan_lines.code", validate.optional_code),
        ("run_code", "ptan_coating_runs.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("grade", "ptan_batches.grade", validate.choice_filter(GRADES, "grade")),
        ("result", "ptan_batches.result", validate.choice_filter(RESULTS, "result")),
        ("status", "ptan_batches.status", validate.choice_filter(BATCH_STATUSES, "status")),
    ),
    get_batch,
)


def require_approved_batch(store: Store, code: str) -> Row:
    """Batch row for a stability check; only approved batches age."""
    row = batch_row(store, code)
    if row["status"] != "approved":
        raise errors.ConflictError(
            f"tandem batch {code} is {row['status']};"
            " a stability check needs an approved batch",
            code="ptan_batch_not_approved",
        )
    return row


def add_batch(
    store: Store,
    actor: str,
    *,
    code: str,
    line_code: str,
    run_code: str,
    batch_ref: str,
    measured_on: str,
    cell_count: int,
    good_cells: int,
    voc_mv: int,
    jsc_ma_cm2_milli: int,
    fill_factor_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    batch_ref = validate.require_code(batch_ref, "batch_ref")
    measured = parse_day(measured_on, "measured_on").isoformat()
    require_range("cell_count", cell_count, 1, 10_000)
    require_range("good_cells", good_cells, 0, 10_000)
    require_range("voc_mv", voc_mv, 500, 3_000)
    require_range("jsc_ma_cm2_milli", jsc_ma_cm2_milli, 1_000, 40_000)
    require_range("fill_factor_bp", fill_factor_bp, 1_000, 10_000)
    if good_cells > cell_count:
        raise errors.ValidationError(
            f"good_cells {good_cells} exceeds cell_count {cell_count}",
            code="ptan_batch_good_above_measured",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        line = lines.require_open_line(store, line_code)
        run = runs.require_verified_run(store, run_code)
        if int(run["line_id"]) != int(line["id"]):
            raise errors.ValidationError(
                f"coating run {run_code} is not on line {line_code}",
                code="ptan_batch_run_line_mismatch",
            )
        if measured < str(run["coated_on"]):
            raise errors.ValidationError(
                f"measured_on {measured} precedes run {run_code}'s"
                f" coated_on {run['coated_on']}",
                code="ptan_batch_before_run",
            )
        remaining = int(run["good_count"]) - runs.drawn_cells(store, run["id"])
        if cell_count > remaining:
            raise errors.ConflictError(
                f"coating run {run_code} has {remaining} unmeasured"
                f" good substrates; batch of {cell_count} exceeds them",
                code="ptan_batch_above_run_yield",
            )
        clash = store.fetch_one(
            "SELECT code FROM ptan_batches WHERE line_id = ?"
            " AND batch_ref = ? AND status <> 'rejected'",
            (line["id"], batch_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"line {line_code} already has live batch {clash['code']} for {batch_ref}",
                code="ptan_batch_duplicate_ref",
            )
        measured_efficiency = efficiency_bp(voc_mv, jsc_ma_cm2_milli, fill_factor_bp)
        grade = efficiency_grade(measured_efficiency, int(line["target_efficiency_bp"]))
        return entity.create_row(
            store,
            actor,
            table="ptan_batches",
            label="tandem batch",
            values={
                "code": code,
                "line_id": line["id"],
                "run_id": run["id"],
                "batch_ref": batch_ref,
                "status": "received",
                "measured_on": measured,
                "cell_count": cell_count,
                "good_cells": good_cells,
                "voc_mv": voc_mv,
                "jsc_ma_cm2_milli": jsc_ma_cm2_milli,
                "fill_factor_bp": fill_factor_bp,
                "efficiency_bp": measured_efficiency,
                "grade": grade,
                "result": derive_result(
                    measured_efficiency,
                    cell_yield_bp(good_cells, cell_count),
                    int(line["target_efficiency_bp"]),
                    int(line["min_yield_bp"]),
                ),
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "note": note,
            },
            audit_action="ptanbatch.add",
            entity="ptan_batch",
            detail=f"{line_code} {batch_ref} grade {grade}",
            present_row=lambda s, c: get_batch(s, c),
        )


def set_batch_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, BATCH_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = batch_row(store, code)
        entity.check_transition(
            "tandem batch", code, str(row["status"]), target, BATCH_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if day < str(row["measured_on"]):
            raise errors.ValidationError(
                f"status change on {day} precedes measured_on {row['measured_on']}",
                code="ptan_batch_status_before_measured",
            )
        entity.second_person(
            row, "created_by", actor, "tandem batch", code, "registered", "change it"
        )
        if target == "approved":
            if row["grade"] == "D" or row["result"] != "pass":
                raise errors.ConflictError(
                    f"tandem batch {code} is grade {row['grade']} / {row['result']};"
                    " it may not be approved for ageing",
                    code="ptan_batch_not_approvable",
                )
            extra = {"approved_by": actor, "approved_on": day}
        if target == "rejected" and row["status"] == "approved":
            aged = store.fetch_one(
                "SELECT code FROM ptan_stability_checks"
                " WHERE batch_id = ? AND status <> 'void'"
                " ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if aged is not None:
                raise errors.ConflictError(
                    f"tandem batch {code} already has stability"
                    f" check {aged['code']}; it may not be rejected",
                    code="ptan_batch_already_aged",
                )
        entity.apply_status_change(
            store,
            actor,
            table="ptan_batches",
            label="tandem batch",
            row=row,
            target=target,
            transitions=BATCH_TRANSITIONS,
            audit_action="ptanbatch.status",
            entity="ptan_batch",
            extra=extra,
        )
        return get_batch(store, code)


def pass_share_bp(batches: list[Payload]) -> int | None:
    """Share of listed batches that met the target, in bp."""
    passed = sum(1 for row in batches if row["result"] == "pass")
    return ratio_bp(passed, len(batches))
