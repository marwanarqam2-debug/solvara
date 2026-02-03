"""Charge/discharge cycles on a thermal storage unit.

One row is one operating day of one unit: heat charged in,
heat discharged back, the hours each leg took, state of charge
at both ends and the peak medium temperature. Charged and
discharged heat may not exceed nameplate capacity, discharge
may not exceed charge (a cycle cannot return more than it
took), and the implied average power of each leg may not pass
the unit charge or discharge rate, so a cycle cannot claim a
day of nameplate output in an hour. Peak temperature stays
inside the hot envelope plus a small overshoot allowance.
Round-trip efficiency, cycle loss and average leg powers are
derived, never typed; a poor round trip is evidence for the
unit report, not refused here. One live cycle per unit and
day; verification is second-person, dated no earlier than
the cycle.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import gtes_units as units
from solvara.entity_decisions import dated_status_setter
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp, require_positive

CYCLE_STATUSES = ("recorded", "verified", "void")
CYCLE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
PEAK_OVERSHOOT_C = 25

_SELECT = (
    "SELECT gtes_cycles.*, gtes_units.code AS unit_code,"
    " gtes_units.status AS unit_status,"
    " gtes_units.capacity_wh AS capacity_wh,"
    " gtes_units.roundtrip_target_bp AS roundtrip_target_bp,"
    " sites.code AS site_code FROM gtes_cycles"
    " JOIN gtes_units ON gtes_units.id = gtes_cycles.unit_id"
    " JOIN sites ON sites.id = gtes_units.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("unit", "unit_code"),
    ("site", "site_code"),
    "cycle_on",
    "charged_wh",
    entity.kwh_field("charged_kwh", "charged_wh"),
    "discharged_wh",
    entity.kwh_field("discharged_kwh", "discharged_wh"),
    "charge_hours_milli",
    entity.milli_field("charge_hours", "charge_hours_milli"),
    "discharge_hours_milli",
    entity.milli_field("discharge_hours", "discharge_hours_milli"),
    "start_soc_bp",
    entity.bp_field("start_soc_percent", "start_soc_bp"),
    "end_soc_bp",
    entity.bp_field("end_soc_percent", "end_soc_bp"),
    "peak_temp_c",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
cycle_row = entity.row_lookup(_SELECT, "gtes_cycles", "thermal cycle", "gtes_cycle_not_found")


def present_cycle(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    charged = int(row["charged_wh"])
    discharged = int(row["discharged_wh"])
    presented["roundtrip_bp"] = ratio_bp(discharged, charged)
    presented["loss_wh"] = charged - discharged
    presented["charged_bp_of_capacity"] = ratio_bp(charged, int(row["capacity_wh"]))
    presented["avg_charge_power_w"] = charged * 1000 // int(row["charge_hours_milli"])
    presented["avg_discharge_power_w"] = discharged * 1000 // int(row["discharge_hours_milli"])
    presented["unit_status"] = row["unit_status"]
    return presented


get_cycle = entity.derived_presenter(cycle_row, present_cycle)
list_cycles = entity.presenting_lister(
    "list_cycles",
    _SELECT,
    _SPEC,
    "gtes_cycles.cycle_on, gtes_cycles.code",
    (
        ("unit_code", "gtes_units.code", validate.optional_code),
        ("status", "gtes_cycles.status", validate.choice_filter(CYCLE_STATUSES, "status")),
    ),
    get_cycle,
)


def add_cycle(
    store: Store,
    actor: str,
    *,
    code: str,
    unit_code: str,
    cycle_on: str,
    charged_wh: int,
    discharged_wh: int,
    charge_hours_milli: int,
    discharge_hours_milli: int,
    start_soc_bp: int,
    end_soc_bp: int,
    peak_temp_c: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    cycle_day = parse_day(cycle_on, "cycle_on").isoformat()
    require_positive(charged_wh, "charged")
    require_positive(discharged_wh, "discharged")
    require_positive(charge_hours_milli, "charge_hours")
    require_positive(discharge_hours_milli, "discharge_hours")
    for label, soc in (("start_soc", start_soc_bp), ("end_soc", end_soc_bp)):
        if not 0 <= soc <= 10_000:
            raise errors.ValidationError(
                f"{label} must be between 0% and 100%", code="gtes_soc_out_of_range"
            )
    if discharged_wh > charged_wh:
        raise errors.ValidationError(
            "discharged heat exceeds charged heat", code="gtes_discharge_above_charge"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        unit = units.require_operating_unit(store, unit_code)
        if cycle_day < str(unit["starts_on"]):
            raise errors.ValidationError(
                f"cycle_on {cycle_day} precedes unit starts_on {unit['starts_on']}",
                code="gtes_cycle_before_unit_start",
            )
        capacity = int(unit["capacity_wh"])
        if charged_wh > capacity or discharged_wh > capacity:
            raise errors.ConflictError(
                f"cycle heat exceeds nameplate capacity of {unit_code}",
                code="gtes_cycle_above_capacity",
            )
        if charged_wh * 1000 > int(unit["charge_rate_w"]) * charge_hours_milli:
            raise errors.ConflictError(
                "implied average charge power passes the unit charge rate",
                code="gtes_charge_power_above_rate",
            )
        if discharged_wh * 1000 > int(unit["discharge_rate_w"]) * discharge_hours_milli:
            raise errors.ConflictError(
                "implied average discharge power passes the unit discharge rate",
                code="gtes_discharge_power_above_rate",
            )
        if peak_temp_c > int(unit["hot_temp_c"]) + PEAK_OVERSHOOT_C:
            raise errors.ValidationError(
                f"peak temperature {peak_temp_c}C passes the hot envelope"
                f" of {unit_code} plus overshoot",
                code="gtes_peak_temp_above_envelope",
            )
        if peak_temp_c < int(unit["cold_temp_c"]):
            raise errors.ValidationError(
                "peak temperature is below the cold envelope",
                code="gtes_peak_temp_below_envelope",
            )
        clash = store.fetch_one(
            "SELECT code FROM gtes_cycles WHERE unit_id = ?"
            " AND cycle_on = ? AND status <> 'void' ORDER BY code LIMIT 1",
            (unit["id"], cycle_day),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"cycle {clash['code']} already covers {unit_code} on {cycle_day}",
                code="gtes_cycle_duplicate",
            )
        return entity.create_row(
            store,
            actor,
            table="gtes_cycles",
            label="thermal cycle",
            values={
                "code": code,
                "unit_id": unit["id"],
                "cycle_on": cycle_day,
                "charged_wh": charged_wh,
                "discharged_wh": discharged_wh,
                "charge_hours_milli": charge_hours_milli,
                "discharge_hours_milli": discharge_hours_milli,
                "start_soc_bp": start_soc_bp,
                "end_soc_bp": end_soc_bp,
                "peak_temp_c": peak_temp_c,
                "status": "recorded",
                "verified_by": None,
                "verified_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="gtescycle.add",
            entity="gtes_cycle",
            detail=f"{unit_code} {cycle_day} charged {charged_wh}Wh",
            present_row=lambda s, c: get_cycle(s, c),
        )


_CYCLE_DECISION = entity.DatedDecision(
    anchor_column="cycle_on",
    audit_action="gtescycle.status",
    before_code="gtes_cycle_verified_before_cycle",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="gtes_cycle",
    label="thermal cycle",
    message="thermal cycle {code} was recorded by {actor}; a second person must verify it",
    on_column="verified_on",
    table="gtes_cycles",
    transitions=CYCLE_TRANSITIONS,
)
set_cycle_status = dated_status_setter(
    CYCLE_STATUSES, lookup=cycle_row, get_one=get_cycle, decision=_CYCLE_DECISION
)
