"""Clinker batches: one production day, judged on its carbon.

Split from ``gck_batches`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``gck_batches``, which
import surface.
"""

from __future__ import annotations

from solvara import entity
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import half_up_div, ratio_bp

BATCH_STATUSES = ("recorded", "verified", "void")
BATCH_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
RESULTS = ("pass", "fail")
GRADES = ("low_carbon", "transitional", "conventional", "off_spec")
# Grade ceilings, milli-kg CO2 per tonne of clinker, inclusive.
# Conventional Portland clinker sits near 850 kg/t; process
# emissions alone are roughly 520 kg/t, so low-carbon means the
# raw meal itself was partly decarbonated feed.
GRADE_CEILINGS = (("low_carbon", 300_000), ("transitional", 550_000))
# Clinker quality window: free lime above 2% or alite (C3S)
# outside 45-75% is off-spec whatever the carbon intensity.
MAX_FREE_LIME_BP = 200
C3S_WINDOW_BP = (4_500, 7_500)
# Raw meal to clinker mass yield cap: calcination drives off
# roughly a third of the meal as carbon dioxide and water.
MAX_YIELD_BP = 7_500
# Output or electricity above 120% of the nameplate day is a
# metering error, not production.
MAX_NAMEPLATE_BP = 12_000

_SELECT = (
    "SELECT gck_clinker_batches.*, gck_kiln_lines.code AS line_code,"
    " gck_fuel_lots.code AS fuel_lot_code, sites.code AS site_code"
    " FROM gck_clinker_batches"
    " JOIN gck_kiln_lines ON gck_kiln_lines.id = gck_clinker_batches.line_id"
    " JOIN gck_fuel_lots ON gck_fuel_lots.id = gck_clinker_batches.fuel_lot_id"
    " JOIN sites ON sites.id = gck_kiln_lines.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("line", "line_code"),
    ("fuel_lot", "fuel_lot_code"),
    ("site", "site_code"),
    "batch_ref",
    "status",
    "produced_on",
    "clinker_kg_milli",
    entity.kg_field("clinker_kg", "clinker_kg_milli"),
    "raw_meal_kg_milli",
    "electricity_kwh_milli",
    "thermal_kwh_milli",
    "alt_fuel_kg_milli",
    "process_co2_kg_milli",
    "fuel_co2_kg_milli",
    "electricity_co2_kg_milli",
    "total_co2_kg_milli",
    "carbon_intensity_milli_kg_t",
    entity.milli_field("carbon_intensity_kg_t", "carbon_intensity_milli_kg_t"),
    "electric_share_bp",
    entity.bp_field("electric_share_percent", "electric_share_bp"),
    "free_lime_bp",
    "c3s_bp",
    "burning_temp_milli_c",
    entity.milli_field("burning_temp_c", "burning_temp_milli_c"),
    "grade",
    "result",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
batch_row = entity.row_lookup(
    _SELECT, "gck_clinker_batches", "clinker batch", "gck_batch_not_found"
)


def carbon_intensity_milli_kg_t(total_co2_kg_milli: int, clinker_kg_milli: int) -> int:
    """Total CO2 per tonne of clinker, milli-kg/t."""
    return half_up_div(total_co2_kg_milli * 1_000_000, clinker_kg_milli)


def electric_share_bp(electricity_kwh_milli: int, thermal_kwh_milli: int) -> int:
    """Electric share of total heat input, in bp."""
    return ratio_bp(electricity_kwh_milli, electricity_kwh_milli + thermal_kwh_milli) or 0


def specific_kwh_t_milli(electricity_kwh_milli: int, clinker_kg_milli: int) -> int:
    """Electric energy per tonne of clinker, milli-kWh/t."""
    return half_up_div(electricity_kwh_milli * 1_000_000, clinker_kg_milli)


def yield_bp(clinker_kg_milli: int, raw_meal_kg_milli: int) -> int:
    """Clinker mass yield from raw meal, in bp."""
    return ratio_bp(clinker_kg_milli, raw_meal_kg_milli) or 0


def derive_grade(intensity_milli_kg_t: int, free_lime_bp: int, c3s_bp: int) -> str:
    """Grade from intensity, with the quality window overriding."""
    if free_lime_bp > MAX_FREE_LIME_BP or not C3S_WINDOW_BP[0] <= c3s_bp <= C3S_WINDOW_BP[1]:
        return "off_spec"
    for grade, ceiling in GRADE_CEILINGS:
        if intensity_milli_kg_t <= ceiling:
            return grade
    return "conventional"


def derive_result(
    *,
    grade: str,
    total_co2_kg_milli: int,
    clinker_kg_milli: int,
    max_carbon_milli_kg_t: int,
    electricity_kwh_milli: int,
    thermal_kwh_milli: int,
    min_electric_share_bp: int,
) -> str:
    """Pass/fail against both line promises, compared exactly."""
    if grade == "off_spec":
        return "fail"
    if total_co2_kg_milli * 1_000_000 > max_carbon_milli_kg_t * clinker_kg_milli:
        return "fail"
    drawn = electricity_kwh_milli + thermal_kwh_milli
    return "pass" if electricity_kwh_milli * 10_000 >= min_electric_share_bp * drawn else "fail"


def present_batch(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["specific_kwh_t_milli"] = specific_kwh_t_milli(
        int(row["electricity_kwh_milli"]), int(row["clinker_kg_milli"])
    )
    presented["yield_bp"] = yield_bp(int(row["clinker_kg_milli"]), int(row["raw_meal_kg_milli"]))
    presented["passed"] = row["result"] == "pass"
    return presented


get_batch = entity.derived_presenter(batch_row, present_batch)
