"""Production runs: one dated electrolysis period on one stack.

A run is one production period at one active platform on one
approved electrolyser stack allocated to that platform.
Electrical energy in may not exceed the stack's rated power over
the run's duration, the hydrogen rate may not exceed the
platform's ceiling, export pressure may not exceed the
platform's ceiling, exported hydrogen may not exceed produced,
seawater intake must at least cover the stoichiometric water
the hydrogen came from, and efficiency may not exceed unity --
each compared exactly, so a run a hair over a limit fails the
gate even when the rounded derived figure would read as meeting
it. Efficiency is hydrogen LHV energy out (33.33 kWh per
kilogram) over electricity in; specific energy, export share,
seawater intake per kilogram and the A/B/C/D efficiency grade
are derived from the measured evidence, never typed. The
pass/fail result is derived against the platform's promises --
minimum efficiency and minimum purity -- with efficiency
compared on the exact ratio, not the rounded figure. One live
run reference per platform. Verification is second-person; a
recorded run may be voided, a verified one is the record.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, validate
from solvara import ohp_platforms as platforms
from solvara import ohp_stacks as stacks
from solvara.entity_decisions import DatedDecision, dated_status_setter
from solvara.ohp_platforms import require_range
from solvara.render import Payload
from solvara.report_rows import share_checker
from solvara.store import Store
from solvara.timeutil import parse_day

from solvara.ohp_runs_records import (
    RUN_STATUSES as RUN_STATUSES,
    RUN_TRANSITIONS as RUN_TRANSITIONS,
    RESULTS as RESULTS,
    EFFICIENCY_GRADES as EFFICIENCY_GRADES,
    EFFICIENCY_GRADE_FLOORS as EFFICIENCY_GRADE_FLOORS,
    LHV_CENTI_KWH_PER_KG as LHV_CENTI_KWH_PER_KG,
    MIN_INTAKE_M3_KG_MILLI as MIN_INTAKE_M3_KG_MILLI,
    _SELECT as _SELECT,
    _SPEC as _SPEC,
    run_row as run_row,
    efficiency_bp as efficiency_bp,
    specific_energy_kwh_kg_milli as specific_energy_kwh_kg_milli,
    export_share_bp as export_share_bp,
    intake_m3_kg_milli as intake_m3_kg_milli,
    efficiency_grade as efficiency_grade,
    derive_result as derive_result,
    present_run as present_run,
    get_run as get_run,
    list_runs as list_runs,
)


def add_run(
    store: Store,
    actor: str,
    *,
    code: str,
    platform_code: str,
    stack_code: str,
    run_ref: str,
    produced_on: str,
    duration_hours: int,
    energy_input_mwh_milli: int,
    seawater_intake_m3_milli: int,
    h2_produced_kg_milli: int,
    h2_exported_kg_milli: int,
    purity_bp: int,
    export_pressure_bar_milli: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    run_ref = validate.require_code(run_ref, "run_ref")
    produced = parse_day(produced_on, "produced_on").isoformat()
    require_range("duration_hours", duration_hours, 1, 744)
    require_range("energy_input_mwh_milli", energy_input_mwh_milli, 1, 10**9)
    require_range("seawater_intake_m3_milli", seawater_intake_m3_milli, 0, 10**9)
    require_range("h2_produced_kg_milli", h2_produced_kg_milli, 1, 10**9)
    require_range("h2_exported_kg_milli", h2_exported_kg_milli, 0, 10**9)
    require_range("purity_bp", purity_bp, 0, 10_000)
    require_range("export_pressure_bar_milli", export_pressure_bar_milli, 0, 500_000)
    if h2_exported_kg_milli > h2_produced_kg_milli:
        raise errors.ValidationError(
            "h2_exported_kg_milli exceeds h2_produced_kg_milli;"
            " a platform cannot export hydrogen it did not make",
            code="ohp_run_exported_above_produced",
        )
    if h2_produced_kg_milli * LHV_CENTI_KWH_PER_KG > energy_input_mwh_milli * 100_000:
        raise errors.ValidationError(
            "hydrogen LHV energy exceeds the electrical energy in;"
            " efficiency above unity is not electrolysis",
            code="ohp_run_efficiency_above_unity",
        )
    if seawater_intake_m3_milli * 1_000 < MIN_INTAKE_M3_KG_MILLI * h2_produced_kg_milli:
        raise errors.ValidationError(
            "seawater_intake_m3_milli is below the stoichiometric water"
            " the hydrogen was split from",
            code="ohp_run_intake_below_stoichiometric",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        platform = platforms.require_active_platform(store, platform_code)
        stack = stacks.require_approved_stack(store, stack_code)
        if int(stack["platform_id"]) != int(platform["id"]):
            raise errors.ValidationError(
                f"electrolyser stack {stack_code} is not installed on" f" platform {platform_code}",
                code="ohp_run_stack_platform_mismatch",
            )
        if produced < str(platform["commissioned_on"]):
            raise errors.ValidationError(
                f"produced_on {produced} precedes platform {platform_code}'s"
                f" commissioned_on {platform['commissioned_on']}",
                code="ohp_run_before_platform",
            )
        if produced < str(stack["installed_on"]):
            raise errors.ValidationError(
                f"produced_on {produced} precedes stack {stack_code}'s"
                f" installed_on {stack['installed_on']}",
                code="ohp_run_before_stack",
            )
        # Rated power is milli-MW, numerically kW; energy in is
        # milli-MWh, numerically kWh: the product is exact.
        if energy_input_mwh_milli > int(stack["rated_power_mw_milli"]) * duration_hours:
            raise errors.ValidationError(
                f"energy {energy_input_mwh_milli} milli-MWh over {duration_hours}"
                f" hours exceeds stack {stack_code}'s rated power"
                f" {stack['rated_power_mw_milli']} milli-MW",
                code="ohp_run_above_rated_power",
            )
        if h2_produced_kg_milli * 24 > int(platform["max_h2_rate_kg_day_milli"]) * (duration_hours):
            raise errors.ValidationError(
                f"hydrogen rate over {duration_hours} hours exceeds platform"
                f" {platform_code}'s ceiling"
                f" {platform['max_h2_rate_kg_day_milli']} milli-kg/day",
                code="ohp_run_above_rate_ceiling",
            )
        if export_pressure_bar_milli > int(platform["max_export_pressure_bar_milli"]):
            raise errors.ValidationError(
                f"export pressure {export_pressure_bar_milli} milli-bar exceeds"
                f" platform {platform_code}'s ceiling"
                f" {platform['max_export_pressure_bar_milli']} milli-bar",
                code="ohp_run_pressure_above_ceiling",
            )
        clash = store.fetch_one(
            "SELECT code FROM ohp_runs WHERE platform_id = ?"
            " AND run_ref = ? AND status <> 'void'",
            (platform["id"], run_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"platform {platform_code} already has live run" f" {clash['code']} for {run_ref}",
                code="ohp_run_duplicate_ref",
            )
        efficiency = efficiency_bp(h2_produced_kg_milli, energy_input_mwh_milli)
        grade = efficiency_grade(efficiency)
        return entity.create_row(
            store,
            actor,
            table="ohp_runs",
            label="production run",
            values={
                "code": code,
                "platform_id": platform["id"],
                "stack_id": stack["id"],
                "run_ref": run_ref,
                "status": "recorded",
                "produced_on": produced,
                "duration_hours": duration_hours,
                "energy_input_mwh_milli": energy_input_mwh_milli,
                "seawater_intake_m3_milli": seawater_intake_m3_milli,
                "h2_produced_kg_milli": h2_produced_kg_milli,
                "h2_exported_kg_milli": h2_exported_kg_milli,
                "purity_bp": purity_bp,
                "export_pressure_bar_milli": export_pressure_bar_milli,
                "efficiency_bp": efficiency,
                "specific_energy_kwh_kg_milli": specific_energy_kwh_kg_milli(
                    energy_input_mwh_milli, h2_produced_kg_milli
                ),
                "export_share_bp": export_share_bp(h2_exported_kg_milli, h2_produced_kg_milli),
                "intake_m3_kg_milli": intake_m3_kg_milli(
                    seawater_intake_m3_milli, h2_produced_kg_milli
                ),
                "efficiency_grade": grade,
                "result": derive_result(
                    h2_produced_kg_milli,
                    energy_input_mwh_milli,
                    purity_bp,
                    int(platform["min_efficiency_bp"]),
                    int(platform["min_purity_bp"]),
                ),
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="ohprun.add",
            entity="ohp_run",
            detail=f"{platform_code} {run_ref} grade {grade}",
            present_row=lambda s, c: get_run(s, c),
        )


_RUN_DECISION = DatedDecision(
    anchor_column="produced_on",
    audit_action="ohprun.status",
    before_code="ohp_run_verified_before_production",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="ohp_run",
    label="production run",
    message="production run {code} was recorded by {actor};" " a second person must verify it",
    on_column="verified_on",
    table="ohp_runs",
    transitions=RUN_TRANSITIONS,
)


set_run_status = dated_status_setter(
    RUN_STATUSES, lookup=run_row, get_one=get_run, decision=_RUN_DECISION
)


pass_share_bp = share_checker("result", "pass")
