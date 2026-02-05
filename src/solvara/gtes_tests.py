"""Capacity tests on a thermal storage unit.

One row is one full charge-hold-discharge proof: heat charged
in, the hold between charge and discharge, heat discharged
back and the peak medium temperature reached. Charged heat
may not exceed nameplate capacity and discharged heat may not
exceed charged heat, so a test cannot prove more capacity
than the store was given. Tested capacity against nameplate
and the test round trip are derived, never typed; a verified
test discharging under ninety percent of nameplate is
degradation evidence for the unit report, not refused here.
Tests run on approved, operating or suspended units -- a
draft has no envelope to prove yet. One live test per unit
and day; verification is second-person, dated no earlier
than the test.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import gtes_units as units
from solvara.entity_decisions import dated_status_setter
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive

TEST_STATUSES = ("recorded", "verified", "void")
TEST_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
TESTABLE_STATUSES = ("approved", "operating", "suspended")
MAX_HOLD_HOURS_MILLI = 720_000

_SELECT = (
    "SELECT gtes_tests.*, gtes_units.code AS unit_code,"
    " gtes_units.status AS unit_status,"
    " gtes_units.capacity_wh AS capacity_wh,"
    " sites.code AS site_code FROM gtes_tests"
    " JOIN gtes_units ON gtes_units.id = gtes_tests.unit_id"
    " JOIN sites ON sites.id = gtes_units.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("unit", "unit_code"),
    ("site", "site_code"),
    "tested_on",
    "charged_wh",
    entity.kwh_field("charged_kwh", "charged_wh"),
    "discharged_wh",
    entity.kwh_field("discharged_kwh", "discharged_wh"),
    "hold_hours_milli",
    entity.milli_field("hold_hours", "hold_hours_milli"),
    "peak_temp_c",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
test_row = entity.row_lookup(_SELECT, "gtes_tests", "capacity test", "gtes_test_not_found")


def present_test(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["tested_capacity_bp"] = ratio_bp(
        int(row["discharged_wh"]), int(row["capacity_wh"])
    )
    presented["roundtrip_bp"] = ratio_bp(int(row["discharged_wh"]), int(row["charged_wh"]))
    presented["loss_wh"] = int(row["charged_wh"]) - int(row["discharged_wh"])
    presented["unit_status"] = row["unit_status"]
    return presented


get_test = entity.derived_presenter(test_row, present_test)
list_tests = entity.presenting_lister(
    "list_tests",
    _SELECT,
    _SPEC,
    "gtes_tests.tested_on, gtes_tests.code",
    (
        ("unit_code", "gtes_units.code", validate.optional_code),
        ("status", "gtes_tests.status", validate.choice_filter(TEST_STATUSES, "status")),
    ),
    get_test,
)


def add_test(
    store: Store,
    actor: str,
    *,
    code: str,
    unit_code: str,
    tested_on: str,
    charged_wh: int,
    discharged_wh: int,
    hold_hours_milli: int,
    peak_temp_c: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    tested_day = parse_day(tested_on, "tested_on").isoformat()
    require_positive(charged_wh, "charged")
    require_positive(discharged_wh, "discharged")
    require_non_negative(hold_hours_milli, "hold_hours")
    if hold_hours_milli > MAX_HOLD_HOURS_MILLI:
        raise errors.ValidationError(
            "hold must be at most 720 hours", code="gtes_hold_out_of_range"
        )
    if discharged_wh > charged_wh:
        raise errors.ValidationError(
            "discharged heat exceeds charged heat", code="gtes_discharge_above_charge"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        unit = units.require_open_unit(store, unit_code)
        if unit["status"] not in TESTABLE_STATUSES:
            raise errors.ConflictError(
                f"thermal storage unit {unit_code} is {unit['status']};"
                " capacity tests need an approved unit",
                code="gtes_unit_not_testable",
            )
        if tested_day < str(unit["starts_on"]):
            raise errors.ValidationError(
                f"tested_on {tested_day} precedes unit starts_on {unit['starts_on']}",
                code="gtes_test_before_unit_start",
            )
        if charged_wh > int(unit["capacity_wh"]):
            raise errors.ConflictError(
                f"charged heat exceeds nameplate capacity of {unit_code}",
                code="gtes_test_above_capacity",
            )
        if peak_temp_c > int(unit["hot_temp_c"]) + 25:
            raise errors.ValidationError(
                "peak temperature passes the hot envelope plus overshoot",
                code="gtes_peak_temp_above_envelope",
            )
        clash = store.fetch_one(
            "SELECT code FROM gtes_tests WHERE unit_id = ?"
            " AND tested_on = ? AND status <> 'void' ORDER BY code LIMIT 1",
            (unit["id"], tested_day),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"capacity test {clash['code']} already covers {unit_code} on {tested_day}",
                code="gtes_test_duplicate",
            )
        return entity.create_row(
            store,
            actor,
            table="gtes_tests",
            label="capacity test",
            values={
                "code": code,
                "unit_id": unit["id"],
                "tested_on": tested_day,
                "charged_wh": charged_wh,
                "discharged_wh": discharged_wh,
                "hold_hours_milli": hold_hours_milli,
                "peak_temp_c": peak_temp_c,
                "status": "recorded",
                "verified_by": None,
                "verified_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="gtescap.add",
            entity="gtes_test",
            detail=f"{unit_code} {tested_day} discharged {discharged_wh}Wh",
            present_row=lambda s, c: get_test(s, c),
        )


_TEST_DECISION = entity.DatedDecision(
    anchor_column="tested_on",
    audit_action="gtescap.status",
    before_code="gtes_test_verified_before_test",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="gtes_test",
    label="capacity test",
    message="capacity test {code} was recorded by {actor}; a second person must verify it",
    on_column="verified_on",
    table="gtes_tests",
    transitions=TEST_TRANSITIONS,
)
set_test_status = dated_status_setter(
    TEST_STATUSES, lookup=test_row, get_one=get_test, decision=_TEST_DECISION
)
