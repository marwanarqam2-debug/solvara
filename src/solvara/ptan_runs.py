"""Coating runs: one pass of substrates through the pilot line.

A run is one dated coating pass on one active line: substrates
in, good substrates out, measured absorber thickness and its
uniformity across the substrate. Yield is derived from good
over total, the A/B/C/D grade from yield against the line's
yield floor on the exact ratio, and the pass/fail result from
all three line promises -- yield floor, uniformity ceiling and
thickness window -- compared exactly, so a run a hair outside
the window fails even when a rounded figure would read as
inside it. A run may not coat more substrates in a day than
the line's throughput, and good substrates may not exceed the
substrates coated. One live run reference per line.
Verification is second-person; a recorded run may be voided,
a verified one is the record batches are measured from.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import ptan_lines as lines
from solvara.ptan_lines import require_range
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

RUN_STATUSES = ("recorded", "verified", "void")
RUN_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
RESULTS = ("pass", "fail")
GRADES = ("A", "B", "C", "D")
# Grade floors as a share of the line yield floor, bp,
# inclusive: A meets the floor, D is below nine-tenths of it.
GRADE_FLOORS_BP = (("A", 10_000), ("B", 9_500), ("C", 9_000))

_SELECT = (
    "SELECT ptan_coating_runs.*, ptan_lines.code AS line_code,"
    " sites.code AS site_code"
    " FROM ptan_coating_runs"
    " JOIN ptan_lines ON ptan_lines.id = ptan_coating_runs.line_id"
    " JOIN sites ON sites.id = ptan_lines.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("line", "line_code"),
    ("site", "site_code"),
    "run_ref",
    "status",
    "coated_on",
    "substrate_count",
    "good_count",
    "thickness_nm",
    "uniformity_bp",
    "yield_bp",
    "grade",
    "result",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
run_row = entity.row_lookup(_SELECT, "ptan_coating_runs", "coating run", "ptan_run_not_found")


def yield_bp(good_count: int, substrate_count: int) -> int:
    """Good substrates as a share of those coated, in bp."""
    share = ratio_bp(good_count, substrate_count)
    return share if share is not None else 0


def run_grade(measured_yield_bp: int, min_yield_bp: int) -> str:
    """A/B/C/D from yield against the floor, compared on the
    exact ratio so rounding cannot manufacture a grade."""
    for grade, floor_bp in GRADE_FLOORS_BP:
        if measured_yield_bp * 10_000 >= min_yield_bp * floor_bp:
            return grade
    return "D"


def derive_result(
    measured_yield_bp: int,
    uniformity_bp: int,
    thickness_nm: int,
    min_yield_bp: int,
    max_uniformity_bp: int,
    min_thickness_nm: int,
    max_thickness_nm: int,
) -> str:
    """Pass only inside all three line promises, exactly."""
    return (
        "pass"
        if measured_yield_bp >= min_yield_bp
        and uniformity_bp <= max_uniformity_bp
        and min_thickness_nm <= thickness_nm <= max_thickness_nm
        else "fail"
    )


def present_run(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["passed"] = row["result"] == "pass"
    presented["scrap_count"] = int(row["substrate_count"]) - int(row["good_count"])
    return presented


get_run = entity.derived_presenter(run_row, present_run)
list_runs = entity.presenting_lister(
    "list_runs",
    _SELECT,
    _SPEC,
    "ptan_coating_runs.coated_on, ptan_coating_runs.code",
    (
        ("line_code", "ptan_lines.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("grade", "ptan_coating_runs.grade", validate.choice_filter(GRADES, "grade")),
        ("result", "ptan_coating_runs.result", validate.choice_filter(RESULTS, "result")),
        ("status", "ptan_coating_runs.status", validate.choice_filter(RUN_STATUSES, "status")),
    ),
    get_run,
)


def require_verified_run(store: Store, code: str) -> Row:
    """Run row for a batch; only verified runs are measured."""
    row = run_row(store, code)
    if row["status"] != "verified":
        raise errors.ConflictError(
            f"coating run {code} is {row['status']}; a batch needs a verified run",
            code="ptan_run_not_verified",
        )
    return row


def drawn_cells(store: Store, run_id: object) -> int:
    """Cells already measured from live batches of the run."""
    row = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(cell_count), 0) AS drawn"
            " FROM ptan_batches WHERE run_id = ? AND status <> 'rejected'",
            (run_id,),
        )
    )
    return int(row["drawn"])


def add_run(
    store: Store,
    actor: str,
    *,
    code: str,
    line_code: str,
    run_ref: str,
    coated_on: str,
    substrate_count: int,
    good_count: int,
    thickness_nm: int,
    uniformity_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    run_ref = validate.require_code(run_ref, "run_ref")
    coated = parse_day(coated_on, "coated_on").isoformat()
    require_range("substrate_count", substrate_count, 1, 10_000)
    require_range("good_count", good_count, 0, 10_000)
    require_range("thickness_nm", thickness_nm, 50, 3_000)
    require_range("uniformity_bp", uniformity_bp, 0, 5_000)
    if good_count > substrate_count:
        raise errors.ValidationError(
            f"good_count {good_count} exceeds substrate_count {substrate_count}",
            code="ptan_run_good_above_coated",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        line = lines.require_active_line(store, line_code)
        if coated < str(line["commissioned_on"]):
            raise errors.ValidationError(
                f"coated_on {coated} precedes line {line_code}'s"
                f" commissioned_on {line['commissioned_on']}",
                code="ptan_run_before_line",
            )
        if substrate_count > int(line["throughput_wafers_day"]):
            raise errors.ValidationError(
                f"substrate_count {substrate_count} exceeds line"
                f" {line_code}'s throughput {line['throughput_wafers_day']}",
                code="ptan_run_above_throughput",
            )
        clash = store.fetch_one(
            "SELECT code FROM ptan_coating_runs WHERE line_id = ?"
            " AND run_ref = ? AND status <> 'void'",
            (line["id"], run_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"line {line_code} already has live run {clash['code']} for {run_ref}",
                code="ptan_run_duplicate_ref",
            )
        measured_yield = yield_bp(good_count, substrate_count)
        grade = run_grade(measured_yield, int(line["min_yield_bp"]))
        return entity.create_row(
            store,
            actor,
            table="ptan_coating_runs",
            label="coating run",
            values={
                "code": code,
                "line_id": line["id"],
                "run_ref": run_ref,
                "status": "recorded",
                "coated_on": coated,
                "substrate_count": substrate_count,
                "good_count": good_count,
                "thickness_nm": thickness_nm,
                "uniformity_bp": uniformity_bp,
                "yield_bp": measured_yield,
                "grade": grade,
                "result": derive_result(
                    measured_yield,
                    uniformity_bp,
                    thickness_nm,
                    int(line["min_yield_bp"]),
                    int(line["max_uniformity_bp"]),
                    int(line["min_thickness_nm"]),
                    int(line["max_thickness_nm"]),
                ),
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="ptanrun.add",
            entity="ptan_coating_run",
            detail=f"{line_code} {run_ref} grade {grade}",
            present_row=lambda s, c: get_run(s, c),
        )


def set_run_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, RUN_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = run_row(store, code)
        entity.check_transition("coating run", code, str(row["status"]), target, RUN_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row, "created_by", actor, "coating run", code, "recorded", "verify it"
            )
            if day < str(row["coated_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes coated_on {row['coated_on']}",
                    code="ptan_run_verified_before_coating",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ptan_coating_runs",
            label="coating run",
            row=row,
            target=target,
            transitions=RUN_TRANSITIONS,
            audit_action="ptanrun.status",
            entity="ptan_coating_run",
            extra=extra,
        )
        return get_run(store, code)


def pass_share_bp(runs: list[Payload]) -> int | None:
    """Share of listed runs that met every promise, in bp."""
    passed = sum(1 for row in runs if row["result"] == "pass")
    return ratio_bp(passed, len(runs))
