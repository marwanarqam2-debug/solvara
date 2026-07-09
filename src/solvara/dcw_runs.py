"""Delivery runs: one measured delivery of recovered heat.

A run is one delivery from one active plant through one
approved exchanger to the plant's sink, measured by mean loop
flow and supply/return temperatures over its duration against
the IT load that made the heat. Recovered power and energy
are derived from water's specific heat (4.186 kJ per litre
per kelvin), never typed: power from flow and temperature
lift, energy from power and duration, both from the exact
unrounded product. The recovery efficiency is the recovered
power as a share of the IT load, graded A/B/C/D, and the
pass/fail result is derived against the plant's promised
minimum share, compared exactly so a run a hair under the
promise fails even when the rounded efficiency reads as
meeting it. Flow may not exceed the plant's loop cap, supply
must meet its promised floor, return must sit under its
ceiling, and recovered power may not exceed the plant rating,
the exchanger rating or the IT load itself -- heat is
captured, not created. One live run reference per plant.
Verification is second-person; a recorded run may be voided,
a verified one is the record.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import dcw_exchangers as exchangers
from solvara import dcw_plants as plants
from solvara.dcw_plants import require_range
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import half_up_div, ratio_bp

RUN_STATUSES = ("recorded", "verified", "void")
RUN_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
RESULTS = ("pass", "fail")
EFFICIENCY_GRADES = ("A", "B", "C", "D")
# Water's specific heat, milli-kJ per litre per kelvin: one
# litre per second lifted one kelvin carries 4.186 kW.
SPECIFIC_HEAT_MILLI_KJ_L_K = 4_186
# Efficiency grade floors, bp of IT load recovered, inclusive.
EFFICIENCY_GRADE_FLOORS = (("A", 7_000), ("B", 5_000), ("C", 3_000))

_SELECT = (
    "SELECT dcw_runs.*, dcw_plants.code AS plant_code,"
    " dcw_exchangers.code AS exchanger_code,"
    " dcw_plants.source_kind AS source_kind,"
    " dcw_plants.sink_kind AS sink_kind,"
    " sites.code AS site_code"
    " FROM dcw_runs"
    " JOIN dcw_plants ON dcw_plants.id = dcw_runs.plant_id"
    " JOIN dcw_exchangers ON dcw_exchangers.id = dcw_runs.exchanger_id"
    " JOIN sites ON sites.id = dcw_plants.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    ("exchanger", "exchanger_code"),
    ("site", "site_code"),
    "sink_ref",
    "run_ref",
    "source_kind",
    "sink_kind",
    "status",
    "ran_on",
    "duration_minutes",
    "flow_l_s_milli",
    "supply_temp_milli_c",
    "return_temp_milli_c",
    "it_load_kw_milli",
    "recovered_power_kw_milli",
    "recovered_energy_kwh_milli",
    "efficiency_bp",
    "efficiency_grade",
    "result",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
run_row = entity.row_lookup(_SELECT, "dcw_runs", "delivery run", "dcw_run_not_found")


def _power_numerator(flow_l_s_milli: int, delta_t_milli_c: int) -> int:
    """Exact recovered power over 1_000_000, milli-kW scaled.

    flow (milli-l/s) x lift (milli-K) x specific heat
    (milli-kJ/l/K) is milli-kW times 1_000_000, so gates
    compare this numerator against a limit times 1_000_000
    and never see a rounded power.
    """
    return flow_l_s_milli * delta_t_milli_c * SPECIFIC_HEAT_MILLI_KJ_L_K


def recovered_power_kw_milli(flow_l_s_milli: int, delta_t_milli_c: int) -> int:
    """Recovered power from flow and temperature lift, milli-kW."""
    return half_up_div(_power_numerator(flow_l_s_milli, delta_t_milli_c), 1_000_000)


def recovered_energy_kwh_milli(
    flow_l_s_milli: int, delta_t_milli_c: int, duration_minutes: int
) -> int:
    """Recovered energy from the exact power over the duration."""
    return half_up_div(
        _power_numerator(flow_l_s_milli, delta_t_milli_c) * duration_minutes,
        60_000_000,
    )


def efficiency_bp(recovered_power: int, it_load_kw_milli: int) -> int:
    """Recovered share of the IT load, in bp."""
    share = ratio_bp(recovered_power, it_load_kw_milli)
    return share if share is not None else 0


def efficiency_grade(efficiency: int) -> str:
    """A/B/C/D from the recovered share; floors inclusive."""
    for grade, floor in EFFICIENCY_GRADE_FLOORS:
        if efficiency >= floor:
            return grade
    return "D"


def derive_result(
    flow_l_s_milli: int,
    delta_t_milli_c: int,
    it_load_kw_milli: int,
    min_efficiency_bp: int,
) -> str:
    """Pass only when the exact recovered share meets the promise."""
    recovered = _power_numerator(flow_l_s_milli, delta_t_milli_c)
    ok = recovered * 10_000 >= min_efficiency_bp * it_load_kw_milli * 1_000_000
    return "pass" if ok else "fail"


def present_run(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["delta_t_milli_c"] = int(row["supply_temp_milli_c"]) - int(
        row["return_temp_milli_c"]
    )
    presented["passed"] = row["result"] == "pass"
    return presented


get_run = entity.derived_presenter(run_row, present_run)
list_runs = entity.presenting_lister(
    "list_runs",
    _SELECT,
    _SPEC,
    "dcw_runs.ran_on, dcw_runs.code",
    (
        ("plant_code", "dcw_plants.code", validate.optional_code),
        ("exchanger_code", "dcw_exchangers.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "efficiency_grade",
            "dcw_runs.efficiency_grade",
            validate.choice_filter(EFFICIENCY_GRADES, "efficiency_grade"),
        ),
        ("result", "dcw_runs.result", validate.choice_filter(RESULTS, "result")),
        (
            "status",
            "dcw_runs.status",
            validate.choice_filter(RUN_STATUSES, "status"),
        ),
    ),
    get_run,
)


def add_run(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    exchanger_code: str,
    sink_ref: str,
    run_ref: str,
    ran_on: str,
    duration_minutes: int,
    flow_l_s_milli: int,
    supply_temp_milli_c: int,
    return_temp_milli_c: int,
    it_load_kw_milli: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    sink_ref = validate.require_code(sink_ref, "sink_ref")
    run_ref = validate.require_code(run_ref, "run_ref")
    ran = parse_day(ran_on, "ran_on").isoformat()
    require_range("duration_minutes", duration_minutes, 1, 10_080)
    require_range("flow_l_s_milli", flow_l_s_milli, 1, 2_000_000)
    require_range("supply_temp_milli_c", supply_temp_milli_c, 10_000, 80_000)
    require_range("return_temp_milli_c", return_temp_milli_c, 0, 70_000)
    require_range("it_load_kw_milli", it_load_kw_milli, 1_000, 500_000_000)
    if supply_temp_milli_c <= return_temp_milli_c:
        raise errors.ValidationError(
            "supply_temp_milli_c must exceed return_temp_milli_c"
            " or the run delivered no heat",
            code="dcw_run_no_lift",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = plants.require_active_plant(store, plant_code)
        exchanger = exchangers.require_approved_exchanger(store, exchanger_code)
        if int(exchanger["plant_id"]) != int(plant["id"]):
            raise errors.ValidationError(
                f"exchanger {exchanger_code} is not installed"
                f" at plant {plant_code}",
                code="dcw_run_exchanger_plant_mismatch",
            )
        if ran < str(plant["commissioned_on"]):
            raise errors.ValidationError(
                f"ran_on {ran} precedes plant {plant_code}'s"
                f" commissioned_on {plant['commissioned_on']}",
                code="dcw_run_before_plant",
            )
        if ran < str(exchanger["installed_on"]):
            raise errors.ValidationError(
                f"ran_on {ran} precedes exchanger"
                f" {exchanger_code}'s installed_on"
                f" {exchanger['installed_on']}",
                code="dcw_run_before_exchanger",
            )
        if flow_l_s_milli > int(plant["max_flow_l_s_milli"]):
            raise errors.ValidationError(
                f"flow {flow_l_s_milli} milli-l/s exceeds plant"
                f" {plant_code}'s loop cap"
                f" {plant['max_flow_l_s_milli']} milli-l/s",
                code="dcw_run_flow_above_cap",
            )
        if supply_temp_milli_c < int(plant["min_supply_temp_milli_c"]):
            raise errors.ValidationError(
                f"supply {supply_temp_milli_c} milli-degC is below"
                f" plant {plant_code}'s promised floor"
                f" {plant['min_supply_temp_milli_c']} milli-degC",
                code="dcw_run_supply_below_promise",
            )
        if return_temp_milli_c > int(plant["max_return_temp_milli_c"]):
            raise errors.ValidationError(
                f"return {return_temp_milli_c} milli-degC exceeds"
                f" plant {plant_code}'s ceiling"
                f" {plant['max_return_temp_milli_c']} milli-degC",
                code="dcw_run_return_above_ceiling",
            )
        delta_t = supply_temp_milli_c - return_temp_milli_c
        recovered = _power_numerator(flow_l_s_milli, delta_t)
        # Power gates, exact: recovered power against each cap.
        if recovered > int(plant["rated_recovery_kw_milli"]) * 1_000_000:
            raise errors.ValidationError(
                "recovered power exceeds the plant's rated recovery",
                code="dcw_run_power_above_plant_rating",
            )
        if recovered > int(exchanger["rated_kw_milli"]) * 1_000_000:
            raise errors.ValidationError(
                "recovered power exceeds the exchanger's rating",
                code="dcw_run_power_above_exchanger_rating",
            )
        if recovered > it_load_kw_milli * 1_000_000:
            raise errors.ValidationError(
                "recovered power exceeds the IT load that made the heat",
                code="dcw_run_power_above_it_load",
            )
        clash = store.fetch_one(
            "SELECT code FROM dcw_runs WHERE plant_id = ?"
            " AND run_ref = ? AND status <> 'void'",
            (plant["id"], run_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"plant {plant_code} already has live run"
                f" {clash['code']} for {run_ref}",
                code="dcw_run_duplicate_ref",
            )
        power = recovered_power_kw_milli(flow_l_s_milli, delta_t)
        efficiency = efficiency_bp(power, it_load_kw_milli)
        grade = efficiency_grade(efficiency)
        return entity.create_row(
            store,
            actor,
            table="dcw_runs",
            label="delivery run",
            values={
                "code": code,
                "plant_id": plant["id"],
                "exchanger_id": exchanger["id"],
                "sink_ref": sink_ref,
                "run_ref": run_ref,
                "status": "recorded",
                "ran_on": ran,
                "duration_minutes": duration_minutes,
                "flow_l_s_milli": flow_l_s_milli,
                "supply_temp_milli_c": supply_temp_milli_c,
                "return_temp_milli_c": return_temp_milli_c,
                "it_load_kw_milli": it_load_kw_milli,
                "recovered_power_kw_milli": power,
                "recovered_energy_kwh_milli": recovered_energy_kwh_milli(
                    flow_l_s_milli, delta_t, duration_minutes
                ),
                "efficiency_bp": efficiency,
                "efficiency_grade": grade,
                "result": derive_result(
                    flow_l_s_milli,
                    delta_t,
                    it_load_kw_milli,
                    int(plant["min_efficiency_bp"]),
                ),
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="dcwrun.add",
            entity="dcw_run",
            detail=f"{plant_code} {sink_ref} grade {grade}",
            present_row=lambda s, c: get_run(s, c),
        )


def set_run_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, RUN_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = run_row(store, code)
        entity.check_transition("delivery run", code, str(row["status"]), target, RUN_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row, "created_by", actor, "delivery run", code, "recorded", "verify it"
            )
            if day < str(row["ran_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes ran_on {row['ran_on']}",
                    code="dcw_run_verified_before_run",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="dcw_runs",
            label="delivery run",
            row=row,
            target=target,
            transitions=RUN_TRANSITIONS,
            audit_action="dcwrun.status",
            entity="dcw_run",
            extra=extra,
        )
        return get_run(store, code)


def pass_share_bp(runs: list[Payload]) -> int | None:
    """Share of listed runs that met the plant's promise, in bp."""
    passed = sum(1 for row in runs if row["result"] == "pass")
    return ratio_bp(passed, len(runs))
