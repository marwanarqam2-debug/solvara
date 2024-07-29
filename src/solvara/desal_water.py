"""Brine disposal, water storage tanks/moves and quality samples.

Brine volumes sum per outfall per day and are refused whole past
the outfall rating; salinity past the plant cap is flagged as
evidence, never clamped. Tank levels change only when a fill/draw
move confirms second-person in the same transaction, refused whole
past capacity or below empty. Quality samples verify second-person
and product-water limits are derived flags, not edits to readings.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, validate
from solvara.desal_plants import (
    GEAR_STATUSES,
    GEAR_TRANSITIONS,
    require_live_outfall,
    require_live_plant,
)
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive

TANK_KINDS = ("product", "permeate", "feed", "brine")
MOVE_KINDS = ("fill", "draw")
MOVE_STATUSES = ("draft", "confirmed", "void")
MOVE_TRANSITIONS = entity.CONFIRMED_VOID_LIFECYCLE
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


_TANK_SELECT = (
    "SELECT des_tanks.*, des_plants.code AS plant_code,"
    " des_plants.status AS plant_status FROM des_tanks"
    " JOIN des_plants ON des_plants.id = des_tanks.plant_id"
)
_TANK_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    "name",
    "kind",
    "capacity_milli_m3",
    entity.milli_field("capacity_m3", "capacity_milli_m3"),
    "level_milli_m3",
    entity.milli_field("level_m3", "level_milli_m3"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
tank_row = entity.row_lookup(_TANK_SELECT, "des_tanks", "storage tank")
require_live_tank = entity.status_guard(
    tank_row,
    "storage tank",
    forbidden={"retired": ("tank_retired", "is retired")},
)


def present_tank(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _TANK_SPEC)
    presented["fill_bp"] = ratio_bp(int(row["level_milli_m3"]), int(row["capacity_milli_m3"]))
    presented["headroom_milli_m3"] = int(row["capacity_milli_m3"]) - int(row["level_milli_m3"])
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM des_tank_moves WHERE tank_id = ?"
            "   AND status = 'draft') AS draft_moves,"
            " (SELECT COUNT(*) FROM des_tank_moves WHERE tank_id = ?"
            "   AND status = 'confirmed') AS confirmed_moves",
            (row["id"],) * 2,
        )
    )
    presented.update(entity.int_totals(totals, "draft_moves", "confirmed_moves"))
    return presented


get_tank = entity.derived_presenter(tank_row, present_tank)
list_tanks = entity.presenting_lister(
    "list_tanks",
    _TANK_SELECT,
    _TANK_SPEC,
    "des_tanks.code",
    (
        ("plant_code", "des_plants.code", validate.optional_code),
        ("status", "des_tanks.status", validate.choice_filter(GEAR_STATUSES, "status")),
        ("kind", "des_tanks.kind", validate.choice_filter(TANK_KINDS, "kind")),
    ),
    get_tank,
)


def add_tank(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    name: str,
    kind: str,
    capacity_milli_m3: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    kind = validate.require_choice(kind, TANK_KINDS, "kind")
    require_positive(capacity_milli_m3, "capacity")
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = require_live_plant(store, plant_code)
        return entity.create_row(
            store,
            actor,
            table="des_tanks",
            label="storage tank",
            values={
                "code": code,
                "plant_id": plant["id"],
                "name": name,
                "kind": kind,
                "capacity_milli_m3": capacity_milli_m3,
                "level_milli_m3": 0,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="destank.add",
            entity="des_tank",
            detail=f"{name} on {plant_code}",
            present_row=lambda s, c: get_tank(s, c),
        )


def _tank_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and row["plant_status"] != "active":
            raise errors.ConflictError(
                f"desalination plant {row['plant_code']} is"
                f" {row['plant_status']}; tank {code} activates only"
                " on an active plant",
                code="plant_not_active",
            )
        if target == "retired" and int(row["level_milli_m3"]) > 0:
            raise errors.ConflictError(
                f"storage tank {code} still holds" f" {row['level_milli_m3']} milli-m3",
                code="tank_not_empty",
            )
        if target == "retired":
            found = store.fetch_one(
                "SELECT code FROM des_tank_moves WHERE tank_id = ?"
                " AND status = 'draft' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if found is not None:
                raise errors.ConflictError(
                    f"storage tank {code} still has draft move {found['code']}",
                    code="tank_moves_draft",
                )

    return guard


set_tank_status = entity.status_setter(
    GEAR_STATUSES,
    table="des_tanks",
    label="storage tank",
    lookup=tank_row,
    transitions=GEAR_TRANSITIONS,
    audit_action="destank.status",
    entity="des_tank",
    get_one=get_tank,
    guard_factory=_tank_guard,
)

_MOVE_SELECT = (
    "SELECT des_tank_moves.*, des_tanks.code AS tank_code,"
    " des_tanks.level_milli_m3 AS tank_level_milli_m3,"
    " des_tanks.capacity_milli_m3 AS tank_capacity_milli_m3,"
    " des_plants.code AS plant_code FROM des_tank_moves"
    " JOIN des_tanks ON des_tanks.id = des_tank_moves.tank_id"
    " JOIN des_plants ON des_plants.id = des_tanks.plant_id"
)
_MOVE_SPEC: entity.Spec = (
    "code",
    ("tank", "tank_code"),
    ("plant", "plant_code"),
    "kind",
    "quantity_milli_m3",
    entity.milli_field("quantity_m3", "quantity_milli_m3"),
    "occurred_on",
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
move_row = entity.row_lookup(_MOVE_SELECT, "des_tank_moves", "tank move")
get_move = entity.presenter(move_row, _MOVE_SPEC)
list_moves = entity.lister(
    "list_moves",
    _MOVE_SELECT,
    _MOVE_SPEC,
    "des_tank_moves.occurred_on, des_tank_moves.code",
    (
        ("tank_code", "des_tanks.code", validate.optional_code),
        ("plant_code", "des_plants.code", validate.optional_code),
        ("status", "des_tank_moves.status", validate.choice_filter(MOVE_STATUSES, "status")),
        ("kind", "des_tank_moves.kind", validate.choice_filter(MOVE_KINDS, "kind")),
    ),
)


def add_move(
    store: Store,
    actor: str,
    *,
    code: str,
    tank_code: str,
    kind: str,
    quantity_milli_m3: int,
    occurred_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, MOVE_KINDS, "kind")
    require_positive(quantity_milli_m3, "quantity")
    day = parse_day(occurred_on, "occurred_on").isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        tank = require_live_tank(store, tank_code)
        return entity.create_row(
            store,
            actor,
            table="des_tank_moves",
            label="tank move",
            values={
                "code": code,
                "tank_id": tank["id"],
                "kind": kind,
                "quantity_milli_m3": quantity_milli_m3,
                "occurred_on": day,
                "status": "draft",
                "created_by": actor,
                "confirmed_by": None,
                "confirmed_on": None,
                "note": note,
            },
            audit_action="destankmove.add",
            entity="des_tank_move",
            detail=f"{kind} {quantity_milli_m3} milli-m3 on {tank_code}",
            lookup=move_row,
            spec=_MOVE_SPEC,
        )


def set_move_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, MOVE_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = move_row(store, code)
        entity.check_transition("tank move", code, str(row["status"]), target, MOVE_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "confirmed":
            entity.second_person(
                row,
                "created_by",
                actor,
                "tank move",
                code,
                "recorded",
                "confirm it",
            )
            if day < str(row["occurred_on"]):
                raise errors.ValidationError(
                    f"confirmed_on {day} precedes occurred_on" f" {row['occurred_on']}",
                    code="confirmed_before_occurred",
                )
            level = int(row["tank_level_milli_m3"])
            quantity = int(row["quantity_milli_m3"])
            new_level = level + quantity if row["kind"] == "fill" else level - quantity
            if new_level > int(row["tank_capacity_milli_m3"]):
                raise errors.ConflictError(
                    f"tank {row['tank_code']} would hold {new_level}"
                    f" milli-m3 past capacity"
                    f" {row['tank_capacity_milli_m3']} milli-m3",
                    code="tank_overfill",
                )
            if new_level < 0:
                raise errors.ConflictError(
                    f"tank {row['tank_code']} holds only {level} milli-m3;"
                    f" draw of {quantity} milli-m3 refused whole",
                    code="tank_underflow",
                )
            store.execute(
                "UPDATE des_tanks SET level_milli_m3 = ? WHERE id = ?",
                (new_level, row["tank_id"]),
            )
            extra = {"confirmed_by": actor, "confirmed_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="des_tank_moves",
            label="tank move",
            row=row,
            target=target,
            transitions=MOVE_TRANSITIONS,
            audit_action="destankmove.status",
            entity="des_tank_move",
            extra=extra,
        )
        return get_move(store, code)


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
