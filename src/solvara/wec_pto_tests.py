"""WEC PTO performance tests: measured conversion in a sea state.

A performance test measures one active PTO system in one stated
sea state: significant wave height and energy period, power
absorbed from the waves, electrical power delivered and the
peak hydraulic pressure reached. Electrical output can never
exceed absorbed power or the device rating, absorbed power
stays inside twice the rating, peak pressure stays inside the
relief setting, and the test sea state stays inside the
device's operating envelope -- a test in survival seas is a
survival event, not a performance measurement. Conversion
efficiency and the pass outcome (at least half the absorbed
power delivered, peak pressure inside the rated envelope plus
a tenth) are derived, never typed. Verification is
second-person, and one live test per system, day and sea state
stops the same run being booked twice. Distinct from tidal
turbine drivetrain tests (rotor gearbox in a current) and
battery inverter efficiency tests (no sea state).
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import wec_devices as devices
from solvara import wec_pto as pto_systems
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

TEST_STATUSES = ("recorded", "verified", "void")
TEST_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
PASS_EFFICIENCY_BP = 5000

_TEST_SELECT = (
    "SELECT wec_pto_tests.*, wec_pto_systems.code AS pto_code,"
    " wec_pto_systems.rated_pressure_bar AS rated_pressure_bar,"
    " wec_devices.code AS device_code"
    " FROM wec_pto_tests"
    " JOIN wec_pto_systems ON wec_pto_systems.id = wec_pto_tests.pto_id"
    " JOIN wec_devices ON wec_devices.id = wec_pto_systems.device_id"
)
_TEST_SPEC: entity.Spec = (
    "code",
    ("pto", "pto_code"),
    "device_code",
    "tested_on",
    "hs_tenths",
    "period_tenths",
    "absorbed_kw",
    "electrical_kw",
    "peak_pressure_bar",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
test_row = entity.row_lookup(
    _TEST_SELECT, "wec_pto_tests", "WEC PTO test", "wec_pto_test_not_found"
)


def require_active_pto(store: Store, code: str) -> Row:
    """PTO row for a test; only an active system is measured."""
    row = pto_systems.pto_row(store, code)
    if row["status"] != "active":
        raise errors.ConflictError(
            f"WEC PTO system {code} is {row['status']};"
            " performance tests measure an active system",
            code="wec_pto_not_active",
        )
    return row


def present_test(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _TEST_SPEC)
    absorbed = int(row["absorbed_kw"])
    electrical = int(row["electrical_kw"])
    efficiency = ratio_bp(electrical, absorbed)
    presented["efficiency_bp"] = efficiency
    presented["conversion_loss_kw"] = absorbed - electrical
    presented["outcome"] = (
        "pass"
        if efficiency is not None
        and efficiency >= PASS_EFFICIENCY_BP
        and int(row["peak_pressure_bar"]) * 10 <= int(row["rated_pressure_bar"]) * 11
        else "fail"
    )
    return presented


get_test = entity.derived_presenter(test_row, present_test)
list_tests = entity.presenting_lister(
    "list_tests",
    _TEST_SELECT,
    _TEST_SPEC,
    "wec_pto_tests.tested_on, wec_pto_tests.code",
    (
        ("pto_code", "wec_pto_systems.code", validate.optional_code),
        (
            "status",
            "wec_pto_tests.status",
            validate.choice_filter(TEST_STATUSES, "status"),
        ),
    ),
    get_test,
)


def add_test(
    store: Store,
    actor: str,
    *,
    code: str,
    pto_code: str,
    tested_on: str,
    hs_tenths: int,
    period_tenths: int,
    absorbed_kw: int,
    electrical_kw: int,
    peak_pressure_bar: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    tested = parse_day(tested_on, "tested_on").isoformat()
    if not 1 <= hs_tenths <= 250:
        raise errors.ValidationError(
            "hs_tenths must be between 1 and 250",
            code="wec_test_hs_out_of_range",
        )
    if not 30 <= period_tenths <= 200:
        raise errors.ValidationError(
            "period_tenths must be between 30 and 200",
            code="wec_test_period_out_of_range",
        )
    if absorbed_kw <= 0 or electrical_kw < 0 or peak_pressure_bar <= 0:
        raise errors.ValidationError(
            "absorbed and peak pressure must be positive and" " electrical power non-negative",
            code="wec_test_measurement_out_of_range",
        )
    if electrical_kw > absorbed_kw:
        raise errors.ValidationError(
            "electrical power exceeds absorbed power; the PTO"
            " cannot deliver more than the waves gave it",
            code="wec_electrical_above_absorbed",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        pto = require_active_pto(store, pto_code)
        device = devices.device_row(store, str(pto["device_code"]))
        if tested < str(pto["commissioned_on"]):
            raise errors.ValidationError(
                f"tested_on {tested} precedes PTO commissioned_on" f" {pto['commissioned_on']}",
                code="wec_test_before_pto",
            )
        if hs_tenths > int(device["operating_hs_tenths"]):
            raise errors.ValidationError(
                f"test Hs {hs_tenths} exceeds device operating Hs"
                f" {device['operating_hs_tenths']}; that sea state"
                " belongs in a survival event, not a performance test",
                code="wec_test_above_operating_hs",
            )
        if electrical_kw > int(device["rated_kw"]):
            raise errors.ValidationError(
                f"electrical power {electrical_kw} kW exceeds device"
                f" rating {device['rated_kw']} kW",
                code="wec_electrical_above_rating",
            )
        if absorbed_kw > int(device["rated_kw"]) * 2:
            raise errors.ValidationError(
                f"absorbed power {absorbed_kw} kW exceeds twice the"
                f" device rating {device['rated_kw']} kW",
                code="wec_absorbed_above_envelope",
            )
        if peak_pressure_bar > int(pto["relief_pressure_bar"]):
            raise errors.ValidationError(
                f"peak pressure {peak_pressure_bar} bar exceeds relief"
                f" pressure {pto['relief_pressure_bar']} bar",
                code="wec_peak_above_relief",
            )
        clash = store.fetch_one(
            "SELECT code FROM wec_pto_tests WHERE pto_id = ?"
            " AND tested_on = ? AND hs_tenths = ?"
            " AND status <> 'void'",
            (pto["id"], tested, hs_tenths),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"PTO system {pto_code} already has live test"
                f" {clash['code']} on {tested} at Hs {hs_tenths}",
                code="wec_pto_test_duplicate",
            )
        return entity.create_row(
            store,
            actor,
            table="wec_pto_tests",
            label="WEC PTO test",
            values={
                "code": code,
                "pto_id": pto["id"],
                "tested_on": tested,
                "hs_tenths": hs_tenths,
                "period_tenths": period_tenths,
                "absorbed_kw": absorbed_kw,
                "electrical_kw": electrical_kw,
                "peak_pressure_bar": peak_pressure_bar,
                "status": "recorded",
                "verified_by": None,
                "verified_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="wecptest.add",
            entity="wec_pto_test",
            detail=f"Hs {hs_tenths} {electrical_kw}/{absorbed_kw}kW on {pto_code}",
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
            "WEC PTO test",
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
                "WEC PTO test",
                code,
                "recorded",
                "verify it",
            )
            if day < str(row["tested_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes tested_on {row['tested_on']}",
                    code="wec_test_verified_before_tested",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="wec_pto_tests",
            label="WEC PTO test",
            row=row,
            target=target,
            transitions=TEST_TRANSITIONS,
            audit_action="wecptest.status",
            entity="wec_pto_test",
            extra=extra,
        )
        return get_test(store, code)
