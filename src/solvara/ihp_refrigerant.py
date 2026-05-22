"""Refrigerant checks: is the charge staying inside?

A check is one inspection of one unit's refrigerant circuit:
total charge, mass leaked since the last check and mass topped
up, suction and discharge pressures, superheat, subcooling and
moisture. Leak share of charge is derived, never typed, and a
tight / watch / repair health grade is derived from it with
the moisture and temperature-difference windows: a circuit
losing more than five percent of its charge, wet, or running
superheat or subcooling far outside the band is a repair, not
a note. The pass/fail result is derived with the grade --
repair fails. Discharge pressure must exceed suction, and
neither leaked nor topped-up mass may exceed the charge.
One live check per unit per day. Verification is
second-person; a recorded check may be voided, a verified
one is the record.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import ihp_units as units
from solvara.ihp_units import require_range
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

CHECK_STATUSES = ("recorded", "verified", "void")
CHECK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
RESULTS = ("pass", "fail")
HEALTHS = ("tight", "watch", "repair")
# Leak share of charge, bp: above 1% watch, above 5% repair.
WATCH_LEAK_BP = 100
REPAIR_LEAK_BP = 500
WATCH_MOISTURE_PPM = 50
REPAIR_MOISTURE_PPM = 100
SUPERHEAT_BAND_MILLI_C = (2_000, 12_000)
SUBCOOLING_BAND_MILLI_C = (1_000, 15_000)

_SELECT = (
    "SELECT ihp_refrigerant_checks.*, ihp_units.code AS unit_code,"
    " ihp_units.refrigerant AS refrigerant,"
    " sites.code AS site_code"
    " FROM ihp_refrigerant_checks"
    " JOIN ihp_units ON ihp_units.id = ihp_refrigerant_checks.unit_id"
    " JOIN sites ON sites.id = ihp_units.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("unit", "unit_code"),
    ("site", "site_code"),
    "refrigerant",
    "status",
    "checked_on",
    "charge_kg_milli",
    "leaked_kg_milli",
    "topup_kg_milli",
    "suction_pressure_milli_bar",
    "discharge_pressure_milli_bar",
    "superheat_milli_c",
    entity.milli_field("superheat_c", "superheat_milli_c"),
    "subcooling_milli_c",
    entity.milli_field("subcooling_c", "subcooling_milli_c"),
    "moisture_ppm",
    "leak_bp",
    entity.bp_field("leak_percent", "leak_bp"),
    "health",
    "result",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
check_row = entity.row_lookup(
    _SELECT, "ihp_refrigerant_checks", "refrigerant check", "ihp_check_not_found"
)


def leak_bp(leaked_kg_milli: int, charge_kg_milli: int) -> int | None:
    """Leaked share of total charge, in bp."""
    return ratio_bp(leaked_kg_milli, charge_kg_milli)


def pressure_ratio_bp(suction_milli_bar: int, discharge_milli_bar: int) -> int | None:
    """Discharge over suction pressure, in bp."""
    return ratio_bp(discharge_milli_bar, suction_milli_bar)


def derive_health(
    leak: int, moisture_ppm: int, superheat_milli_c: int, subcooling_milli_c: int
) -> str:
    """Tight/watch/repair from leak, moisture and the two bands.

    Band edges are healthy; strictly outside is not. Leak and
    moisture thresholds are strict: exactly at the watch line
    is still tight, exactly at the repair line is watch.
    """
    if (
        leak > REPAIR_LEAK_BP
        or moisture_ppm > REPAIR_MOISTURE_PPM
        or not SUPERHEAT_BAND_MILLI_C[0] <= superheat_milli_c <= SUPERHEAT_BAND_MILLI_C[1]
        or not SUBCOOLING_BAND_MILLI_C[0] <= subcooling_milli_c <= SUBCOOLING_BAND_MILLI_C[1]
    ):
        return "repair"
    if leak > WATCH_LEAK_BP or moisture_ppm > WATCH_MOISTURE_PPM:
        return "watch"
    return "tight"


def derive_result(health: str) -> str:
    """Pass/fail from health: repair fails, watch still passes."""
    validate.require_choice(health, HEALTHS, "health")
    return "fail" if health == "repair" else "pass"


def present_check(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["pressure_ratio_bp"] = pressure_ratio_bp(
        int(row["suction_pressure_milli_bar"]), int(row["discharge_pressure_milli_bar"])
    )
    presented["remaining_kg_milli"] = (
        int(row["charge_kg_milli"]) - int(row["leaked_kg_milli"]) + int(row["topup_kg_milli"])
    )
    presented["passed"] = row["result"] == "pass"
    return presented


get_check = entity.derived_presenter(check_row, present_check)
list_checks = entity.presenting_lister(
    "list_checks",
    _SELECT,
    _SPEC,
    "ihp_refrigerant_checks.checked_on, ihp_refrigerant_checks.code",
    (
        ("unit_code", "ihp_units.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "health",
            "ihp_refrigerant_checks.health",
            validate.choice_filter(HEALTHS, "health"),
        ),
        (
            "result",
            "ihp_refrigerant_checks.result",
            validate.choice_filter(RESULTS, "result"),
        ),
        (
            "status",
            "ihp_refrigerant_checks.status",
            validate.choice_filter(CHECK_STATUSES, "status"),
        ),
    ),
    get_check,
)


def add_check(
    store: Store,
    actor: str,
    *,
    code: str,
    unit_code: str,
    checked_on: str,
    charge_kg_milli: int,
    leaked_kg_milli: int,
    topup_kg_milli: int,
    suction_pressure_milli_bar: int,
    discharge_pressure_milli_bar: int,
    superheat_milli_c: int,
    subcooling_milli_c: int,
    moisture_ppm: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    checked = parse_day(checked_on, "checked_on").isoformat()
    require_range("charge_kg_milli", charge_kg_milli, 1_000, 100_000_000)
    require_range("leaked_kg_milli", leaked_kg_milli, 0, 100_000_000)
    require_range("topup_kg_milli", topup_kg_milli, 0, 100_000_000)
    require_range("suction_pressure_milli_bar", suction_pressure_milli_bar, 100, 100_000)
    require_range("discharge_pressure_milli_bar", discharge_pressure_milli_bar, 100, 200_000)
    require_range("superheat_milli_c", superheat_milli_c, 0, 30_000)
    require_range("subcooling_milli_c", subcooling_milli_c, 0, 30_000)
    require_range("moisture_ppm", moisture_ppm, 0, 10_000)
    if leaked_kg_milli > charge_kg_milli:
        raise errors.ValidationError(
            "leaked_kg_milli exceeds charge_kg_milli", code="ihp_leaked_above_charge"
        )
    if topup_kg_milli > charge_kg_milli:
        raise errors.ValidationError(
            "topup_kg_milli exceeds charge_kg_milli", code="ihp_topup_above_charge"
        )
    if discharge_pressure_milli_bar <= suction_pressure_milli_bar:
        raise errors.ValidationError(
            "discharge pressure must exceed suction pressure",
            code="ihp_pressure_inverted",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        unit = units.require_open_unit(store, unit_code)
        if checked < str(unit["commissioned_on"]):
            raise errors.ValidationError(
                f"checked_on {checked} precedes unit {unit_code}'s"
                f" commissioned_on {unit['commissioned_on']}",
                code="ihp_check_before_unit",
            )
        clash = store.fetch_one(
            "SELECT code FROM ihp_refrigerant_checks WHERE unit_id = ?"
            " AND checked_on = ? AND status <> 'void'",
            (unit["id"], checked),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"unit {unit_code} already has live check {clash['code']} on {checked}",
                code="ihp_check_duplicate_day",
            )
        leak = leak_bp(leaked_kg_milli, charge_kg_milli)
        if leak is None:  # charge is positive by range
            raise errors.ValidationError("charge must be positive", code="ihp_charge_invalid")
        health = derive_health(leak, moisture_ppm, superheat_milli_c, subcooling_milli_c)
        return entity.create_row(
            store,
            actor,
            table="ihp_refrigerant_checks",
            label="refrigerant check",
            values={
                "code": code,
                "unit_id": unit["id"],
                "status": "recorded",
                "checked_on": checked,
                "charge_kg_milli": charge_kg_milli,
                "leaked_kg_milli": leaked_kg_milli,
                "topup_kg_milli": topup_kg_milli,
                "suction_pressure_milli_bar": suction_pressure_milli_bar,
                "discharge_pressure_milli_bar": discharge_pressure_milli_bar,
                "superheat_milli_c": superheat_milli_c,
                "subcooling_milli_c": subcooling_milli_c,
                "moisture_ppm": moisture_ppm,
                "leak_bp": leak,
                "health": health,
                "result": derive_result(health),
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="ihprefrigerant.add",
            entity="ihp_refrigerant_check",
            detail=f"{unit_code} {checked} {health}",
            present_row=lambda s, c: get_check(s, c),
        )


def set_check_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, CHECK_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = check_row(store, code)
        entity.check_transition(
            "refrigerant check", code, str(row["status"]), target, CHECK_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row, "created_by", actor, "refrigerant check", code, "recorded", "verify it"
            )
            if day < str(row["checked_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes checked_on {row['checked_on']}",
                    code="ihp_check_verified_before_checked",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ihp_refrigerant_checks",
            label="refrigerant check",
            row=row,
            target=target,
            transitions=CHECK_TRANSITIONS,
            audit_action="ihprefrigerant.status",
            entity="ihp_refrigerant_check",
            extra=extra,
        )
        return get_check(store, code)


def pass_share_bp(checks: list[Payload]) -> int | None:
    """Share of listed checks that passed, in bp."""
    passed = sum(1 for row in checks if row["result"] == "pass")
    return ratio_bp(passed, len(checks))
