"""Second-life grade assessments and harvested modules.

Split from secondlife_packs at the grading seam: pack intake stays
there, while a grade assessment measures remaining capacity exactly
and derives state of health and grade band from it, and modules are
harvested only from graded packs, bounded by the pack's module
count and original capacity. Re-exported from secondlife_packs.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.secondlife_packs import (
    GRADE_STATUSES,
    GRADE_TRANSITIONS,
    GRADES,
    MODULE_STATUSES,
    MODULE_TRANSITIONS,
    grade_for_soh,
    pack_row,
    require_live_pack,
)
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive

_GRADE_SELECT = (
    "SELECT sl_grades.*, sl_packs.code AS pack_code,"
    " sl_packs.original_capacity_wh AS original_capacity_wh,"
    " sl_packs.status AS pack_status FROM sl_grades"
    " JOIN sl_packs ON sl_packs.id = sl_grades.pack_id"
)
_GRADE_SPEC: entity.Spec = (
    "code",
    ("pack", "pack_code"),
    "assessed_on",
    "measured_capacity_wh",
    entity.kwh_field("measured_capacity_kwh", "measured_capacity_wh"),
    "soh_bp",
    entity.bp_field("soh_percent", "soh_bp"),
    "grade",
    "resistance_milliohm",
    "cycle_count",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
grade_row = entity.row_lookup(_GRADE_SELECT, "sl_grades", "grade assessment")
get_grade = entity.presenter(grade_row, _GRADE_SPEC)
list_grades = entity.lister(
    "list_grades",
    _GRADE_SELECT,
    _GRADE_SPEC,
    "sl_grades.assessed_on, sl_grades.code",
    (
        ("pack_code", "sl_packs.code", validate.optional_code),
        ("status", "sl_grades.status", validate.choice_filter(GRADE_STATUSES, "status")),
        ("grade", "sl_grades.grade", validate.choice_filter(GRADES, "grade")),
    ),
)


def add_grade(
    store: Store,
    actor: str,
    *,
    code: str,
    pack_code: str,
    assessed_on: str,
    measured_capacity_wh: int,
    resistance_milliohm: int,
    cycle_count: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(assessed_on, "assessed_on")
    require_non_negative(measured_capacity_wh, "measured_capacity")
    require_positive(resistance_milliohm, "resistance")
    require_non_negative(cycle_count, "cycle_count")
    note = validate.optional_text(note, "note")
    with store.transaction():
        pack = require_live_pack(store, pack_code)
        if pack["status"] in ("repurposing", "rejected"):
            raise errors.ConflictError(
                f"retired pack {pack_code} is {pack['status']}; grading is closed",
                code="pack_grading_closed",
            )
        if day.isoformat() < str(pack["received_on"]):
            raise errors.ValidationError(
                f"assessed_on {day} precedes received_on {pack['received_on']}",
                code="assessed_before_received",
            )
        if measured_capacity_wh > int(pack["original_capacity_wh"]):
            raise errors.ValidationError(
                f"measured {measured_capacity_wh} Wh exceeds original"
                f" {pack['original_capacity_wh']} Wh",
                code="measured_exceeds_original",
            )
        soh = ratio_bp(measured_capacity_wh, int(pack["original_capacity_wh"])) or 0
        return entity.create_row(
            store,
            actor,
            table="sl_grades",
            label="grade assessment",
            values={
                "code": code,
                "pack_id": pack["id"],
                "assessed_on": day.isoformat(),
                "measured_capacity_wh": measured_capacity_wh,
                "soh_bp": soh,
                "grade": grade_for_soh(soh),
                "resistance_milliohm": resistance_milliohm,
                "cycle_count": cycle_count,
                "status": "draft",
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="slgrade.add",
            entity="sl_grade",
            detail=f"SoH {soh} bp grade {grade_for_soh(soh)} for {pack_code}",
            present_row=lambda s, c: get_grade(s, c),
        )


def set_grade_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> verified (second person, moves the pack) / void."""
    target = validate.require_choice(status, GRADE_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = grade_row(store, code)
        entity.check_transition(
            "grade assessment", code, str(row["status"]), target, GRADE_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row, "created_by", actor, "grade assessment", code, "recorded", "verify it"
            )
            if day < str(row["assessed_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes assessed_on {row['assessed_on']}",
                    code="verified_before_assessed",
                )
            pack = pack_row(store, str(row["pack_code"]))
            if pack["status"] in ("repurposing", "repurposed", "recycled"):
                raise errors.ConflictError(
                    f"retired pack {row['pack_code']} is {pack['status']}; grading is closed",
                    code="pack_grading_closed",
                )
            extra = {"verified_by": actor, "verified_on": day}
            entity.apply_status_change(
                store,
                actor,
                table="sl_grades",
                label="grade assessment",
                row=row,
                target=target,
                transitions=GRADE_TRANSITIONS,
                audit_action="slgrade.status",
                entity="sl_grade",
                extra=extra,
            )
            # The verified band decides the pack: reject ends intake,
            # anything else is graded and may be harvested.
            pack_target = "rejected" if row["grade"] == "reject" else "graded"
            if pack["status"] != pack_target:
                store.execute(
                    "UPDATE sl_packs SET status = ? WHERE id = ?", (pack_target, pack["id"])
                )
                store.audit(
                    actor,
                    "slpack.status",
                    "sl_pack",
                    str(pack["code"]),
                    f"{pack['status']}->{pack_target}",
                )
            return get_grade(store, code)
        entity.apply_status_change(
            store,
            actor,
            table="sl_grades",
            label="grade assessment",
            row=row,
            target=target,
            transitions=GRADE_TRANSITIONS,
            audit_action="slgrade.status",
            entity="sl_grade",
            extra=extra,
        )
        return get_grade(store, code)


_MODULE_SELECT = (
    "SELECT sl_modules.*, sl_packs.code AS pack_code,"
    " sl_packs.status AS pack_status FROM sl_modules"
    " JOIN sl_packs ON sl_packs.id = sl_modules.pack_id"
)
_MODULE_SPEC: entity.Spec = (
    "code",
    ("pack", "pack_code"),
    "position",
    "nominal_wh",
    entity.kwh_field("nominal_kwh", "nominal_wh"),
    "usable_wh",
    entity.kwh_field("usable_kwh", "usable_wh"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
module_row = entity.row_lookup(_MODULE_SELECT, "sl_modules", "battery module")


def present_module(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _MODULE_SPEC)
    presented["soh_bp"] = ratio_bp(int(row["usable_wh"]), int(row["nominal_wh"]))
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM sl_module_tests WHERE module_id = ?"
            "   AND status = 'verified' AND result = 'pass') AS passed,"
            " (SELECT COUNT(*) FROM sl_module_tests WHERE module_id = ?"
            "   AND status = 'verified' AND result = 'fail') AS failed,"
            " (SELECT batch_id FROM sl_batch_modules WHERE module_id = ?)"
            "   AS batch_id",
            (row["id"],) * 3,
        )
    )
    presented["verified_pass_count"] = int(totals["passed"])
    presented["verified_fail_count"] = int(totals["failed"])
    batch = (
        store.fetch_one("SELECT code FROM sl_batches WHERE id = ?", (totals["batch_id"],))
        if totals["batch_id"] is not None
        else None
    )
    presented["batch"] = batch["code"] if batch else None
    return presented


get_module = entity.derived_presenter(module_row, present_module)
list_modules = entity.presenting_lister(
    "list_modules",
    _MODULE_SELECT,
    _MODULE_SPEC,
    "sl_packs.code, sl_modules.position",
    (
        ("pack_code", "sl_packs.code", validate.optional_code),
        ("status", "sl_modules.status", validate.choice_filter(MODULE_STATUSES, "status")),
    ),
    get_module,
)


def add_module(
    store: Store,
    actor: str,
    *,
    code: str,
    pack_code: str,
    position: int,
    nominal_wh: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    require_positive(position, "position")
    require_positive(nominal_wh, "nominal_capacity")
    note = validate.optional_text(note, "note")
    with store.transaction():
        pack = pack_row(store, pack_code)
        if pack["status"] not in ("graded", "repurposing"):
            raise errors.ConflictError(
                f"retired pack {pack_code} is {pack['status']};"
                " modules harvest only from graded packs",
                code="pack_not_graded",
            )
        if position > int(pack["module_count"]):
            raise errors.ValidationError(
                f"position {position} exceeds pack module count {pack['module_count']}",
                code="position_out_of_range",
            )
        taken = store.fetch_one(
            "SELECT code FROM sl_modules WHERE pack_id = ? AND position = ?",
            (pack["id"], position),
        )
        if taken is not None:
            raise errors.ConflictError(
                f"pack {pack_code} position {position} already holds {taken['code']}",
                code="module_position_taken",
            )
        totals = entity.require_written(
            store.fetch_one(
                "SELECT COUNT(*) AS n, COALESCE(SUM(nominal_wh), 0) AS wh"
                " FROM sl_modules WHERE pack_id = ?",
                (pack["id"],),
            )
        )
        if int(totals["n"]) >= int(pack["module_count"]):
            raise errors.ConflictError(
                f"retired pack {pack_code} already yielded" f" {pack['module_count']} modules",
                code="pack_modules_exhausted",
            )
        if int(totals["wh"]) + nominal_wh > int(pack["original_capacity_wh"]):
            raise errors.ValidationError(
                f"module nominal {nominal_wh} Wh would take harvested nominal"
                f" past pack original {pack['original_capacity_wh']} Wh",
                code="module_nominal_exceeds_pack",
            )
        return entity.create_row(
            store,
            actor,
            table="sl_modules",
            label="battery module",
            values={
                "code": code,
                "pack_id": pack["id"],
                "position": position,
                "nominal_wh": nominal_wh,
                "usable_wh": 0,
                "status": "harvested",
                "created_by": actor,
                "note": note,
            },
            audit_action="slmodule.add",
            entity="sl_module",
            detail=f"position {position} of {pack_code}",
            present_row=lambda s, c: get_module(s, c),
        )


def _module_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "passed" and int(row["usable_wh"]) <= 0:
            raise errors.ConflictError(
                f"battery module {code} has no verified capacity test",
                code="module_not_tested",
            )
        if target == "failed":
            failed = store.fetch_one(
                "SELECT code FROM sl_module_tests WHERE module_id = ?"
                " AND status = 'verified' AND result = 'fail' LIMIT 1",
                (row["id"],),
            )
            if failed is None:
                raise errors.ConflictError(
                    f"battery module {code} has no verified failing test",
                    code="module_not_failed",
                )

    return guard


set_module_status = entity.status_setter(
    MODULE_STATUSES,
    table="sl_modules",
    label="battery module",
    lookup=module_row,
    transitions=MODULE_TRANSITIONS,
    audit_action="slmodule.status",
    entity="sl_module",
    get_one=get_module,
    guard_factory=_module_guard,
)


# Module tests live in secondlife_tests (split at the test seam)
# and are re-exported here for existing callers.
from solvara.secondlife_tests import (  # noqa: E402
    TEST_KINDS as TEST_KINDS,
)
from solvara.secondlife_tests import (  # noqa: E402
    TEST_STATUSES as TEST_STATUSES,
)
from solvara.secondlife_tests import (  # noqa: E402
    TEST_TRANSITIONS as TEST_TRANSITIONS,
)
from solvara.secondlife_tests import (  # noqa: E402
    add_test as add_test,
)
from solvara.secondlife_tests import (  # noqa: E402
    get_test as get_test,
)
from solvara.secondlife_tests import (  # noqa: E402
    list_tests as list_tests,
)
from solvara.secondlife_tests import (  # noqa: E402
    present_test as present_test,
)
from solvara.secondlife_tests import (  # noqa: E402
    set_test_status as set_test_status,
)
from solvara.secondlife_tests import (  # noqa: E402
    test_row as test_row,
)
