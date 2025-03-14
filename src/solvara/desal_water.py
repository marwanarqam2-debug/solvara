"""Brine disposal records; storage tanks/moves live in desal_storage.

Brine volumes sum per outfall per day and are refused whole past
the outfall rating; salinity past the plant cap is flagged as
evidence, never clamped. Quality samples live in desal_quality.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.desal_plants import (
    require_live_outfall,
    require_live_plant,
)
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive

RECORD_STATUSES = entity.RECORDED_VERIFIED_STATUSES
RECORD_TRANSITIONS = entity.RECORDED_VERIFIED_LIFECYCLE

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


# Storage tanks and fill/draw moves live in desal_storage (tank
# levels change only when a move confirms second-person, refused
# whole past capacity or below empty); re-exported here so existing
# callers keep one import surface.
from solvara.desal_storage import (  # noqa: E402,F401
    MOVE_KINDS,
    MOVE_STATUSES,
    MOVE_TRANSITIONS,
    TANK_KINDS,
    add_move,
    add_tank,
    get_move,
    get_tank,
    list_moves,
    list_tanks,
    present_tank,
    require_live_tank,
    set_move_status,
    set_tank_status,
    tank_row,
)
