"""Vessel calls: one bunkering event on the green corridor.

A call is one vessel taking fuel at one active terminal from
one approved parcel of that terminal's fuel. Delivered mass may
not exceed the vessel's tank capacity or the parcel's remaining
quantity (derived from earlier live calls, so the same kilogram
is never bunkered twice), the mean rate over the call may not
exceed the terminal's rate cap, and the vessel's draft may not
exceed the berth limit -- each compared exactly, so a call a
hair over a limit fails the gate even when the rounded derived
figure would read as meeting it. Delivered energy is derived
from the fuel's lower heating value, the carbon grade from the
parcel's carbon intensity, and tank fill and mean rate from the
delivered mass; none is typed. The pass/fail result is derived
against the terminal's carbon ceiling and the corridor's green
band: a transition parcel bunkers, but the call does not pass
as green. One live call reference per terminal. Verification is
second-person; a recorded call may be voided, a verified one is
the record.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import gcb_parcels as parcels
from solvara import gcb_terminals as terminals
from solvara.gcb_terminals import require_range
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import half_up_div, ratio_bp

CALL_STATUSES = ("recorded", "verified", "void")
CALL_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
RESULTS = ("pass", "fail")
CARBON_GRADES = ("A", "B", "C", "D")
# Lower heating value per fuel, milli-MJ per kg: methanol
# 19.9 MJ/kg, ammonia 18.6 MJ/kg.
ENERGY_DENSITY_MILLI_MJ_KG = {"methanol": 19_900, "ammonia": 18_600}
# Carbon grade ceilings, milli-g CO2e per MJ, inclusive.
CARBON_GRADE_CEILINGS = (("A", 10_000), ("B", 30_000), ("C", 60_000))

_SELECT = (
    "SELECT gcb_calls.*, gcb_terminals.code AS terminal_code,"
    " gcb_parcels.code AS parcel_code,"
    " gcb_parcels.fuel_kind AS fuel_kind,"
    " gcb_parcels.carbon_milli_g_mj AS parcel_carbon,"
    " gcb_parcels.grade AS parcel_grade,"
    " sites.code AS site_code"
    " FROM gcb_calls"
    " JOIN gcb_terminals ON gcb_terminals.id = gcb_calls.terminal_id"
    " JOIN gcb_parcels ON gcb_parcels.id = gcb_calls.parcel_id"
    " JOIN sites ON sites.id = gcb_terminals.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("terminal", "terminal_code"),
    ("parcel", "parcel_code"),
    ("site", "site_code"),
    "vessel_ref",
    "call_ref",
    "fuel_kind",
    "status",
    "called_on",
    "delivered_kg_milli",
    "vessel_capacity_kg_milli",
    "duration_minutes",
    "draft_milli_m",
    "delivered_energy_mj_milli",
    "carbon_grade",
    "parcel_grade",
    "fill_bp",
    "rate_kg_min_milli",
    "result",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
call_row = entity.row_lookup(_SELECT, "gcb_calls", "vessel call", "gcb_call_not_found")


def delivered_energy_mj_milli(fuel_kind: str, delivered_kg_milli: int) -> int:
    """Delivered energy from mass and the fuel's heating value."""
    fuel = validate.require_choice(fuel_kind, terminals.FUEL_KINDS, "fuel_kind")
    return half_up_div(delivered_kg_milli * ENERGY_DENSITY_MILLI_MJ_KG[fuel], 1_000)


def carbon_grade(carbon_milli_g_mj: int) -> str:
    """A/B/C/D from carbon intensity; ceilings inclusive."""
    for grade, ceiling in CARBON_GRADE_CEILINGS:
        if carbon_milli_g_mj <= ceiling:
            return grade
    return "D"


def fill_bp(delivered_kg_milli: int, vessel_capacity_kg_milli: int) -> int:
    """Share of the vessel's tank the delivery fills, in bp."""
    share = ratio_bp(delivered_kg_milli, vessel_capacity_kg_milli)
    return share if share is not None else 0


def rate_kg_min_milli(delivered_kg_milli: int, duration_minutes: int) -> int:
    """Mean bunkering rate over the call, milli-kg per minute."""
    return half_up_div(delivered_kg_milli, duration_minutes)


def derive_result(parcel_grade_value: str, carbon_milli_g_mj: int, max_carbon: int) -> str:
    """Pass only for a green parcel inside the terminal ceiling."""
    ok = parcel_grade_value == "green" and carbon_milli_g_mj <= max_carbon
    return "pass" if ok else "fail"


