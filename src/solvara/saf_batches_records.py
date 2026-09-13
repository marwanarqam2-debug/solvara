"""SAF fuel batches: what a synthesis train actually produced.

Split from ``saf_batches`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``saf_batches``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.saf_trains import route_blend_cap_bp
from solvara.units import half_up_div, ratio_bp

BATCH_STATUSES = ("recorded", "verified", "void")
BATCH_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
GRADES = ("certified", "blend_only", "off_spec")
RESULTS = ("pass", "fail")
# Blend share cap each grade may enter Jet A at, bp.
GRADE_BLEND_CAP_BP = {"certified": 5_000, "blend_only": 3_000, "off_spec": 0}
# (grade, min aromatics bp, max aromatics bp, max sulphur
# milli-ppm, max freeze milli-C, min flash milli-C, min density,
# max density, max water bp, max carbon intensity), best first.
GRADE_THRESHOLDS: tuple[tuple[str, int, int, int, int, int, int, int, int, int], ...] = (
    ("certified", 800, 2_500, 15_000, -47_000, 38_000, 730_000, 770_000, 200, 30_000),
    ("blend_only", 0, 3_000, 50_000, -40_000, 35_000, 720_000, 780_000, 500, 50_000),
)
# A synthesis train cannot turn more than 95% of feedstock mass
# into jet-range product; beyond it the masses are misstated.
MAX_YIELD_BP = 9_500

_SELECT = (
    "SELECT saf_batches.*, saf_trains.code AS train_code,"
    " saf_trains.route AS route,"
    " saf_trains.min_yield_bp AS min_yield_bp,"
    " saf_feedstock_lots.code AS lot_code,"
    " sites.code AS site_code"
    " FROM saf_batches"
    " JOIN saf_trains ON saf_trains.id = saf_batches.train_id"
    " JOIN saf_feedstock_lots"
    "   ON saf_feedstock_lots.id = saf_batches.lot_id"
    " JOIN sites ON sites.id = saf_trains.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("train", "train_code"),
    ("lot", "lot_code"),
    ("site", "site_code"),
    "route",
    "batch_ref",
    "status",
    "produced_on",
    "input_kg_milli",
    "output_kg_milli",
    "energy_kwh_milli",
    "aromatics_bp",
    entity.bp_field("aromatics_percent", "aromatics_bp"),
    "sulphur_milli_ppm",
    "freeze_milli_c",
    entity.milli_field("freeze_c", "freeze_milli_c"),
    "flash_milli_c",
    entity.milli_field("flash_c", "flash_milli_c"),
    "density_milli_kg_m3",
    "water_bp",
    "carbon_intensity_milli_g_mj",
    "yield_bp",
    entity.bp_field("yield_percent", "yield_bp"),
    "min_yield_bp",
    "grade",
    "blend_bp",
    entity.bp_field("blend_percent", "blend_bp"),
    "result",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
batch_row = entity.row_lookup(_SELECT, "saf_batches", "SAF batch", "saf_batch_not_found")


def derive_grade(
    aromatics_bp: int,
    sulphur_milli_ppm: int,
    freeze_milli_c: int,
    flash_milli_c: int,
    density_milli_kg_m3: int,
    water_bp: int,
    carbon_intensity_milli_g_mj: int,
) -> str:
    """Certified / blend-only / off-spec from the measured fuel.

    Every threshold of a grade must hold; fuel strong on
    aromatics but freezing warm grades by its weakest figure.
    """
    for (
        grade,
        min_aromatics,
        max_aromatics,
        max_sulphur,
        max_freeze,
        min_flash,
        min_density,
        max_density,
        max_water,
        max_carbon,
    ) in GRADE_THRESHOLDS:
        if (
            min_aromatics <= aromatics_bp <= max_aromatics
            and sulphur_milli_ppm <= max_sulphur
            and freeze_milli_c <= max_freeze
            and flash_milli_c >= min_flash
            and min_density <= density_milli_kg_m3 <= max_density
            and water_bp <= max_water
            and carbon_intensity_milli_g_mj <= max_carbon
        ):
            return grade
    return "off_spec"


def grade_blend_cap_bp(grade: str) -> int:
    """Blend share cap the grade may enter Jet A at, in bp."""
    return GRADE_BLEND_CAP_BP[validate.require_choice(grade, GRADES, "grade")]


def blend_eligible_bp(grade: str, route: str) -> int:
    """Derived blend eligibility: grade cap, route cap, lesser."""
    return min(grade_blend_cap_bp(grade), route_blend_cap_bp(route))


grade_rank = validate.choice_ranker(GRADES)


def yield_bp(output_kg_milli: int, input_kg_milli: int) -> int | None:
    """Output mass as bp of input mass."""
    return ratio_bp(output_kg_milli, input_kg_milli)


def specific_energy_milli_kwh_kg(energy_kwh_milli: int, output_kg_milli: int) -> int | None:
    """Energy per kilogram of fuel produced, milli-kWh/kg."""
    if output_kg_milli <= 0:
        return None
    return half_up_div(energy_kwh_milli * 1_000, output_kg_milli)
