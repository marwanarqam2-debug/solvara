"""Desalination water-quality samples, split from desal_water.

Samples verify second-person and product-water limits are derived
flags, not edits to readings. Re-exported from desal_water.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.desal_plants import require_live_plant
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import require_non_negative

QUALITY_POINTS = ("feed", "permeate", "product", "brine", "distribution")
RECORD_STATUSES = ("recorded", "verified", "void")
RECORD_TRANSITIONS = entity.RECORDED_VERIFIED_LIFECYCLE
# Product-water limits the within_limits flag is judged against.
MAX_PRODUCT_TDS_MG_L = 500
PH_MIN_TENTHS, PH_MAX_TENTHS = 65, 85
MAX_TURBIDITY_MILLI_NTU = 1000

_QUALITY_SELECT = (
    "SELECT des_quality.*, des_plants.code AS plant_code FROM des_quality"
    " JOIN des_plants ON des_plants.id = des_quality.plant_id"
)
_QUALITY_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    "point",
    "sampled_on",
    "tds_mg_l",
    "ph_tenths",
    entity.tenths_field("ph", "ph_tenths"),
    "turbidity_milli_ntu",
    entity.milli_field("turbidity_ntu", "turbidity_milli_ntu"),
    "chlorine_milli_mg_l",
    entity.milli_field("chlorine_mg_l", "chlorine_milli_mg_l"),
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
quality_row = entity.row_lookup(_QUALITY_SELECT, "des_quality", "quality sample")


def within_limits(row: Row) -> bool | None:
    """Product-water verdict; feed/brine samples carry no verdict."""
    if row["point"] in ("feed", "brine"):
        return None
    return (
        int(row["tds_mg_l"]) <= MAX_PRODUCT_TDS_MG_L
        and PH_MIN_TENTHS <= int(row["ph_tenths"]) <= PH_MAX_TENTHS
        and int(row["turbidity_milli_ntu"]) <= MAX_TURBIDITY_MILLI_NTU
    )


def present_quality(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _QUALITY_SPEC)
    presented["within_limits"] = within_limits(row)
    return presented


get_quality = entity.derived_presenter(quality_row, present_quality)
list_quality = entity.presenting_lister(
    "list_quality",
    _QUALITY_SELECT,
    _QUALITY_SPEC,
    "des_quality.sampled_on, des_quality.code",
    (
        ("plant_code", "des_plants.code", validate.optional_code),
        ("status", "des_quality.status", validate.choice_filter(RECORD_STATUSES, "status")),
        ("point", "des_quality.point", validate.choice_filter(QUALITY_POINTS, "point")),
    ),
    get_quality,
)


def add_quality(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    point: str,
    sampled_on: str,
    tds_mg_l: int,
    ph_tenths: int,
    turbidity_milli_ntu: int,
    chlorine_milli_mg_l: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    point = validate.require_choice(point, QUALITY_POINTS, "point")
    day = parse_day(sampled_on, "sampled_on").isoformat()
    require_non_negative(tds_mg_l, "tds")
    if not 0 <= ph_tenths <= 140:
        raise errors.ValidationError("ph must be between 0.0 and 14.0", code="ph_out_of_range")
    require_non_negative(turbidity_milli_ntu, "turbidity")
    require_non_negative(chlorine_milli_mg_l, "chlorine")
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = require_live_plant(store, plant_code)
        return entity.create_row(
            store,
            actor,
            table="des_quality",
            label="quality sample",
            values={
                "code": code,
                "plant_id": plant["id"],
                "point": point,
                "sampled_on": day,
                "tds_mg_l": tds_mg_l,
                "ph_tenths": ph_tenths,
                "turbidity_milli_ntu": turbidity_milli_ntu,
                "chlorine_milli_mg_l": chlorine_milli_mg_l,
                "status": "recorded",
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="desquality.add",
            entity="des_quality",
            detail=f"{point} sample on {plant_code} at {day}",
            present_row=lambda s, c: get_quality(s, c),
        )


_QUALITY_DECISION = entity.DatedDecision(
    anchor_column="sampled_on",
    audit_action="desquality.status",
    before_code="verified_before_sampled",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="des_quality",
    label="quality sample",
    message="quality sample {code} was recorded by {actor};" " a second person must verify it",
    on_column="verified_on",
    table="des_quality",
    transitions=RECORD_TRANSITIONS,
)


def set_quality_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, RECORD_STATUSES, "status")
    return entity.second_person_dated_status(
        store,
        actor,
        lookup=quality_row,
        get_one=get_quality,
        code=code,
        target=target,
        on=on,
        decision=_QUALITY_DECISION,
    )
