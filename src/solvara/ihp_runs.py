"""Performance runs: measured heat against measured input.

A run is one measured period on one active unit: duration,
mean source and sink temperatures (inside the unit's envelope,
or the run is not evidence about the machine as registered),
heat delivered, compressor electricity and auxiliary energy.
COP is derived from heat over total input, never typed, with
temperature lift and an excellent / good / fair / poor
efficiency grade derived from it; the pass/fail result is
derived against the unit's promised minimum COP, compared
exactly so a run a hair below the promise fails even when the
rounded milli-COP would read as meeting it. Delivered heat is
capped against rated heat over the run duration, and input
against rated power, so a meter error cannot register a
miracle. The seasonal COP is the energy-weighted figure over
verified runs, not a mean of run COPs. One live run reference
per unit. Verification is second-person; a recorded run may
be voided, a verified one is the record.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import ihp_units as units
from solvara.ihp_units import require_range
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
GRADES = ("excellent", "good", "fair", "poor")
# Efficiency grade floors, milli-COP, inclusive.
GRADE_FLOORS = (("excellent", 4_500), ("good", 3_500), ("fair", 2_500))
# Heat or input above 120% of nameplate over the duration is a
# metering error, not performance.
MAX_NAMEPLATE_BP = 12_000

_SELECT = (
    "SELECT ihp_runs.*, ihp_units.code AS unit_code,"
    " ihp_units.min_cop_milli AS min_cop_milli,"
    " sites.code AS site_code"
    " FROM ihp_runs"
    " JOIN ihp_units ON ihp_units.id = ihp_runs.unit_id"
    " JOIN sites ON sites.id = ihp_units.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("unit", "unit_code"),
    ("site", "site_code"),
    "run_ref",
    "status",
    "run_on",
    "duration_minutes",
    "source_temp_milli_c",
    entity.milli_field("source_temp_c", "source_temp_milli_c"),
    "sink_temp_milli_c",
    entity.milli_field("sink_temp_c", "sink_temp_milli_c"),
    "heat_kwh_milli",
    "electricity_kwh_milli",
    "aux_kwh_milli",
    "cop_milli",
    entity.milli_field("cop", "cop_milli"),
    "lift_milli_c",
    entity.milli_field("lift_c", "lift_milli_c"),
    "grade",
    "result",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
run_row = entity.row_lookup(_SELECT, "ihp_runs", "performance run", "ihp_run_not_found")


def cop_milli(heat_kwh_milli: int, electricity_kwh_milli: int, aux_kwh_milli: int) -> int | None:
    """Heat over total input, milli-COP; None if no input."""
    drawn = electricity_kwh_milli + aux_kwh_milli
    if drawn == 0:
        return None
    return half_up_div(heat_kwh_milli * 1_000, drawn)


def seasonal_cop_milli(heat_kwh_milli: int, input_kwh_milli: int) -> int | None:
    """Energy-weighted COP over a season, milli-COP."""
    if input_kwh_milli == 0:
        return None
    return half_up_div(heat_kwh_milli * 1_000, input_kwh_milli)


def lift_milli_c(source_temp_milli_c: int, sink_temp_milli_c: int) -> int:
    """Temperature lift across the machine, milli-C."""
    return sink_temp_milli_c - source_temp_milli_c


def efficiency_grade(cop: int) -> str:
    """Excellent/good/fair/poor from milli-COP; floors inclusive."""
    for grade, floor in GRADE_FLOORS:
        if cop >= floor:
            return grade
    return "poor"


def derive_result(heat_kwh_milli: int, input_kwh_milli: int, min_cop_milli: int) -> str:
    """Pass/fail against the promised minimum, compared exactly."""
    if input_kwh_milli == 0:
        return "fail"
    return "pass" if heat_kwh_milli * 1_000 >= min_cop_milli * input_kwh_milli else "fail"


def mean_heat_kw_milli(heat_kwh_milli: int, duration_minutes: int) -> int:
    """Mean delivered heat rate over the run, milli-kW."""
    return half_up_div(heat_kwh_milli * 60, duration_minutes)


def present_run(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["input_kwh_milli"] = int(row["electricity_kwh_milli"]) + int(row["aux_kwh_milli"])
    presented["mean_heat_kw_milli"] = mean_heat_kw_milli(
        int(row["heat_kwh_milli"]), int(row["duration_minutes"])
    )
    presented["passed"] = row["result"] == "pass"
    return presented


get_run = entity.derived_presenter(run_row, present_run)
list_runs = entity.presenting_lister(
    "list_runs",
    _SELECT,
    _SPEC,
    "ihp_runs.run_on, ihp_runs.code",
    (
        ("unit_code", "ihp_units.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "grade",
            "ihp_runs.grade",
            validate.choice_filter(GRADES, "grade"),
        ),
        (
            "result",
            "ihp_runs.result",
            validate.choice_filter(RESULTS, "result"),
        ),
        (
            "status",
            "ihp_runs.status",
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
    unit_code: str,
    run_ref: str,
    run_on: str,
    duration_minutes: int,
    source_temp_milli_c: int,
    sink_temp_milli_c: int,
    heat_kwh_milli: int,
    electricity_kwh_milli: int,
    aux_kwh_milli: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    run_ref = validate.require_code(run_ref, "run_ref")
    ran = parse_day(run_on, "run_on").isoformat()
    require_range("duration_minutes", duration_minutes, 15, 10_080)
    require_range("source_temp_milli_c", source_temp_milli_c, -20_000, 100_000)
    require_range("sink_temp_milli_c", sink_temp_milli_c, 20_000, 200_000)
    require_range("heat_kwh_milli", heat_kwh_milli, 1, 100_000_000_000)
    require_range("electricity_kwh_milli", electricity_kwh_milli, 1, 100_000_000_000)
    require_range("aux_kwh_milli", aux_kwh_milli, 0, 100_000_000_000)
    if sink_temp_milli_c <= source_temp_milli_c:
        raise errors.ValidationError(
            "sink_temp_milli_c must exceed source_temp_milli_c",
            code="ihp_run_lift_inverted",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        unit = units.require_active_unit(store, unit_code)
        if ran < str(unit["commissioned_on"]):
            raise errors.ValidationError(
                f"run_on {ran} precedes unit {unit_code}'s"
                f" commissioned_on {unit['commissioned_on']}",
                code="ihp_run_before_unit",
            )
        if not (
            int(unit["source_temp_min_milli_c"])
            <= source_temp_milli_c
            <= int(unit["source_temp_max_milli_c"])
        ):
            raise errors.ValidationError(
                f"source {source_temp_milli_c} milli-C is outside"
                f" unit {unit_code}'s source envelope",
                code="ihp_run_source_outside_envelope",
            )
        if not (
            int(unit["sink_temp_min_milli_c"])
            <= sink_temp_milli_c
            <= int(unit["sink_temp_max_milli_c"])
        ):
            raise errors.ValidationError(
                f"sink {sink_temp_milli_c} milli-C is outside" f" unit {unit_code}'s sink envelope",
                code="ihp_run_sink_outside_envelope",
            )
        # Nameplate caps, exact: milli-kWh over the duration at
        # rated kW is rated * duration * 1000 / 60.
        if heat_kwh_milli * 60 * 10_000 > MAX_NAMEPLATE_BP * int(unit["rated_heat_kw"]) * (
            duration_minutes * 1_000
        ):
            raise errors.ValidationError(
                "heat_kwh_milli exceeds 120% of rated heat over the run",
                code="ihp_run_heat_above_nameplate",
            )
        drawn = electricity_kwh_milli + aux_kwh_milli
        if drawn * 60 * 10_000 > MAX_NAMEPLATE_BP * int(unit["rated_power_kw"]) * (
            duration_minutes * 1_000
        ):
            raise errors.ValidationError(
                "input exceeds 120% of rated power over the run",
                code="ihp_run_input_above_nameplate",
            )
        clash = store.fetch_one(
            "SELECT code FROM ihp_runs WHERE unit_id = ?" " AND run_ref = ? AND status <> 'void'",
            (unit["id"], run_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"unit {unit_code} already has live run {clash['code']} for {run_ref}",
                code="ihp_run_duplicate_ref",
            )
        cop = cop_milli(heat_kwh_milli, electricity_kwh_milli, aux_kwh_milli)
        if cop is None:  # electricity is positive by range
            raise errors.ValidationError("input must be positive", code="ihp_run_input_invalid")
        return entity.create_row(
            store,
            actor,
            table="ihp_runs",
            label="performance run",
            values={
                "code": code,
                "unit_id": unit["id"],
                "run_ref": run_ref,
                "status": "recorded",
                "run_on": ran,
                "duration_minutes": duration_minutes,
                "source_temp_milli_c": source_temp_milli_c,
                "sink_temp_milli_c": sink_temp_milli_c,
                "heat_kwh_milli": heat_kwh_milli,
                "electricity_kwh_milli": electricity_kwh_milli,
                "aux_kwh_milli": aux_kwh_milli,
                "cop_milli": cop,
                "lift_milli_c": lift_milli_c(source_temp_milli_c, sink_temp_milli_c),
                "grade": efficiency_grade(cop),
                "result": derive_result(heat_kwh_milli, drawn, int(unit["min_cop_milli"])),
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="ihprun.add",
            entity="ihp_run",
            detail=f"{unit_code} {run_ref} cop {cop}",
            present_row=lambda s, c: get_run(s, c),
        )


def set_run_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, RUN_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = run_row(store, code)
        entity.check_transition(
            "performance run", code, str(row["status"]), target, RUN_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row, "created_by", actor, "performance run", code, "recorded", "verify it"
            )
            if day < str(row["run_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes run_on {row['run_on']}",
                    code="ihp_run_verified_before_run",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ihp_runs",
            label="performance run",
            row=row,
            target=target,
            transitions=RUN_TRANSITIONS,
            audit_action="ihprun.status",
            entity="ihp_run",
            extra=extra,
        )
        return get_run(store, code)


def pass_share_bp(runs: list[Payload]) -> int | None:
    """Share of listed runs that passed, in bp."""
    passed = sum(1 for row in runs if row["result"] == "pass")
    return ratio_bp(passed, len(runs))
