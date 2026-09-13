"""SAF fuel batches: what a synthesis train actually produced.

A batch is one production run on one active train from one
approved feedstock lot at the same site. It states the input
and output mass (yield derived, never typed, and never above
the input), the energy spent (specific energy derived), and the
measured fuel specification: aromatics, sulphur, freeze point,
flash point, density, water and lifecycle carbon intensity.
The SAF grade is derived against fixed thresholds -- certified
product meets the tight band on every figure, blend-only
product the looser band, anything else is off-spec -- and the
blend eligibility is derived as the lesser of the grade cap and
the route cap, so off-spec fuel blends at zero whatever made
it. The pass/fail result is derived separately against the
train's own minimum yield: on-spec fuel from a train that
wasted its feedstock still fails. One live batch reference per
train. Verification is second-person; a recorded batch may be
voided, a verified one is the record.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, validate
from solvara import saf_feedstock as feedstock
from solvara import saf_trains as trains
from solvara.entity_setters import verified_status_setter
from solvara.render import Payload
from solvara.report_rows import share_checker
from solvara.saf_trains import require_range
from solvara.store import Row, Store
from solvara.timeutil import parse_day

from solvara.saf_batches_records import (
    BATCH_STATUSES as BATCH_STATUSES,
    BATCH_TRANSITIONS as BATCH_TRANSITIONS,
    GRADES as GRADES,
    RESULTS as RESULTS,
    GRADE_BLEND_CAP_BP as GRADE_BLEND_CAP_BP,
    GRADE_THRESHOLDS as GRADE_THRESHOLDS,
    MAX_YIELD_BP as MAX_YIELD_BP,
    _SELECT as _SELECT,
    _SPEC as _SPEC,
    batch_row as batch_row,
    derive_grade as derive_grade,
    grade_blend_cap_bp as grade_blend_cap_bp,
    blend_eligible_bp as blend_eligible_bp,
    grade_rank as grade_rank,
    yield_bp as yield_bp,
    specific_energy_milli_kwh_kg as specific_energy_milli_kwh_kg,
)


def derive_result(grade: str, batch_yield_bp: int, min_yield_bp: int) -> str:
    """Pass/fail against grade and the train's yield floor."""
    if validate.require_choice(grade, GRADES, "grade") == "off_spec":
        return "fail"
    if batch_yield_bp < min_yield_bp:
        return "fail"
    return "pass"


