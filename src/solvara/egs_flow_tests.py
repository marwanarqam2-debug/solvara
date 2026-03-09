"""Flow tests: proving what the stimulated reservoir delivers.

A flow test is one measured interval on one well -- injectivity
or step-rate on an injector, productivity or step-rate on a
producer, pressure falloff on any well including a monitor --
with duration, rate, wellhead pressure, bottomhole temperature
and pressure recovery. Rate and pressure are judged against the
well envelope, temperature against the target the reservoir was
stimulated to reach, and the kind against the well role: a
monitor well produces nothing to test. The injectivity or
productivity index (milli-litres per second per bar) and its
grade are derived from rate and pressure, never typed, so the
same numbers always earn the same verdict on connectivity.
One live test per well, kind and day; verification is
second-person.
"""

from __future__ import annotations

from solvara import egs_wells as wells
from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day

TEST_KINDS = ("injectivity", "productivity", "step_rate", "falloff")
TEST_STATUSES = ("recorded", "verified", "void")
TEST_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": ("void",),
    "void": (),
}
ROLE_KINDS: dict[str, tuple[str, ...]] = {
    "injector": ("injectivity", "step_rate", "falloff"),
    "producer": ("productivity", "step_rate", "falloff"),
    "monitor": ("falloff",),
}

