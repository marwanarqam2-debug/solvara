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

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import ohp_platforms as platforms
from solvara import ohp_stacks as stacks
from solvara.ohp_platforms import require_range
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
# Efficiency grade floors, bp LHV, inclusive: A is solid-oxide
# territory, D is below any platform promise.
EFFICIENCY_GRADE_FLOORS = (("A", 7_200), ("B", 6_800), ("C", 6_200))
# Hydrogen LHV energy, centi-kWh per kilogram (33.33 kWh/kg):
# the one constant every derived figure here shares.
LHV_CENTI_KWH_PER_KG = 3_333
# Stoichiometric water per kilogram of hydrogen, milli-m3/kg:
# electrolysis splits nine kilograms of water per kilogram.
MIN_INTAKE_M3_KG_MILLI = 9

_SELECT = (
    "SELECT ohp_runs.*, ohp_platforms.code AS platform_code,"
    " ohp_stacks.code AS stack_code,"
    " ohp_stacks.grade AS stack_grade,"
    " ohp_stacks.technology AS technology,"
    " sites.code AS site_code"
    " FROM ohp_runs"
    " JOIN ohp_platforms ON ohp_platforms.id = ohp_runs.platform_id"
    " JOIN ohp_stacks ON ohp_stacks.id = ohp_runs.stack_id"
    " JOIN sites ON sites.id = ohp_platforms.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("platform", "platform_code"),
    ("stack", "stack_code"),
    ("site", "site_code"),
    "run_ref",
    "status",
    "produced_on",
    "duration_hours",
    "energy_input_mwh_milli",
    "seawater_intake_m3_milli",
    "h2_produced_kg_milli",
    "h2_exported_kg_milli",
    "purity_bp",
    "export_pressure_bar_milli",
    "efficiency_bp",
    "specific_energy_kwh_kg_milli",
    "export_share_bp",
    "intake_m3_kg_milli",
    "efficiency_grade",
    "stack_grade",
    "technology",
    "result",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
run_row = entity.row_lookup(_SELECT, "ohp_runs", "production run", "ohp_run_not_found")


def efficiency_bp(h2_produced_kg_milli: int, energy_input_mwh_milli: int) -> int:
    """LHV efficiency: hydrogen energy out over electricity in, bp.

    ``energy_input_mwh_milli`` is milli-MWh, numerically kWh.
    """
    return half_up_div(h2_produced_kg_milli * LHV_CENTI_KWH_PER_KG, energy_input_mwh_milli * 10)


def specific_energy_kwh_kg_milli(energy_input_mwh_milli: int, h2_produced_kg_milli: int) -> int:
    """Electricity per kilogram of hydrogen, milli-kWh/kg."""
    return half_up_div(energy_input_mwh_milli * 1_000_000, h2_produced_kg_milli)


def export_share_bp(h2_exported_kg_milli: int, h2_produced_kg_milli: int) -> int:
    """Share of produced hydrogen actually exported, bp."""
    share = ratio_bp(h2_exported_kg_milli, h2_produced_kg_milli)
    return share if share is not None else 0


def intake_m3_kg_milli(seawater_intake_m3_milli: int, h2_produced_kg_milli: int) -> int:
    """Seawater intake per kilogram of hydrogen, milli-m3/kg."""
    return half_up_div(seawater_intake_m3_milli * 1_000, h2_produced_kg_milli)


def efficiency_grade(efficiency_bp_value: int) -> str:
    """A/B/C/D from derived LHV efficiency; floors inclusive."""
    for grade, floor in EFFICIENCY_GRADE_FLOORS:
        if efficiency_bp_value >= floor:
            return grade
    return "D"


def derive_result(
    h2_produced_kg_milli: int,
    energy_input_mwh_milli: int,
    purity_bp: int,
    min_efficiency_bp: int,
    min_purity_bp: int,
) -> str:
    """Pass only inside both platform promises, efficiency compared
    on the exact ratio so rounding cannot manufacture a pass."""
    efficiency_ok = (
        h2_produced_kg_milli * LHV_CENTI_KWH_PER_KG
        >= min_efficiency_bp * energy_input_mwh_milli * 10
    )
    return "pass" if efficiency_ok and purity_bp >= min_purity_bp else "fail"


def present_run(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["h2_loss_kg_milli"] = int(row["h2_produced_kg_milli"]) - int(
        row["h2_exported_kg_milli"]
    )
    presented["passed"] = row["result"] == "pass"
    return presented


get_run = entity.derived_presenter(run_row, present_run)
list_runs = entity.presenting_lister(
    "list_runs",
    _SELECT,
    _SPEC,
    "ohp_runs.produced_on, ohp_runs.code",
    (
        ("platform_code", "ohp_platforms.code", validate.optional_code),
        ("stack_code", "ohp_stacks.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "efficiency_grade",
            "ohp_runs.efficiency_grade",
            validate.choice_filter(EFFICIENCY_GRADES, "efficiency_grade"),
        ),
        ("result", "ohp_runs.result", validate.choice_filter(RESULTS, "result")),
        ("status", "ohp_runs.status", validate.choice_filter(RUN_STATUSES, "status")),
    ),
    get_run,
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


def set_run_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, RUN_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = run_row(store, code)
        entity.check_transition("production run", code, str(row["status"]), target, RUN_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row, "created_by", actor, "production run", code, "recorded", "verify it"
            )
            if day < str(row["produced_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes produced_on {row['produced_on']}",
                    code="ohp_run_verified_before_production",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ohp_runs",
            label="production run",
            row=row,
            target=target,
            transitions=RUN_TRANSITIONS,
            audit_action="ohprun.status",
            entity="ohp_run",
            extra=extra,
        )
        return get_run(store, code)


def pass_share_bp(runs: list[Payload]) -> int | None:
    """Share of listed runs that met both promises, in bp."""
    passed = sum(1 for row in runs if row["result"] == "pass")
    return ratio_bp(passed, len(runs))
