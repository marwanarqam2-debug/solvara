"""Production runs: one dated electrolysis period on one stack.

Split from ``ohp_runs`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``ohp_runs``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.render import Payload
from solvara.store import Row, Store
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
