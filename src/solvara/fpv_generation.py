"""Daily floating-array generation records.

One record per array per day, confirmed second-person then locked.
Exported energy may not exceed generated, and generated may not
exceed one day at the array's derived DC rating, so capacity
factor, specific yield and performance ratio against measured
irradiation are all derived from the register and cannot be
declared into existence.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.fpv_arrays import array_rated_w, require_active_array
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import half_up_div, ratio_bp, require_non_negative

GENERATION_STATUSES = ("draft", "confirmed", "locked")
GENERATION_TRANSITIONS = entity.CONFIRMED_LOCKED_LIFECYCLE

_GENERATION_SELECT = (
    "SELECT fpv_generation.*, fpv_arrays.code AS array_code,"
    " fpv_arrays.module_count AS module_count,"
    " fpv_arrays.module_rated_w AS module_rated_w,"
    " fpv_reservoirs.code AS reservoir_code FROM fpv_generation"
    " JOIN fpv_arrays ON fpv_arrays.id = fpv_generation.array_id"
    " JOIN fpv_reservoirs ON fpv_reservoirs.id = fpv_arrays.reservoir_id"
)
_GENERATION_SPEC: entity.Spec = (
    "code",
    ("array", "array_code"),
    ("reservoir", "reservoir_code"),
    "period_on",
    "generated_wh",
    entity.kwh_field("generated_kwh", "generated_wh"),
    "exported_wh",
    entity.kwh_field("exported_kwh", "exported_wh"),
    "irradiation_wh_m2",
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
generation_row = entity.row_lookup(_GENERATION_SELECT, "fpv_generation", "generation record")


def present_generation(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _GENERATION_SPEC)
    rated = int(row["module_count"]) * int(row["module_rated_w"])
    generated = int(row["generated_wh"])
    presented["array_rated_power_w"] = rated
    presented["house_load_wh"] = generated - int(row["exported_wh"])
    presented["export_share_bp"] = ratio_bp(int(row["exported_wh"]), generated)
    presented["capacity_factor_bp"] = ratio_bp(generated, rated * 24)
    presented["specific_yield_wh_per_kw"] = half_up_div(generated * 1000, rated)
    irradiation = int(row["irradiation_wh_m2"])
    # PR = specific yield / reference yield from irradiation.
    presented["performance_ratio_bp"] = (
        None if irradiation == 0 else ratio_bp(generated * 1000, rated * irradiation)
    )
    return presented


get_generation = entity.derived_presenter(generation_row, present_generation)
list_generation = entity.presenting_lister(
    "list_generation",
    _GENERATION_SELECT,
    _GENERATION_SPEC,
    "fpv_generation.period_on, fpv_generation.code",
    (
        ("array_code", "fpv_arrays.code", validate.optional_code),
        (
            "reservoir_code",
            "fpv_reservoirs.code",
            validate.optional_code,
        ),
        (
            "status",
            "fpv_generation.status",
            validate.choice_filter(GENERATION_STATUSES, "status"),
        ),
    ),
    get_generation,
)


def add_generation(
    store: Store,
    actor: str,
    *,
    code: str,
    array_code: str,
    period_on: str,
    generated_wh: int,
    exported_wh: int,
    irradiation_wh_m2: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(period_on, "period_on").isoformat()
    require_non_negative(generated_wh, "generated")
    require_non_negative(exported_wh, "exported")
    if exported_wh > generated_wh:
        raise errors.ValidationError(
            f"exported {exported_wh} Wh exceeds generated {generated_wh} Wh",
            code="exported_exceeds_generated",
        )
    if not 0 <= irradiation_wh_m2 <= 12000:
        raise errors.ValidationError(
            "irradiation must be 0..12000 Wh/m2 per day",
            code="irradiation_out_of_range",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        array = require_active_array(store, array_code)
        rated = array_rated_w(array)
        if generated_wh > rated * 24:
            raise errors.ValidationError(
                f"generated {generated_wh} Wh exceeds one day at array"
                f" {array_code} rating {rated} W ({rated * 24} Wh)",
                code="generation_exceeds_rating",
            )
        existing = store.fetch_one(
            "SELECT code FROM fpv_generation WHERE array_id = ?"
            " AND period_on = ?",
            (array["id"], day),
        )
        if existing is not None:
            raise errors.ConflictError(
                f"array {array_code} already has generation record"
                f" {existing['code']} on {day}",
                code="generation_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="fpv_generation",
            label="generation record",
            values={
                "code": code,
                "array_id": array["id"],
                "period_on": day,
                "generated_wh": generated_wh,
                "exported_wh": exported_wh,
                "irradiation_wh_m2": irradiation_wh_m2,
                "status": "draft",
                "created_by": actor,
                "confirmed_by": None,
                "confirmed_on": None,
                "note": note,
            },
            audit_action="fpvgen.add",
            entity="fpv_generation",
            detail=f"{generated_wh} Wh on {array_code} at {day}",
            present_row=lambda s, c: get_generation(s, c),
        )


def set_generation_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, GENERATION_STATUSES, "status")
    return entity.confirmed_lifecycle(
        store,
        actor,
        lookup=generation_row,
        code=code,
        target=target,
        transitions=GENERATION_TRANSITIONS,
        table="fpv_generation",
        label="generation record",
        entity="fpv_generation",
        audit_action="fpvgen.status",
        present_row=get_generation,
        period_column="period_on",
        period_label="period_on",
        on=on,
    )
