"""Receiver thermal-stress checks and flux maps for a CSP tower.

Split from ``cspt_checks`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``cspt_checks``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import ratio_bp

STRESS_METHODS = ("thermography", "strain_gauge", "ultrasonic", "visual")
RESULTS = ("pass", "conditional", "fail")
CHECK_STATUSES = ("recorded", "verified", "void")
CHECK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": ("void",),
    "void": (),
}
PASS_STRAIN_BP = 8000
PASS_UNIFORMITY_BP = 7000
PASS_SPILLAGE_BP = 1000
CONDITIONAL_SPILLAGE_BP = 2500

_STRESS_SELECT = (
    "SELECT cspt_stress_checks.*, cspt_towers.code AS tower_code,"
    " csp_receivers.code AS receiver_code"
    " FROM cspt_stress_checks"
    " JOIN cspt_towers ON cspt_towers.id = cspt_stress_checks.tower_id"
    " JOIN csp_receivers ON csp_receivers.id = cspt_towers.receiver_id"
)
_STRESS_SPEC: entity.Spec = (
    "code",
    ("tower", "tower_code"),
    ("receiver", "receiver_code"),
    "panel_ref",
    "method",
    "checked_on",
    "next_due_on",
    "peak_temp_tenths_c",
    entity.tenths_field("peak_temp_c", "peak_temp_tenths_c"),
    "delta_temp_tenths_c",
    "strain_micro",
    "allowable_strain_micro",
    "cycle_count",
    "result",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
stress_row = entity.row_lookup(
    _STRESS_SELECT,
    "cspt_stress_checks",
    "receiver stress check",
    "cspt_stress_not_found",
)

_FLUX_SELECT = (
    "SELECT cspt_flux_maps.*, cspt_towers.code AS tower_code,"
    " cspt_towers.max_flux_kw_m2 AS max_flux_kw_m2,"
    " cspt_towers.design_flux_kw_m2 AS design_flux_kw_m2"
    " FROM cspt_flux_maps"
    " JOIN cspt_towers ON cspt_towers.id = cspt_flux_maps.tower_id"
)
_FLUX_SPEC: entity.Spec = (
    "code",
    ("tower", "tower_code"),
    "mapped_on",
    "expires_on",
    "dni_w_m2",
    "peak_flux_kw_m2",
    "mean_flux_kw_m2",
    "design_flux_kw_m2",
    "max_flux_kw_m2",
    "uniformity_bp",
    "spillage_bp",
    "aim_points_used",
    "result",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
flux_row = entity.row_lookup(_FLUX_SELECT, "cspt_flux_maps", "flux map", "cspt_flux_not_found")


def present_stress(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _STRESS_SPEC)
    presented["strain_bp"] = ratio_bp(int(row["strain_micro"]), int(row["allowable_strain_micro"]))
    presented["covers_tower"] = row["status"] == "verified" and row["result"] in (
        "pass",
        "conditional",
    )
    return presented


def present_flux(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _FLUX_SPEC)
    presented["peak_to_mean_bp"] = ratio_bp(
        int(row["peak_flux_kw_m2"]), int(row["mean_flux_kw_m2"])
    )
    presented["flux_headroom_kw_m2"] = int(row["max_flux_kw_m2"]) - int(row["peak_flux_kw_m2"])
    presented["covers_tower"] = row["status"] == "verified" and row["result"] == "pass"
    return presented


get_stress = entity.derived_presenter(stress_row, present_stress)
get_flux = entity.derived_presenter(flux_row, present_flux)
list_stress = entity.presenting_lister(
    "list_stress",
    _STRESS_SELECT,
    _STRESS_SPEC,
    "cspt_stress_checks.checked_on, cspt_stress_checks.code",
    (
        ("tower_code", "cspt_towers.code", validate.optional_code),
        ("method", "cspt_stress_checks.method", validate.choice_filter(STRESS_METHODS, "method")),
        ("result", "cspt_stress_checks.result", validate.choice_filter(RESULTS, "result")),
        ("status", "cspt_stress_checks.status", validate.choice_filter(CHECK_STATUSES, "status")),
    ),
    get_stress,
)
list_flux = entity.presenting_lister(
    "list_flux",
    _FLUX_SELECT,
    _FLUX_SPEC,
    "cspt_flux_maps.mapped_on, cspt_flux_maps.code",
    (
        ("tower_code", "cspt_towers.code", validate.optional_code),
        ("result", "cspt_flux_maps.result", validate.choice_filter(RESULTS, "result")),
        ("status", "cspt_flux_maps.status", validate.choice_filter(CHECK_STATUSES, "status")),
    ),
    get_flux,
)


def _range(label: str, value: int, low: int, high: int) -> None:
    if not low <= value <= high:
        raise errors.ValidationError(
            f"{label} must be between {low} and {high}",
            code=f"cspt_{label}_out_of_range",
        )


def _not_before_commissioned(tower: Row, day: str, label: str) -> None:
    if day < str(tower["commissioned_on"]):
        raise errors.ValidationError(
            f"{label} {day} precedes tower commissioned_on" f" {tower['commissioned_on']}",
            code=f"cspt_{label}_before_commissioned",
        )