def present_call(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["passed"] = row["result"] == "pass"
    presented["carbon_milli_g_mj"] = int(row["parcel_carbon"])
    return presented


get_call = entity.derived_presenter(call_row, present_call)
list_calls = entity.presenting_lister(
    "list_calls",
    _SELECT,
    _SPEC,
    "gcb_calls.called_on, gcb_calls.code",
    (
        ("terminal_code", "gcb_terminals.code", validate.optional_code),
        ("parcel_code", "gcb_parcels.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "carbon_grade",
            "gcb_calls.carbon_grade",
            validate.choice_filter(CARBON_GRADES, "carbon_grade"),
        ),
        ("result", "gcb_calls.result", validate.choice_filter(RESULTS, "result")),
        (
            "status",
            "gcb_calls.status",
            validate.choice_filter(CALL_STATUSES, "status"),
        ),
    ),
    get_call,
)


def add_call(
    store: Store,
    actor: str,
    *,
    code: str,
    terminal_code: str,
    parcel_code: str,
    vessel_ref: str,
    call_ref: str,
    called_on: str,
    delivered_kg_milli: int,
    vessel_capacity_kg_milli: int,
    duration_minutes: int,
    draft_milli_m: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    vessel_ref = validate.require_code(vessel_ref, "vessel_ref")
    call_ref = validate.require_code(call_ref, "call_ref")
    called = parse_day(called_on, "called_on").isoformat()
    require_range("delivered_kg_milli", delivered_kg_milli, 1, 10**12)
    require_range("vessel_capacity_kg_milli", vessel_capacity_kg_milli, 1, 10**12)
    require_range("duration_minutes", duration_minutes, 1, 10_080)
    require_range("draft_milli_m", draft_milli_m, 0, 40_000)
    if delivered_kg_milli > vessel_capacity_kg_milli:
        raise errors.ValidationError(
            "delivered_kg_milli exceeds the vessel's tank capacity",
            code="gcb_call_above_vessel_capacity",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        terminal = terminals.require_active_terminal(store, terminal_code)
        parcel = parcels.require_approved_parcel(store, parcel_code)
        if int(parcel["terminal_id"]) != int(terminal["id"]):
            raise errors.ValidationError(
                f"parcel {parcel_code} is not held at terminal {terminal_code}",
                code="gcb_call_parcel_terminal_mismatch",
            )
        if called < str(terminal["commissioned_on"]):
            raise errors.ValidationError(
                f"called_on {called} precedes terminal"
                f" {terminal_code}'s commissioned_on"
                f" {terminal['commissioned_on']}",
                code="gcb_call_before_terminal",
            )
        if called < str(parcel["received_on"]):
            raise errors.ValidationError(
                f"called_on {called} precedes parcel"
                f" {parcel_code}'s received_on {parcel['received_on']}",
                code="gcb_call_before_parcel",
            )
        if draft_milli_m > int(terminal["max_draft_milli_m"]):
            raise errors.ValidationError(
                f"draft {draft_milli_m} milli-m exceeds terminal"
                f" {terminal_code}'s berth limit"
                f" {terminal['max_draft_milli_m']} milli-m",
                code="gcb_call_draft_above_berth",
            )
        # Rate cap, exact: delivered over duration against the cap.
        if delivered_kg_milli > int(terminal["max_rate_kg_min_milli"]) * duration_minutes:
            raise errors.ValidationError(
                "mean bunkering rate exceeds the terminal's rate cap",
                code="gcb_call_rate_above_cap",
            )
        remaining = int(parcel["quantity_kg_milli"]) - parcels.drawn_kg_milli(store, parcel["id"])
        if delivered_kg_milli > remaining:
            raise errors.ConflictError(
                f"parcel {parcel_code} holds {remaining} milli-kg;"
                f" the call would bunker {delivered_kg_milli}",
                code="gcb_call_above_parcel_remaining",
            )
        clash = store.fetch_one(
            "SELECT code FROM gcb_calls WHERE terminal_id = ?"
            " AND call_ref = ? AND status <> 'void'",
            (terminal["id"], call_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"terminal {terminal_code} already has live call"
                f" {clash['code']} for {call_ref}",
                code="gcb_call_duplicate_ref",
            )
        fuel = str(parcel["fuel_kind"])
        carbon = int(parcel["carbon_milli_g_mj"])
        grade = carbon_grade(carbon)
        return entity.create_row(
            store,
            actor,
            table="gcb_calls",
            label="vessel call",
            values={
                "code": code,
                "terminal_id": terminal["id"],
                "parcel_id": parcel["id"],
                "vessel_ref": vessel_ref,
                "call_ref": call_ref,
                "status": "recorded",
                "called_on": called,
                "delivered_kg_milli": delivered_kg_milli,
                "vessel_capacity_kg_milli": vessel_capacity_kg_milli,
                "duration_minutes": duration_minutes,
                "draft_milli_m": draft_milli_m,
                "delivered_energy_mj_milli": delivered_energy_mj_milli(fuel, delivered_kg_milli),
                "carbon_grade": grade,
                "fill_bp": fill_bp(delivered_kg_milli, vessel_capacity_kg_milli),
                "rate_kg_min_milli": rate_kg_min_milli(delivered_kg_milli, duration_minutes),
                "result": derive_result(
                    str(parcel["grade"]), carbon, int(terminal["max_carbon_milli_g_mj"])
                ),
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="gcbcall.add",
            entity="gcb_call",
            detail=f"{terminal_code} {vessel_ref} grade {grade}",
            present_row=lambda s, c: get_call(s, c),
        )


def set_call_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, CALL_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = call_row(store, code)
        entity.check_transition("vessel call", code, str(row["status"]), target, CALL_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row, "created_by", actor, "vessel call", code, "recorded", "verify it"
            )
            if day < str(row["called_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes called_on {row['called_on']}",
                    code="gcb_call_verified_before_call",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="gcb_calls",
            label="vessel call",
            row=row,
            target=target,
            transitions=CALL_TRANSITIONS,
            audit_action="gcbcall.status",
            entity="gcb_call",
            extra=extra,
        )
        return get_call(store, code)


def pass_share_bp(calls: list[Payload]) -> int | None:
    """Share of listed calls that passed as green, in bp."""
    passed = sum(1 for row in calls if row["result"] == "pass")
    return ratio_bp(passed, len(calls))
