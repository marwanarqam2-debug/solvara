"""Brine disposal and quality samples (tanks/moves in desal_storage).

Brine volumes sum per outfall per day and are refused whole past
the outfall rating; salinity past the plant cap is flagged as
evidence, never clamped. Storage tanks and moves live in
desal_storage, re-exported here. Quality samples verify second-person
and product-water limits are derived flags, not edits to readings.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.desal_plants import (
    require_live_outfall,
    require_live_plant,
)
from solvara.desal_storage import MOVE_KINDS as MOVE_KINDS
from solvara.desal_storage import MOVE_STATUSES as MOVE_STATUSES
from solvara.desal_storage import MOVE_TRANSITIONS as MOVE_TRANSITIONS
from solvara.desal_storage import TANK_KINDS as TANK_KINDS
from solvara.desal_storage import add_move as add_move
from solvara.desal_storage import add_tank as add_tank
from solvara.desal_storage import get_move as get_move
from solvara.desal_storage import get_tank as get_tank
from solvara.desal_storage import list_moves as list_moves
from solvara.desal_storage import list_tanks as list_tanks
from solvara.desal_storage import move_row as move_row
from solvara.desal_storage import present_tank as present_tank
from solvara.desal_storage import require_live_tank as require_live_tank
from solvara.desal_storage import set_move_status as set_move_status
from solvara.desal_storage import set_tank_status as set_tank_status
from solvara.desal_storage import tank_row as tank_row
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive

QUALITY_POINTS = ("feed", "permeate", "product", "brine", "distribution")
RECORD_STATUSES = ("recorded", "verified", "void")
RECORD_TRANSITIONS = entity.RECORDED_VERIFIED_LIFECYCLE
# Product-water limits the within_limits flag is judged against.
MAX_PRODUCT_TDS_MG_L = 500
PH_MIN_TENTHS, PH_MAX_TENTHS = 65, 85
MAX_TURBIDITY_MILLI_NTU = 1000

_BRINE_SELECT = (
    "SELECT des_brine.*, des_plants.code AS plant_code,"
    " des_plants.max_brine_salinity_mg_l AS salinity_cap_mg_l,"
    " des_outfalls.code AS outfall_code,"
    " des_outfalls.plant_id AS outfall_plant_id,"
    " des_outfalls.max_brine_m3_day AS outfall_max_m3_day FROM des_brine"
    " JOIN des_plants ON des_plants.id = des_brine.plant_id"
    " JOIN des_outfalls ON des_outfalls.id = des_brine.outfall_id"
)
_BRINE_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    ("outfall", "outfall_code"),
    "disposed_on",
    "volume_milli_m3",
    entity.milli_field("volume_m3", "volume_milli_m3"),
    "salinity_mg_l",
    "temperature_tenths_c",
    entity.tenths_field("temperature_c", "temperature_tenths_c"),
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
brine_row = entity.row_lookup(_BRINE_SELECT, "des_brine", "brine disposal")


def present_brine(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _BRINE_SPEC)
    presented["salinity_cap_mg_l"] = int(row["salinity_cap_mg_l"])
    presented["over_salinity_cap"] = int(row["salinity_mg_l"]) > int(row["salinity_cap_mg_l"])
    day_total = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(volume_milli_m3), 0) AS volume"
            " FROM des_brine WHERE outfall_id = ? AND disposed_on = ?"
            " AND status != 'void'",
            (row["outfall_id"], row["disposed_on"]),
        )
    )
    presented["outfall_day_volume_milli_m3"] = int(day_total["volume"])
    presented["outfall_day_share_bp"] = ratio_bp(
        int(day_total["volume"]), int(row["outfall_max_m3_day"]) * 1000
    )
    return presented


get_brine = entity.derived_presenter(brine_row, present_brine)
list_brine = entity.presenting_lister(
    "list_brine",
    _BRINE_SELECT,
    _BRINE_SPEC,
    "des_brine.disposed_on, des_brine.code",
    (
        ("plant_code", "des_plants.code", validate.optional_code),
        ("outfall_code", "des_outfalls.code", validate.optional_code),
        ("status", "des_brine.status", validate.choice_filter(RECORD_STATUSES, "status")),
    ),
    get_brine,
)


def add_brine(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    outfall_code: str,
    disposed_on: str,
    volume_milli_m3: int,
    salinity_mg_l: int,
    temperature_tenths_c: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(disposed_on, "disposed_on").isoformat()
    require_positive(volume_milli_m3, "volume")
    require_non_negative(salinity_mg_l, "salinity")
    if not -100 <= temperature_tenths_c <= 600:
        raise errors.ValidationError(
            "temperature must be between -10.0C and 60.0C",
            code="temperature_out_of_range",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = require_live_plant(store, plant_code)
        outfall = require_live_outfall(store, outfall_code)
        if int(outfall["plant_id"]) != int(plant["id"]):
            raise errors.ConflictError(
                f"outfall {outfall_code} belongs to plant"
                f" {outfall['plant_code']}, not {plant_code}",
                code="outfall_plant_mismatch",
            )
        used = entity.require_written(
            store.fetch_one(
                "SELECT COALESCE(SUM(volume_milli_m3), 0) AS volume"
                " FROM des_brine WHERE outfall_id = ? AND disposed_on = ?"
                " AND status != 'void'",
                (outfall["id"], day),
            )
        )
        cap = int(outfall["max_brine_m3_day"]) * 1000
        if int(used["volume"]) + volume_milli_m3 > cap:
            raise errors.ValidationError(
                f"brine {int(used['volume']) + volume_milli_m3} milli-m3"
                f" on {day} exceeds outfall {outfall_code} rating"
                f" {cap} milli-m3/day",
                code="brine_exceeds_outfall",
            )
        return entity.create_row(
            store,
            actor,
            table="des_brine",
            label="brine disposal",
            values={
                "code": code,
                "plant_id": plant["id"],
                "outfall_id": outfall["id"],
                "disposed_on": day,
                "volume_milli_m3": volume_milli_m3,
                "salinity_mg_l": salinity_mg_l,
                "temperature_tenths_c": temperature_tenths_c,
                "status": "recorded",
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="desbrine.add",
            entity="des_brine",
            detail=f"{volume_milli_m3} milli-m3 via {outfall_code} at {day}",
            present_row=lambda s, c: get_brine(s, c),
        )


_BRINE_DECISION = entity.DatedDecision(
    anchor_column="disposed_on",
    audit_action="desbrine.status",
    before_code="verified_before_disposed",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="des_brine",
    label="brine disposal",
    message="brine disposal {code} was recorded by {actor};" " a second person must verify it",
    on_column="verified_on",
    table="des_brine",
    transitions=RECORD_TRANSITIONS,
)


def set_brine_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, RECORD_STATUSES, "status")
    return entity.second_person_dated_status(
        store,
        actor,
        lookup=brine_row,
        get_one=get_brine,
        code=code,
        target=target,
        on=on,
        decision=_BRINE_DECISION,
    )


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
