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
from solvara.desal_quality import RECORD_STATUSES, RECORD_TRANSITIONS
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


from solvara.desal_quality import MAX_PRODUCT_TDS_MG_L as MAX_PRODUCT_TDS_MG_L  # noqa: E402
from solvara.desal_quality import MAX_TURBIDITY_MILLI_NTU as MAX_TURBIDITY_MILLI_NTU  # noqa: E402
from solvara.desal_quality import PH_MAX_TENTHS as PH_MAX_TENTHS  # noqa: E402
from solvara.desal_quality import PH_MIN_TENTHS as PH_MIN_TENTHS  # noqa: E402
from solvara.desal_quality import QUALITY_POINTS as QUALITY_POINTS  # noqa: E402
from solvara.desal_quality import RECORD_STATUSES as RECORD_STATUSES  # noqa: E402
from solvara.desal_quality import RECORD_TRANSITIONS as RECORD_TRANSITIONS  # noqa: E402
from solvara.desal_quality import add_quality as add_quality  # noqa: E402
from solvara.desal_quality import get_quality as get_quality  # noqa: E402
from solvara.desal_quality import list_quality as list_quality  # noqa: E402
from solvara.desal_quality import present_quality as present_quality  # noqa: E402
from solvara.desal_quality import quality_row as quality_row  # noqa: E402
from solvara.desal_quality import set_quality_status as set_quality_status  # noqa: E402
from solvara.desal_quality import within_limits as within_limits  # noqa: E402
