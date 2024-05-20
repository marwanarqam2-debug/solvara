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

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import format_bp, format_kwh, ratio_bp, require_non_negative, require_positive

SOURCES = ("ev_fleet", "stationary_storage", "warranty_return", "decommissioned_asset")
CHEMISTRIES = ("lfp", "nmc", "nca", "lmo", "lead_acid")
PACK_STATUSES = (
    "received",
    "quarantine",
    "testing",
    "graded",
    "repurposing",
    "repurposed",
    "rejected",
    "recycled",
)
PACK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "received": ("quarantine", "testing", "rejected", "recycled"),
    "quarantine": ("testing", "rejected", "recycled"),
    "testing": ("quarantine", "graded", "rejected", "recycled"),
    "graded": ("repurposing", "rejected", "recycled"),
    "repurposing": ("graded", "repurposed"),
    "repurposed": (),
    "rejected": ("recycled",),
    "recycled": (),
}
GRADES = ("A", "B", "C", "D", "reject")
GRADE_STATUSES = ("draft", "verified", "void")
# Draft is the recorded state; verification is second-person, final.
GRADE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("verified", "void"),
    "verified": (),
    "void": (),
}
MODULE_STATUSES = (
    "harvested",
    "testing",
    "passed",
    "failed",
    "allocated",
    "installed",
    "recycled",
)
MODULE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "harvested": ("testing", "recycled"),
    "testing": ("harvested", "passed", "failed", "recycled"),
    "passed": ("testing", "recycled"),
    "failed": ("testing", "recycled"),
    "allocated": (),
    "installed": (),
    "recycled": (),
}
TEST_KINDS = ("capacity", "impedance", "insulation", "self_discharge")
TEST_STATUSES = GRADE_STATUSES
TEST_TRANSITIONS = GRADE_TRANSITIONS
# Kinds where a higher measured value is better; the rest are caps.
_FLOOR_KINDS = ("capacity", "insulation")


def grade_for_soh(soh_bp: int) -> str:
    """Grade band for a state of health: A >= 80%, then 70/60/50."""
    for floor, grade in ((8000, "A"), (7000, "B"), (6000, "C"), (5000, "D")):
        if soh_bp >= floor:
            return grade
    return "reject"


def grade_rank(grade: str) -> int:
    """Rank for minimum-grade comparisons; reject ranks below D."""
    return {"A": 4, "B": 3, "C": 2, "D": 1, "reject": 0}[grade]


_PACK_SELECT = (
    "SELECT sl_packs.*, sites.code AS site_code,"
    " sites.status AS site_status FROM sl_packs"
    " JOIN sites ON sites.id = sl_packs.site_id"
)
_PACK_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "source",
    "chemistry",
    "manufacturer",
    "original_capacity_wh",
    entity.kwh_field("original_capacity_kwh", "original_capacity_wh"),
    "module_count",
    "received_on",
    "acquisition_cost_cents",
    entity.cents_field("acquisition_cost_usd", "acquisition_cost_cents"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
pack_row = entity.row_lookup(_PACK_SELECT, "sl_packs", "retired pack")
require_live_pack = entity.status_guard(
    pack_row,
    "retired pack",
    forbidden={
        "repurposed": ("pack_repurposed", "is already repurposed"),
        "recycled": ("pack_recycled", "is already recycled"),
    },
)


def latest_verified_grade(store: Store, pack_id: object) -> Row | None:
    return store.fetch_one(
        "SELECT * FROM sl_grades WHERE pack_id = ? AND status = 'verified'"
        " ORDER BY assessed_on DESC, id DESC LIMIT 1",
        (pack_id,),
    )


def open_critical_incident(
    store: Store, *, pack_id: object = None, deployment_id: object = None
) -> Row | None:
    column = "pack_id" if pack_id is not None else "deployment_id"
    value = pack_id if pack_id is not None else deployment_id
    return store.fetch_one(
        f"SELECT code FROM sl_incidents WHERE {column} = ?"  # noqa: S608
        " AND severity = 'critical'"
        " AND status IN ('reported','investigating','contained','resolved')"
        " ORDER BY code LIMIT 1",
        (value,),
    )


def present_pack(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _PACK_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM sl_modules WHERE pack_id = ?) AS modules,"
            " (SELECT COUNT(*) FROM sl_modules WHERE pack_id = ?"
            "   AND status IN ('passed','allocated','installed')) AS usable,"
            " (SELECT COALESCE(SUM(usable_wh), 0) FROM sl_modules"
            "   WHERE pack_id = ?) AS usable_wh,"
            " (SELECT COUNT(*) FROM sl_incidents WHERE pack_id = ?"
            "   AND status != 'closed') AS open_incidents",
            (row["id"],) * 4,
        )
    )
    presented.update(entity.int_totals(totals, "modules", "usable", "usable_wh", "open_incidents"))
    presented["module_count_harvested"] = presented.pop("modules")
    presented["usable_module_count"] = presented.pop("usable")
    presented["usable_capacity_kwh"] = format_kwh(int(presented["usable_wh"]))
    grade = latest_verified_grade(store, row["id"])
    presented["grade"] = grade["grade"] if grade else None
    presented["soh_bp"] = int(grade["soh_bp"]) if grade else None
    presented["soh_percent"] = format_bp(int(grade["soh_bp"])) if grade else None
    return presented