_SELECT = (
    "SELECT egs_flow_tests.*, egs_wells.code AS well_code,"
    " egs_wells.role AS well_role, sites.code AS site_code"
    " FROM egs_flow_tests"
    " JOIN egs_wells ON egs_wells.id = egs_flow_tests.well_id"
    " JOIN sites ON sites.id = egs_wells.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("well", "well_code"),
    ("site", "site_code"),
    "well_role",
    "kind",
    "status",
    "tested_on",
    "duration_minutes",
    "rate_milli_l_s",
    entity.milli_field("rate_l_s", "rate_milli_l_s"),
    "wellhead_pressure_milli_bar",
    entity.milli_field("wellhead_pressure_bar", "wellhead_pressure_milli_bar"),
    "bottomhole_temp_milli_c",
    entity.milli_field("bottomhole_temp_c", "bottomhole_temp_milli_c"),
    "recovery_bp",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
test_row = entity.row_lookup(_SELECT, "egs_flow_tests", "flow test", "egs_flow_test_not_found")


def index_milli_l_s_bar(row: Row) -> int | None:
    """Injectivity/productivity index, milli-(L/s)/bar, derived."""
    pressure = int(row["wellhead_pressure_milli_bar"])
    if pressure <= 0 or int(row["rate_milli_l_s"]) <= 0:
        return None
    return int(row["rate_milli_l_s"]) * 1_000 // pressure


def grade_for(row: Row) -> str:
    """Connectivity grade derived from index or falloff recovery."""
    if row["kind"] == "falloff":
        recovery = int(row["recovery_bp"])
        if recovery >= 9_000:
            return "A"
        if recovery >= 7_500:
            return "B"
        if recovery >= 5_000:
            return "C"
        return "D"
    index = index_milli_l_s_bar(row) or 0
    if index >= 500:
        return "A"
    if index >= 250:
        return "B"
    if index >= 100:
        return "C"
    return "D"


def present_test(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["index_milli_l_s_bar"] = index_milli_l_s_bar(row)
    presented["grade"] = grade_for(row)
    presented["volume_milli_m3"] = (
        int(row["rate_milli_l_s"]) * int(row["duration_minutes"]) * 60 // 1_000
    )
    return presented


get_test = entity.derived_presenter(test_row, present_test)
list_tests = entity.presenting_lister(
    "list_tests",
    _SELECT,
    _SPEC,
    "egs_flow_tests.tested_on, egs_flow_tests.code",
    (
        ("well_code", "egs_wells.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "kind",
            "egs_flow_tests.kind",
            validate.choice_filter(TEST_KINDS, "kind"),
        ),
        (
            "status",
            "egs_flow_tests.status",
            validate.choice_filter(TEST_STATUSES, "status"),
        ),
    ),
    get_test,
)


def _require_range(label: str, value: int, low: int, high: int) -> None:
    if not low <= value <= high:
        raise errors.ValidationError(
            f"{label} must be between {low} and {high}",
            code=f"egs_{label}_out_of_range",
        )


def add_test(
    store: Store,
    actor: str,
    *,
    code: str,
    well_code: str,
    kind: str,
    tested_on: str,
    duration_minutes: int,
    rate_milli_l_s: int,
    wellhead_pressure_milli_bar: int,
    bottomhole_temp_milli_c: int,
    recovery_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, TEST_KINDS, "kind")
    tested = parse_day(tested_on, "tested_on").isoformat()
    _require_range("duration_minutes", duration_minutes, 10, 43_200)
    _require_range("rate_milli_l_s", rate_milli_l_s, 0, 500_000)
    _require_range(
        "wellhead_pressure_milli_bar",
        wellhead_pressure_milli_bar,
        0,
        700_000,
    )
    _require_range("bottomhole_temp_milli_c", bottomhole_temp_milli_c, 0, 450_000)
    _require_range("recovery_bp", recovery_bp, 0, 10_000)
    if kind != "falloff" and rate_milli_l_s == 0:
        raise errors.ValidationError(
            f"a {kind} test flows; rate_milli_l_s must be positive",
            code="egs_flow_test_rate_missing",
        )
    if kind != "falloff" and wellhead_pressure_milli_bar == 0:
        raise errors.ValidationError(
            f"a {kind} test needs a positive" " wellhead_pressure_milli_bar to derive its index",
            code="egs_flow_test_pressure_missing",
        )
    if kind == "falloff" and recovery_bp == 0:
        raise errors.ValidationError(
            "a falloff test measures pressure recovery;" " recovery_bp must be positive",
            code="egs_flow_test_recovery_missing",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        well = wells.require_open_well(store, well_code)
        if kind not in ROLE_KINDS[str(well["role"])]:
            raise errors.ValidationError(
                f"a {kind} test cannot run on a {well['role']}" f" well ({well_code})",
                code="egs_flow_test_kind_role_mismatch",
            )
        if tested < str(well["drilled_on"]):
            raise errors.ValidationError(
                f"tested_on {tested} precedes the well's" f" drilled_on {well['drilled_on']}",
                code="egs_flow_test_before_drilled",
            )
        if rate_milli_l_s > int(well["max_rate_milli_l_s"]):
            raise errors.ValidationError(
                f"rate_milli_l_s {rate_milli_l_s} exceeds well"
                f" {well_code}'s envelope"
                f" {well['max_rate_milli_l_s']}",
                code="egs_flow_test_rate_above_envelope",
            )
        if wellhead_pressure_milli_bar > int(well["max_pressure_milli_bar"]):
            raise errors.ValidationError(
                "wellhead_pressure_milli_bar"
                f" {wellhead_pressure_milli_bar} exceeds well"
                f" {well_code}'s envelope"
                f" {well['max_pressure_milli_bar']}",
                code="egs_flow_test_pressure_above_envelope",
            )
        if bottomhole_temp_milli_c > int(well["target_temp_milli_c"]) + 20_000:
            raise errors.ValidationError(
                f"bottomhole_temp_milli_c {bottomhole_temp_milli_c}"
                f" exceeds well {well_code}'s target"
                f" {well['target_temp_milli_c']} by over 20 C;"
                " the reading is not this reservoir",
                code="egs_flow_test_temp_above_target",
            )
        clash = store.fetch_one(
            "SELECT code FROM egs_flow_tests WHERE well_id = ?"
            " AND kind = ? AND tested_on = ? AND status <> 'void'",
            (well["id"], kind, tested),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"well {well_code} already has live {kind} test" f" {clash['code']} on {tested}",
                code="egs_flow_test_duplicate_day",
            )
        return entity.create_row(
            store,
            actor,
            table="egs_flow_tests",
            label="flow test",
            values={
                "code": code,
                "well_id": well["id"],
                "kind": kind,
                "status": "recorded",
                "tested_on": tested,
                "duration_minutes": duration_minutes,
                "rate_milli_l_s": rate_milli_l_s,
                "wellhead_pressure_milli_bar": (wellhead_pressure_milli_bar),
                "bottomhole_temp_milli_c": bottomhole_temp_milli_c,
                "recovery_bp": recovery_bp,
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="egsflow.add",
            entity="egs_flow_test",
            detail=f"{well_code} {kind} rate {rate_milli_l_s}",
            present_row=lambda s, c: get_test(s, c),
        )


def set_test_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, TEST_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = test_row(store, code)
        entity.check_transition(
            "flow test",
            code,
            str(row["status"]),
            target,
            TEST_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row,
                "created_by",
                actor,
                "flow test",
                code,
                "recorded",
                "verify it",
            )
            if day < str(row["tested_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes tested_on" f" {row['tested_on']}",
                    code="egs_flow_test_verified_before_tested",
                )
            extra = {"verified_by": actor, "verified_on": day}
        if target == "void" and row["status"] == "verified":
            entity.second_person(
                row,
                "verified_by",
                actor,
                "flow test",
                code,
                "verified",
                "void it",
            )
            extra = {"verified_by": None, "verified_on": None}
        entity.apply_status_change(
            store,
            actor,
            table="egs_flow_tests",
            label="flow test",
            row=row,
            target=target,
            transitions=TEST_TRANSITIONS,
            audit_action="egsflow.status",
            entity="egs_flow_test",
            extra=extra,
        )
        return get_test(store, code)
