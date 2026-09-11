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

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, validate
from solvara import gck_fuel as fuel
from solvara import gck_lines as lines
from solvara.entity_setters import verified_status_setter
from solvara.gck_lines import require_range
from solvara.render import Payload
from solvara.report_rows import share_checker
from solvara.store import Store
from solvara.timeutil import parse_day

from solvara.gck_batches_records import (
    BATCH_STATUSES as BATCH_STATUSES,
    BATCH_TRANSITIONS as BATCH_TRANSITIONS,
    RESULTS as RESULTS,
    GRADES as GRADES,
    GRADE_CEILINGS as GRADE_CEILINGS,
    MAX_FREE_LIME_BP as MAX_FREE_LIME_BP,
    C3S_WINDOW_BP as C3S_WINDOW_BP,
    MAX_YIELD_BP as MAX_YIELD_BP,
    MAX_NAMEPLATE_BP as MAX_NAMEPLATE_BP,
    _SELECT as _SELECT,
    _SPEC as _SPEC,
    batch_row as batch_row,
    carbon_intensity_milli_kg_t as carbon_intensity_milli_kg_t,
    electric_share_bp as electric_share_bp,
    specific_kwh_t_milli as specific_kwh_t_milli,
    yield_bp as yield_bp,
    derive_grade as derive_grade,
    derive_result as derive_result,
    present_batch as present_batch,
    get_batch as get_batch,
)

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


pass_share_bp = share_checker("result", "pass")