get_pack = entity.derived_presenter(pack_row, present_pack)
list_packs = entity.presenting_lister(
    "list_packs",
    _PACK_SELECT,
    _PACK_SPEC,
    "sl_packs.received_on, sl_packs.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "sl_packs.status", validate.choice_filter(PACK_STATUSES, "status")),
        ("chemistry", "sl_packs.chemistry", validate.choice_filter(CHEMISTRIES, "chemistry")),
        ("source", "sl_packs.source", validate.choice_filter(SOURCES, "source")),
    ),
    get_pack,
)


def add_pack(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    source: str,
    chemistry: str,
    manufacturer: str,
    original_capacity_wh: int,
    module_count: int,
    received_on: str,
    acquisition_cost_cents: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    source = validate.require_choice(source, SOURCES, "source")
    chemistry = validate.require_choice(chemistry, CHEMISTRIES, "chemistry")
    manufacturer = validate.require_name(manufacturer, "manufacturer")
    require_positive(original_capacity_wh, "original_capacity")
    require_positive(module_count, "module_count")
    day = parse_day(received_on, "received_on").isoformat()
    require_non_negative(acquisition_cost_cents, "acquisition_cost")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="sl_packs",
            label="retired pack",
            values={
                "code": code,
                "site_id": site["id"],
                "source": source,
                "chemistry": chemistry,
                "manufacturer": manufacturer,
                "original_capacity_wh": original_capacity_wh,
                "module_count": module_count,
                "received_on": day,
                "acquisition_cost_cents": acquisition_cost_cents,
                "status": "received",
                "created_by": actor,
                "note": note,
            },
            audit_action="slpack.add",
            entity="sl_pack",
            detail=f"{chemistry} pack from {source} at {site_code}",
            present_row=lambda s, c: get_pack(s, c),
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

_TEST_SELECT = (
    "SELECT sl_module_tests.*, sl_modules.code AS module_code,"
    " sl_modules.nominal_wh AS nominal_wh,"
    " sl_modules.status AS module_status,"
    " sl_packs.code AS pack_code FROM sl_module_tests"
    " JOIN sl_modules ON sl_modules.id = sl_module_tests.module_id"
    " JOIN sl_packs ON sl_packs.id = sl_modules.pack_id"
)
_TEST_SPEC: entity.Spec = (
    "code",
    ("module", "module_code"),
    ("pack", "pack_code"),
    "kind",
    "tested_on",
    "measured_milli",
    entity.milli_field("measured", "measured_milli"),
    "limit_milli",
    entity.milli_field("limit", "limit_milli"),
    "result",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
test_row = entity.row_lookup(_TEST_SELECT, "sl_module_tests", "module test")


def present_test(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _TEST_SPEC)
    margin = int(row["measured_milli"]) - int(row["limit_milli"])
    presented["margin_milli"] = margin if row["kind"] in _FLOOR_KINDS else -margin
    return presented


get_test = entity.derived_presenter(test_row, present_test)
list_tests = entity.presenting_lister(
    "list_tests",
    _TEST_SELECT,
    _TEST_SPEC,
    "sl_module_tests.tested_on, sl_module_tests.code",
    (
        ("module_code", "sl_modules.code", validate.optional_code),
        ("pack_code", "sl_packs.code", validate.optional_code),
        ("status", "sl_module_tests.status", validate.choice_filter(TEST_STATUSES, "status")),
        ("kind", "sl_module_tests.kind", validate.choice_filter(TEST_KINDS, "kind")),
    ),
    get_test,
)


def add_test(
    store: Store,
    actor: str,
    *,
    code: str,
    module_code: str,
    kind: str,
    tested_on: str,
    measured_milli: int,
    limit_milli: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, TEST_KINDS, "kind")
    day = parse_day(tested_on, "tested_on").isoformat()
    require_non_negative(measured_milli, "measured")
    require_positive(limit_milli, "limit")
    if kind == "capacity" and measured_milli % 1000:
        raise errors.ValidationError(
            "capacity measured must be whole watt-hours",
            code="fractional_unit",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        module = module_row(store, module_code)
        if module["status"] in ("allocated", "installed", "recycled"):
            raise errors.ConflictError(
                f"battery module {module_code} is {module['status']}; testing is closed",
                code="module_testing_closed",
            )
        if kind == "capacity" and measured_milli // 1000 > int(module["nominal_wh"]):
            raise errors.ValidationError(
                f"measured {measured_milli // 1000} Wh exceeds module nominal"
                f" {module['nominal_wh']} Wh",
                code="measured_exceeds_nominal",
            )
        draft = store.fetch_one(
            "SELECT code FROM sl_module_tests WHERE module_id = ?"
            " AND kind = ? AND status = 'draft' ORDER BY code LIMIT 1",
            (module["id"], kind),
        )
        if draft is not None:
            raise errors.ConflictError(
                f"battery module {module_code} already has draft {kind} test {draft['code']}",
                code="module_test_draft_exists",
            )
        passed = (
            measured_milli >= limit_milli if kind in _FLOOR_KINDS else measured_milli <= limit_milli
        )
        return entity.create_row(
            store,
            actor,
            table="sl_module_tests",
            label="module test",
            values={
                "code": code,
                "module_id": module["id"],
                "kind": kind,
                "tested_on": day,
                "measured_milli": measured_milli,
                "limit_milli": limit_milli,
                "result": "pass" if passed else "fail",
                "status": "draft",
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="sltest.add",
            entity="sl_module_test",
            detail=f"{kind} test on {module_code}: {'pass' if passed else 'fail'}",
            present_row=lambda s, c: get_test(s, c),
        )


def set_test_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> verified (second person, settles the module) / void."""
    target = validate.require_choice(status, TEST_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = test_row(store, code)
        entity.check_transition("module test", code, str(row["status"]), target, TEST_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row, "created_by", actor, "module test", code, "recorded", "verify it"
            )
            if day < str(row["tested_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes tested_on {row['tested_on']}",
                    code="verified_before_tested",
                )
            if row["module_status"] in ("allocated", "installed", "recycled"):
                raise errors.ConflictError(
                    f"battery module {row['module_code']} is {row['module_status']};"
                    " testing is closed",
                    code="module_testing_closed",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="sl_module_tests",
            label="module test",
            row=row,
            target=target,
            transitions=TEST_TRANSITIONS,
            audit_action="sltest.status",
            entity="sl_module_test",
            extra=extra,
        )
        if target == "verified":
            # A verified result settles the module; a capacity result
            # also fixes usable watt-hours (zero on a failed test).
            module_status = "passed" if row["result"] == "pass" else "failed"
            if row["kind"] == "capacity":
                usable = int(row["measured_milli"]) // 1000 if row["result"] == "pass" else 0
                store.execute(
                    "UPDATE sl_modules SET status = ?, usable_wh = ? WHERE id = ?",
                    (module_status, usable, row["module_id"]),
                )
            elif (
                module_status == "passed"
                and int(module_row(store, str(row["module_code"]))["usable_wh"]) <= 0
            ):
                # A non-capacity pass alone does not make a module
                # usable; it returns to testing for a capacity test.
                store.execute(
                    "UPDATE sl_modules SET status = 'testing' WHERE id = ?",
                    (row["module_id"],),
                )
            else:
                store.execute(
                    "UPDATE sl_modules SET status = ? WHERE id = ?",
                    (module_status, row["module_id"]),
                )
            store.audit(
                actor,
                "slmodule.status",
                "sl_module",
                str(row["module_code"]),
                f"{row['module_status']}->{module_status}",
            )
        return get_test(store, code)
