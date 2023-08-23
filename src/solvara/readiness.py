"""Fuel and charge readiness checks for black-start units.

A readiness check is the dated evidence that a unit could actually
start today: the fuel or charge level against its minimum reserve,
the stored energy against the cranking energy it promises, and the
runtime its fuel buys. Which level applies follows the unit's fuel
kind — a battery unit reports charge, a genset reports fuel, a
hydro unit reports neither — and supplying the wrong one is refused
rather than ignored. Readiness is derived, never stored: a check
passes only when the level meets the reserve floor, the stored
energy covers the cranking energy, and (for fuel-burning units)
some runtime remains.

Checks are recorded, then verified by a second person; only
verified checks count toward readiness reporting, and a voided
check stops counting without disappearing from the register.
"""

from __future__ import annotations

from solvara import blackstart, entity, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import format_kwh, require_bp, require_non_negative

CHECK_STATUSES = ("recorded", "verified", "void")
CHECK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": ("void",),
    "void": (),
}

_CHECK_SELECT = (
    "SELECT readiness_checks.*, blackstart_units.code AS unit_code,"
    " blackstart_units.fuel_kind AS unit_fuel_kind,"
    " blackstart_units.min_reserve_bp AS unit_min_reserve_bp,"
    " blackstart_units.cranking_energy_wh AS unit_cranking_energy_wh,"
    " blackstart_units.cranking_power_w AS unit_cranking_power_w,"
    " sites.code AS site_code FROM readiness_checks"
    " JOIN blackstart_units"
    "   ON blackstart_units.id = readiness_checks.unit_id"
    " JOIN sites ON sites.id = blackstart_units.site_id"
)
_CHECK_SPEC: entity.Spec = (
    "code",
    ("unit", "unit_code"),
    ("site", "site_code"),
    "checked_on",
    "checker",
    "fuel_level_bp",
    entity.bp_field("fuel_level_percent", "fuel_level_bp", optional=True),
    "charge_level_bp",
    entity.bp_field("charge_level_percent", "charge_level_bp", optional=True),
    "stored_energy_wh",
    entity.kwh_field("stored_energy_kwh", "stored_energy_wh"),
    "runtime_minutes",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
check_row = entity.row_lookup(_CHECK_SELECT, "readiness_checks", "readiness check")


def level_bp(row: Row) -> int | None:
    """The reserve level a check reports, whichever kind applies."""
    value = row["charge_level_bp"]
    if value is None:
        value = row["fuel_level_bp"]
    return int(value) if value is not None else None


def check_ready(row: Row) -> bool:
    """Derived pass/fail of one check against its unit's floors."""
    level = level_bp(row)
    if level is not None and level < int(row["unit_min_reserve_bp"]):
        return False
    if int(row["stored_energy_wh"]) < int(row["unit_cranking_energy_wh"]):
        return False
    return not (
        row["unit_fuel_kind"] in ("diesel", "gas", "hydrogen") and int(row["runtime_minutes"]) <= 0
    )


def present_check(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _CHECK_SPEC)
    level = level_bp(row)
    floor = int(row["unit_min_reserve_bp"])
    presented["unit_fuel_kind"] = row["unit_fuel_kind"]
    presented["min_reserve_bp"] = floor
    presented["level_bp"] = level
    presented["reserve_margin_bp"] = level - floor if level is not None else None
    presented["meets_reserve"] = level is None or level >= floor
    presented["cranking_energy_wh"] = int(row["unit_cranking_energy_wh"])
    presented["energy_margin_wh"] = int(row["stored_energy_wh"]) - int(
        row["unit_cranking_energy_wh"]
    )
    presented["covers_cranking_energy"] = int(row["stored_energy_wh"]) >= int(
        row["unit_cranking_energy_wh"]
    )
    presented["ready"] = check_ready(row)
    presented["counts_as_evidence"] = row["status"] == "verified"
    return presented


get_check = entity.derived_presenter(check_row, present_check)

list_checks = entity.presenting_lister(
    "list_checks",
    _CHECK_SELECT,
    _CHECK_SPEC,
    "readiness_checks.checked_on, readiness_checks.code",
    (
        ("unit_code", "blackstart_units.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "readiness_checks.status",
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
    checker: str,
    stored_energy_wh: int,
    fuel_level_bp: int | None = None,
    charge_level_bp: int | None = None,
    runtime_minutes: int = 0,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    checker = validate.require_name(checker, "checker", max_len=120)
    checked = parse_day(checked_on, "checked_on")
    require_non_negative(stored_energy_wh, "stored_energy")
    if runtime_minutes < 0:
        raise ValidationError("runtime_minutes must not be negative", code="negative_value")
    if fuel_level_bp is not None:
        require_bp(fuel_level_bp, "fuel_level")
    if charge_level_bp is not None:
        require_bp(charge_level_bp, "charge_level")
    if fuel_level_bp is not None and charge_level_bp is not None:
        raise ValidationError(
            "a check reports fuel level or charge level, not both",
            code="both_levels",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        unit = blackstart.require_live_unit(store, unit_code)
        fuel_kind = str(unit["fuel_kind"])
        if fuel_kind == "battery_charge":
            if fuel_level_bp is not None:
                raise ValidationError(
                    f"unit {unit_code} holds charge, not fuel",
                    code="fuel_level_not_applicable",
                )
            if charge_level_bp is None:
                raise ValidationError(
                    f"unit {unit_code} holds charge; the check must" " report charge_level",
                    code="charge_level_required",
                )
            if runtime_minutes:
                raise ValidationError(
                    "runtime_minutes applies to fuel-burning units",
                    code="runtime_not_applicable",
                )
            capacity = int(unit["asset_capacity_wh"])
            if capacity > 0 and stored_energy_wh > capacity:
                raise ValidationError(
                    f"stored energy {format_kwh(stored_energy_wh)} kWh"
                    f" exceeds the {format_kwh(capacity)} kWh capacity"
                    f" of unit {unit_code}",
                    code="stored_above_capacity",
                )
        elif fuel_kind in ("diesel", "gas", "hydrogen"):
            if charge_level_bp is not None:
                raise ValidationError(
                    f"unit {unit_code} burns {fuel_kind}, it holds no charge",
                    code="charge_level_not_applicable",
                )
            if fuel_level_bp is None:
                raise ValidationError(
                    f"unit {unit_code} burns {fuel_kind}; the check must" " report fuel_level",
                    code="fuel_level_required",
                )
        else:
            if fuel_level_bp is not None or charge_level_bp is not None:
                raise ValidationError(
                    f"unit {unit_code} needs no fuel or charge reserve",
                    code="level_not_applicable",
                )
            if runtime_minutes:
                raise ValidationError(
                    "runtime_minutes applies to fuel-burning units",
                    code="runtime_not_applicable",
                )
        return entity.create_row(
            store,
            actor,
            table="readiness_checks",
            label="readiness check",
            values={
                "code": code,
                "unit_id": unit["id"],
                "checked_on": checked.isoformat(),
                "checker": checker,
                "fuel_level_bp": fuel_level_bp,
                "charge_level_bp": charge_level_bp,
                "stored_energy_wh": stored_energy_wh,
                "runtime_minutes": runtime_minutes,
                "status": "recorded",
                "created_by": actor,
                "note": note,
            },
            audit_action="readiness.add",
            entity="readiness_check",
            detail=f"{unit_code} checked {checked.isoformat()} by {checker}",
            present_row=lambda s, c: get_check(s, c),
        )


def set_check_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
) -> Payload:
    """recorded -> verified (second person) -> void."""
    target = validate.require_choice(status, CHECK_STATUSES, "status")
    day = parse_day(on, "verified_on").isoformat() if on else None
    with store.transaction():
        row = check_row(store, code)
        entity.check_transition(
            "readiness check", code, str(row["status"]), target, CHECK_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"readiness check {code} was recorded by {actor};"
                " a second person must verify it",
            )
            verified = day or now_utc().date().isoformat()
            if verified < str(row["checked_on"]):
                raise ValidationError(
                    f"verified_on {verified} precedes checked_on" f" {row['checked_on']}",
                    code="verified_before_checked",
                )
            unit = blackstart.unit_row(store, str(row["unit_code"]))
            if unit["status"] == "retired":
                raise ConflictError(
                    f"black-start unit {row['unit_code']} is retired",
                    code="unit_retired",
                )
            extra = {"verified_by": actor, "verified_on": verified}
        elif target == "void" and row["status"] == "verified":
            # Voiding verified evidence clears its verification stamps
            # so the register never shows a void check as verified.
            extra = {"verified_by": None, "verified_on": None}
        entity.apply_status_change(
            store,
            actor,
            table="readiness_checks",
            label="readiness check",
            row=row,
            target=target,
            transitions=CHECK_TRANSITIONS,
            audit_action="readiness.status",
            entity="readiness_check",
            extra=extra,
        )
        return get_check(store, code)


def latest_verified_check(store: Store, unit_code: str) -> Payload | None:
    """Newest verified check for a unit, presented, or None."""
    row = store.fetch_one(
        "SELECT readiness_checks.code AS code FROM readiness_checks"
        " JOIN blackstart_units"
        "   ON blackstart_units.id = readiness_checks.unit_id"
        " WHERE blackstart_units.code = ?"
        " AND readiness_checks.status = 'verified'"
        " ORDER BY readiness_checks.checked_on DESC,"
        " readiness_checks.code DESC LIMIT 1",
        (validate.require_code(unit_code),),
    )
    return get_check(store, str(row["code"])) if row is not None else None
