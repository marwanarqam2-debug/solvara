"""Retired pack intake, state-of-health grading, modules, tests.

A retired pack arrives with its original nameplate capacity and
module count; nothing about its health is assumed. A grade
assessment measures remaining capacity exactly, derives state of
health in basis points and a grade band from it, and only a
second-person verification moves the pack to graded (or rejected
when the band is reject). Modules are harvested only from graded
packs, bounded by the pack's module count and original capacity,
and a module's usable watt-hours come only from a verified
capacity test, never from its nominal rating. All capacities are
integer watt-hours, shares basis points; nothing is clamped.
"""

from __future__ import annotations  # noqa: I001

from collections.abc import Callable

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.secondlife_modules import (
    MODULE_STATUSES as MODULE_STATUSES,
    MODULE_TRANSITIONS as MODULE_TRANSITIONS,
    add_module as add_module,
    get_module as get_module,
    list_modules as list_modules,
    module_row as module_row,
    present_module as present_module,
    set_module_status as set_module_status,
)
from solvara.secondlife_tests import (
    TEST_KINDS as TEST_KINDS,
    TEST_STATUSES as TEST_STATUSES,
    TEST_TRANSITIONS as TEST_TRANSITIONS,
    add_test as add_test,
    get_test as get_test,
    list_tests as list_tests,
    present_test as present_test,
    set_test_status as set_test_status,
    test_row as test_row,
)
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive

from solvara.secondlife_packs_records import (
    SOURCES as SOURCES,
    CHEMISTRIES as CHEMISTRIES,
    PACK_STATUSES as PACK_STATUSES,
    PACK_TRANSITIONS as PACK_TRANSITIONS,
    GRADES as GRADES,
    GRADE_STATUSES as GRADE_STATUSES,
    GRADE_TRANSITIONS as GRADE_TRANSITIONS,
    grade_for_soh as grade_for_soh,
    grade_rank as grade_rank,
    _PACK_SELECT as _PACK_SELECT,
    _PACK_SPEC as _PACK_SPEC,
    pack_row as pack_row,
    require_live_pack as require_live_pack,
    latest_verified_grade as latest_verified_grade,
    open_critical_incident as open_critical_incident,
    present_pack as present_pack,
    get_pack as get_pack,
    list_packs as list_packs,
    add_pack as add_pack,
)


def _pack_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "graded":
            grade = latest_verified_grade(store, row["id"])
            if grade is None or grade["grade"] == "reject":
                raise errors.ConflictError(
                    f"retired pack {code} has no verified non-reject grade",
                    code="pack_not_graded",
                )
        if target == "repurposing":
            incident = open_critical_incident(store, pack_id=row["id"])
            if incident is not None:
                raise errors.ConflictError(
                    f"retired pack {code} has open critical incident {incident['code']}",
                    code="pack_incident_open",
                )
        if target == "repurposed":
            left = store.fetch_one(
                "SELECT code FROM sl_modules WHERE pack_id = ?"
                " AND status IN ('harvested','testing','passed')"
                " ORDER BY code LIMIT 1",
                (row["id"],),
            )
            placed = store.fetch_one(
                "SELECT code FROM sl_modules WHERE pack_id = ?"
                " AND status IN ('allocated','installed') LIMIT 1",
                (row["id"],),
            )
            if left is not None or placed is None:
                raise errors.ConflictError(
                    f"retired pack {code} still has unplaced modules"
                    + (f" such as {left['code']}" if left else ""),
                    code="pack_modules_unplaced",
                )
        if target == "recycled":
            done = store.fetch_one(
                "SELECT code FROM sl_dispositions WHERE pack_id = ?"
                " AND status = 'confirmed' LIMIT 1",
                (row["id"],),
            )
            if done is None:
                raise errors.ConflictError(
                    f"retired pack {code} has no confirmed disposition",
                    code="pack_no_disposition",
                )

    return guard


set_pack_status = entity.status_setter(
    PACK_STATUSES,
    table="sl_packs",
    label="retired pack",
    lookup=pack_row,
    transitions=PACK_TRANSITIONS,
    audit_action="slpack.status",
    entity="sl_pack",
    get_one=get_pack,
    guard_factory=_pack_guard,
)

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
