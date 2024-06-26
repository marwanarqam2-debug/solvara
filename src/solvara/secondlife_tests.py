"""Second-life module tests: capacity, impedance, insulation, discharge.

Split from secondlife_packs at the module-test seam: a module's
usable watt-hours come only from a verified capacity test, never
from its nominal rating, and verification is second-person.
Re-exported from secondlife_packs so existing callers keep one
import surface.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import require_non_negative, require_positive

TEST_KINDS = ("capacity", "impedance", "insulation", "self_discharge")
TEST_STATUSES = ("draft", "verified", "void")
# Draft is the recorded state; verification is second-person, final.
TEST_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("verified", "void"),
    "verified": (),
    "void": (),
}
# Kinds where a higher measured value is better; the rest are caps.
_FLOOR_KINDS = ("capacity", "insulation")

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
    # Capacity is measured in kWh on the CLI, so milli-units are
    # whole watt-hours exactly; other kinds keep their own milli-unit.
    note = validate.optional_text(note, "note")
    with store.transaction():
        from solvara.secondlife_packs import module_row

        module = module_row(store, module_code)
        if module["status"] in ("allocated", "installed", "recycled"):
            raise errors.ConflictError(
                f"battery module {module_code} is {module['status']}; testing is closed",
                code="module_testing_closed",
            )
        if kind == "capacity" and measured_milli > int(module["nominal_wh"]):
            raise errors.ValidationError(
                f"measured {measured_milli} Wh exceeds module nominal"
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


def _module_row(store: Store, code: str) -> Row:
    """Module lookup, imported late to avoid a cycle with packs."""
    from solvara.secondlife_packs import module_row

    return module_row(store, code)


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
                usable = int(row["measured_milli"]) if row["result"] == "pass" else 0
                store.execute(
                    "UPDATE sl_modules SET status = ?, usable_wh = ? WHERE id = ?",
                    (module_status, usable, row["module_id"]),
                )
            elif (
                module_status == "passed"
                and int(_module_row(store, str(row["module_code"]))["usable_wh"]) <= 0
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
