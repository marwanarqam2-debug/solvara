"""Clinker batches: one production day, judged on its carbon.

A batch is one day on one active kiln line drawing on one
approved alternative-fuel lot of the same line: raw meal in,
clinker out, electric and thermal energy, alternative fuel
burned, and the three carbon dioxide streams cement actually
has -- process emissions from calcining limestone, fuel
emissions, and electricity emissions. Total emissions, carbon
intensity per tonne of clinker, electric share of heat input,
specific electric energy and a low-carbon / transitional /
conventional / off-spec grade are derived, never typed; the
pass/fail result is derived against the line's two promises
(maximum intensity, minimum electric share) compared exactly,
so a batch a hair over the cap fails even when the rounded
intensity would read as meeting it. Off-spec clinker (free
lime or alite outside the quality window) fails whatever its
carbon says. Output and electricity are capped against the
nameplate day, alternative fuel against the lot's usable
quantity, and burning temperature against the line's ceiling,
so a meter error cannot register a miracle. One live batch
reference per line. Verification is second-person; a recorded
batch may be voided, a verified one is the record.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import gck_fuel as fuel
from solvara import gck_lines as lines
from solvara.entity_setters import verified_status_setter
from solvara.gck_lines import require_range
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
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
list_batches = entity.presenting_lister(
    "list_batches",
    _SELECT,
    _SPEC,
    "gck_clinker_batches.produced_on, gck_clinker_batches.code",
    (
        ("line_code", "gck_kiln_lines.code", validate.optional_code),
        ("fuel_lot_code", "gck_fuel_lots.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "grade",
            "gck_clinker_batches.grade",
            validate.choice_filter(GRADES, "grade"),
        ),
        (
            "result",
            "gck_clinker_batches.result",
            validate.choice_filter(RESULTS, "result"),
        ),
        (
            "status",
            "gck_clinker_batches.status",
            validate.choice_filter(BATCH_STATUSES, "status"),
        ),
    ),
    get_batch,
)


def add_batch(
    store: Store,
    actor: str,
    *,
    code: str,
    line_code: str,
    fuel_lot_code: str,
    batch_ref: str,
    produced_on: str,
    clinker_kg_milli: int,
    raw_meal_kg_milli: int,
    electricity_kwh_milli: int,
    thermal_kwh_milli: int,
    alt_fuel_kg_milli: int,
    process_co2_kg_milli: int,
    fuel_co2_kg_milli: int,
    electricity_co2_kg_milli: int,
    free_lime_bp: int,
    c3s_bp: int,
    burning_temp_milli_c: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    batch_ref = validate.require_code(batch_ref, "batch_ref")
    produced = parse_day(produced_on, "produced_on").isoformat()
    require_range("clinker_kg_milli", clinker_kg_milli, 1, 100_000_000_000)
    require_range("raw_meal_kg_milli", raw_meal_kg_milli, 1, 200_000_000_000)
    require_range("electricity_kwh_milli", electricity_kwh_milli, 0, 100_000_000_000)
    require_range("thermal_kwh_milli", thermal_kwh_milli, 0, 100_000_000_000)
    require_range("alt_fuel_kg_milli", alt_fuel_kg_milli, 0, 100_000_000_000)
    require_range("process_co2_kg_milli", process_co2_kg_milli, 0, 100_000_000_000)
    require_range("fuel_co2_kg_milli", fuel_co2_kg_milli, 0, 100_000_000_000)
    require_range("electricity_co2_kg_milli", electricity_co2_kg_milli, 0, 100_000_000_000)
    require_range("free_lime_bp", free_lime_bp, 0, 10_000)
    require_range("c3s_bp", c3s_bp, 0, 10_000)
    require_range("burning_temp_milli_c", burning_temp_milli_c, 1_000_000, 1_650_000)
    if clinker_kg_milli > raw_meal_kg_milli:
        raise errors.ValidationError(
            "clinker_kg_milli exceeds raw_meal_kg_milli",
            code="gck_batch_clinker_above_meal",
        )
    if clinker_kg_milli * 10_000 > MAX_YIELD_BP * raw_meal_kg_milli:
        raise errors.ValidationError(
            f"yield is {yield_bp(clinker_kg_milli, raw_meal_kg_milli)} bp of raw meal,"
            f" above the {MAX_YIELD_BP} bp cap",
            code="gck_batch_yield_high",
        )
    if electricity_kwh_milli + thermal_kwh_milli == 0:
        raise errors.ValidationError(
            "a clinker batch needs electric or thermal heat input",
            code="gck_batch_no_heat_input",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        line = lines.require_active_line(store, line_code)
        lot = fuel.require_active_lot(store, fuel_lot_code)
        if int(lot["line_id"]) != int(line["id"]):
            raise errors.ValidationError(
                f"fuel lot {fuel_lot_code} belongs to line {lot['line_code']}," f" not {line_code}",
                code="gck_batch_lot_line_mismatch",
            )
        if produced < str(line["commissioned_on"]):
            raise errors.ValidationError(
                f"produced_on {produced} precedes line {line_code}'s"
                f" commissioned_on {line['commissioned_on']}",
                code="gck_batch_before_line",
            )
        if produced < str(lot["received_on"]):
            raise errors.ValidationError(
                f"produced_on {produced} precedes lot {fuel_lot_code}'s"
                f" received_on {lot['received_on']}",
                code="gck_batch_before_lot",
            )
        usable = fuel.usable_kg_milli(
            int(lot["quantity_kg_milli"]), int(lot["moisture_bp"]), int(lot["ash_bp"])
        )
        if alt_fuel_kg_milli > usable:
            raise errors.ValidationError(
                f"alt_fuel_kg_milli {alt_fuel_kg_milli} exceeds lot"
                f" {fuel_lot_code}'s usable quantity {usable}",
                code="gck_batch_fuel_above_lot",
            )
        if burning_temp_milli_c > int(line["max_burning_temp_milli_c"]):
            raise errors.ValidationError(
                f"burning_temp_milli_c {burning_temp_milli_c} exceeds line"
                f" {line_code}'s ceiling {line['max_burning_temp_milli_c']}",
                code="gck_batch_temp_above_line",
            )
        # Nameplate caps, exact: a batch is one production day.
        if (
            clinker_kg_milli * 10_000
            > MAX_NAMEPLATE_BP * int(line["rated_clinker_tpd"]) * 1_000_000
        ):
            raise errors.ValidationError(
                "clinker_kg_milli exceeds 120% of rated daily output",
                code="gck_batch_output_above_nameplate",
            )
        if electricity_kwh_milli * 10_000 > MAX_NAMEPLATE_BP * int(line["rated_power_kw"]) * 24_000:
            raise errors.ValidationError(
                "electricity_kwh_milli exceeds 120% of rated power over a day",
                code="gck_batch_electricity_above_nameplate",
            )
        clash = store.fetch_one(
            "SELECT code FROM gck_clinker_batches WHERE line_id = ?"
            " AND batch_ref = ? AND status <> 'void'",
            (line["id"], batch_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"line {line_code} already has live batch {clash['code']} for {batch_ref}",
                code="gck_batch_duplicate_ref",
            )
        total_co2 = process_co2_kg_milli + fuel_co2_kg_milli + electricity_co2_kg_milli
        intensity = carbon_intensity_milli_kg_t(total_co2, clinker_kg_milli)
        grade = derive_grade(intensity, free_lime_bp, c3s_bp)
        return entity.create_row(
            store,
            actor,
            table="gck_clinker_batches",
            label="clinker batch",
            values={
                "code": code,
                "line_id": line["id"],
                "fuel_lot_id": lot["id"],
                "batch_ref": batch_ref,
                "status": "recorded",
                "produced_on": produced,
                "clinker_kg_milli": clinker_kg_milli,
                "raw_meal_kg_milli": raw_meal_kg_milli,
                "electricity_kwh_milli": electricity_kwh_milli,
                "thermal_kwh_milli": thermal_kwh_milli,
                "alt_fuel_kg_milli": alt_fuel_kg_milli,
                "process_co2_kg_milli": process_co2_kg_milli,
                "fuel_co2_kg_milli": fuel_co2_kg_milli,
                "electricity_co2_kg_milli": electricity_co2_kg_milli,
                "total_co2_kg_milli": total_co2,
                "carbon_intensity_milli_kg_t": intensity,
                "electric_share_bp": electric_share_bp(electricity_kwh_milli, thermal_kwh_milli),
                "free_lime_bp": free_lime_bp,
                "c3s_bp": c3s_bp,
                "burning_temp_milli_c": burning_temp_milli_c,
                "grade": grade,
                "result": derive_result(
                    grade=grade,
                    total_co2_kg_milli=total_co2,
                    clinker_kg_milli=clinker_kg_milli,
                    max_carbon_milli_kg_t=int(line["max_carbon_milli_kg_t"]),
                    electricity_kwh_milli=electricity_kwh_milli,
                    thermal_kwh_milli=thermal_kwh_milli,
                    min_electric_share_bp=int(line["min_electric_share_bp"]),
                ),
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="gckbatch.add",
            entity="gck_clinker_batch",
            detail=f"{line_code} {grade} {batch_ref}",
            present_row=lambda s, c: get_batch(s, c),
        )


set_batch_status = verified_status_setter(
    BATCH_STATUSES,
    lookup=batch_row,
    get_one=get_batch,
    transitions=BATCH_TRANSITIONS,
    table="gck_clinker_batches",
    label="clinker batch",
    entity="gck_clinker_batch",
    audit_action="gckbatch.status",
    anchor_column="produced_on",
    before_code="gck_batch_verified_before_produced",
)


def pass_share_bp(batches: list[Payload]) -> int | None:
    """Share of listed batches that passed, in bp."""
    passed = sum(1 for row in batches if row["result"] == "pass")
    return ratio_bp(passed, len(batches))