def present_batch(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["specific_energy_milli_kwh_kg"] = specific_energy_milli_kwh_kg(
        int(row["energy_kwh_milli"]), int(row["output_kg_milli"])
    )
    presented["passed"] = row["result"] == "pass"
    presented["blend_eligible"] = int(row["blend_bp"]) > 0
    return presented


get_batch = entity.derived_presenter(batch_row, present_batch)
list_batches = entity.presenting_lister(
    "list_batches",
    _SELECT,
    _SPEC,
    "saf_batches.produced_on, saf_batches.code",
    (
        ("train_code", "saf_trains.code", validate.optional_code),
        ("lot_code", "saf_feedstock_lots.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("grade", "saf_batches.grade", validate.choice_filter(GRADES, "grade")),
        ("result", "saf_batches.result", validate.choice_filter(RESULTS, "result")),
        (
            "status",
            "saf_batches.status",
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
    train_code: str,
    lot_code: str,
    batch_ref: str,
    produced_on: str,
    input_kg_milli: int,
    output_kg_milli: int,
    energy_kwh_milli: int,
    aromatics_bp: int,
    sulphur_milli_ppm: int,
    freeze_milli_c: int,
    flash_milli_c: int,
    density_milli_kg_m3: int,
    water_bp: int,
    carbon_intensity_milli_g_mj: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    batch_ref = validate.require_code(batch_ref, "batch_ref")
    produced = parse_day(produced_on, "produced_on").isoformat()
    require_range("input_kg_milli", input_kg_milli, 1, 100_000_000_000)
    require_range("output_kg_milli", output_kg_milli, 0, 100_000_000_000)
    require_range("energy_kwh_milli", energy_kwh_milli, 0, 100_000_000_000)
    require_range("aromatics_bp", aromatics_bp, 0, 10_000)
    require_range("sulphur_milli_ppm", sulphur_milli_ppm, 0, 10_000_000)
    require_range("freeze_milli_c", freeze_milli_c, -100_000, 0)
    require_range("flash_milli_c", flash_milli_c, 0, 200_000)
    require_range("density_milli_kg_m3", density_milli_kg_m3, 500_000, 1_000_000)
    require_range("water_bp", water_bp, 0, 10_000)
    require_range("carbon_intensity_milli_g_mj", carbon_intensity_milli_g_mj, 0, 200_000)
    if output_kg_milli > input_kg_milli:
        raise errors.ValidationError(
            "output_kg_milli exceeds input_kg_milli",
            code="saf_batch_output_above_input",
        )
    batch_yield = yield_bp(output_kg_milli, input_kg_milli) or 0
    if output_kg_milli * 10_000 > MAX_YIELD_BP * input_kg_milli:
        raise errors.ValidationError(
            f"yield is {batch_yield} bp of input mass, above the {MAX_YIELD_BP} bp cap",
            code="saf_batch_yield_high",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        train = trains.require_active_train(store, train_code)
        lot = feedstock.require_approved_lot(store, lot_code)
        if int(lot["site_id"]) != int(train["site_id"]):
            raise errors.ValidationError(
                f"feedstock lot {lot_code} is at site {lot['site_code']},"
                f" not train {train_code}'s site {train['site_code']}",
                code="saf_batch_lot_site_mismatch",
            )
        if produced < str(train["commissioned_on"]):
            raise errors.ValidationError(
                f"produced_on {produced} precedes train {train_code}'s"
                f" commissioned_on {train['commissioned_on']}",
                code="saf_batch_before_train",
            )
        if produced < str(lot["received_on"]):
            raise errors.ValidationError(
                f"produced_on {produced} precedes lot {lot_code}'s"
                f" received_on {lot['received_on']}",
                code="saf_batch_before_lot",
            )
        if input_kg_milli > int(lot["quantity_kg_milli"]):
            raise errors.ValidationError(
                f"input_kg_milli {input_kg_milli} exceeds lot {lot_code}'s"
                f" quantity {lot['quantity_kg_milli']}",
                code="saf_batch_input_above_lot",
            )
        clash = store.fetch_one(
            "SELECT code FROM saf_batches WHERE train_id = ?"
            " AND batch_ref = ? AND status <> 'void'",
            (train["id"], batch_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"train {train_code} already has live batch {clash['code']}" f" for {batch_ref}",
                code="saf_batch_duplicate_ref",
            )
        grade = derive_grade(
            aromatics_bp,
            sulphur_milli_ppm,
            freeze_milli_c,
            flash_milli_c,
            density_milli_kg_m3,
            water_bp,
            carbon_intensity_milli_g_mj,
        )
        return entity.create_row(
            store,
            actor,
            table="saf_batches",
            label="SAF batch",
            values={
                "code": code,
                "train_id": train["id"],
                "lot_id": lot["id"],
                "batch_ref": batch_ref,
                "status": "recorded",
                "produced_on": produced,
                "input_kg_milli": input_kg_milli,
                "output_kg_milli": output_kg_milli,
                "energy_kwh_milli": energy_kwh_milli,
                "aromatics_bp": aromatics_bp,
                "sulphur_milli_ppm": sulphur_milli_ppm,
                "freeze_milli_c": freeze_milli_c,
                "flash_milli_c": flash_milli_c,
                "density_milli_kg_m3": density_milli_kg_m3,
                "water_bp": water_bp,
                "carbon_intensity_milli_g_mj": carbon_intensity_milli_g_mj,
                "yield_bp": batch_yield,
                "grade": grade,
                "blend_bp": blend_eligible_bp(grade, str(train["route"])),
                "result": derive_result(grade, batch_yield, int(train["min_yield_bp"])),
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="safbatch.add",
            entity="saf_batch",
            detail=f"{train_code} {grade} {batch_ref}",
            present_row=lambda s, c: get_batch(s, c),
        )


set_batch_status = verified_status_setter(
    BATCH_STATUSES,
    lookup=batch_row,
    get_one=get_batch,
    transitions=BATCH_TRANSITIONS,
    table="saf_batches",
    label="SAF batch",
    entity="saf_batch",
    audit_action="safbatch.status",
    anchor_column="produced_on",
    before_code="saf_batch_verified_before_produced",
)


pass_share_bp = share_checker("result", "pass")
