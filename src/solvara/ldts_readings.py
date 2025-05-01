"""Thermal inventory readings: how much heat is actually held.

A reading snapshots a store on a day -- stored thermal watt-hours,
mean medium temperature, how stratified the store is (a well-mixed
pit and a sharply layered salt tank at the same stored energy are
not the same asset), and the standing loss since the last snapshot.
Only a verified reading counts: dispatch confirmation and campaign
completion both read the latest verified inventory, and verification
is second-person, so the operator who recorded the heat cannot also
certify it. State of charge, heat above the reserve floor and hours
of full-power discharge derive from the store envelope, never from
a typed percentage.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import ldts_stores as stores
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import half_up_div, ratio_bp, require_non_negative

READING_STATUSES = ("recorded", "verified", "void")
READING_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}

_SELECT = (
    "SELECT ldts_readings.*, ldts_stores.code AS store_code,"
    " ldts_stores.status AS store_status,"
    " ldts_stores.capacity_wh AS capacity_wh,"
    " ldts_stores.discharge_power_w AS discharge_power_w,"
    " ldts_stores.reserve_floor_bp AS reserve_floor_bp"
    " FROM ldts_readings"
    " JOIN ldts_stores ON ldts_stores.id = ldts_readings.store_id"
)
_SPEC: entity.Spec = (
    "code",
    ("store", "store_code"),
    "store_status",
    "recorded_on",
    "stored_wh",
    entity.kwh_field("stored_kwh", "stored_wh"),
    "mean_temp_tenths",
    entity.tenths_field("mean_temp_c", "mean_temp_tenths"),
    "stratification_bp",
    entity.bp_field("stratification_percent", "stratification_bp"),
    "standing_loss_wh",
    entity.kwh_field("standing_loss_kwh", "standing_loss_wh"),
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
reading_row = entity.row_lookup(
    _SELECT, "ldts_readings", "inventory reading", "ldts_reading_not_found"
)


def present_reading(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    stored = int(row["stored_wh"])
    floor = half_up_div(int(row["capacity_wh"]) * int(row["reserve_floor_bp"]), 10_000)
    usable = max(0, stored - floor)
    presented["state_of_charge_bp"] = ratio_bp(stored, int(row["capacity_wh"]))
    presented["reserve_floor_wh"] = floor
    presented["usable_above_reserve_wh"] = usable
    presented["below_reserve"] = stored < floor
    presented["discharge_hours_milli"] = half_up_div(
        usable * 1000, int(row["discharge_power_w"])
    )
    return presented


get_reading = entity.derived_presenter(reading_row, present_reading)
list_readings = entity.presenting_lister(
    "list_readings",
    _SELECT,
    _SPEC,
    "ldts_readings.recorded_on, ldts_readings.code",
    (
        ("store_code", "ldts_stores.code", validate.optional_code),
        ("status", "ldts_readings.status", validate.choice_filter(READING_STATUSES, "status")),
    ),
    get_reading,
)


def add_reading(
    store: Store,
    actor: str,
    *,
    code: str,
    store_code: str,
    recorded_on: str,
    stored_wh: int,
    mean_temp_tenths: int,
    stratification_bp: int,
    standing_loss_wh: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    recorded = parse_day(recorded_on, "recorded_on").isoformat()
    require_non_negative(stored_wh, "stored")
    require_non_negative(standing_loss_wh, "standing_loss")
    if not 0 <= stratification_bp <= 10_000:
        raise errors.ValidationError(
            "stratification must be between 0% and 100%",
            code="ldts_stratification_out_of_range",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        thermal = stores.require_store(store, store_code)
        if thermal["status"] == "draft":
            raise errors.ConflictError(
                f"thermal store {store_code} is still draft; inventory"
                " readings start once it is commissioned",
                code="ldts_store_not_active",
            )
        if stored_wh > int(thermal["capacity_wh"]):
            raise errors.ValidationError(
                "stored heat exceeds the store capacity",
                code="ldts_stored_above_capacity",
            )
        if standing_loss_wh > int(thermal["capacity_wh"]):
            raise errors.ValidationError(
                "standing loss exceeds the store capacity",
                code="ldts_standing_loss_above_capacity",
            )
        stores.check_temp(thermal, mean_temp_tenths, "mean_temp")
        return entity.create_row(
            store,
            actor,
            table="ldts_readings",
            label="inventory reading",
            values={
                "code": code,
                "store_id": thermal["id"],
                "recorded_on": recorded,
                "stored_wh": stored_wh,
                "mean_temp_tenths": mean_temp_tenths,
                "stratification_bp": stratification_bp,
                "standing_loss_wh": standing_loss_wh,
                "status": "recorded",
                "created_by": actor,
                "note": note,
            },
            audit_action="ldtsreading.add",
            entity="ldts_reading",
            detail=f"{store_code} stored {stored_wh}Wh on {recorded}",
            present_row=lambda s, c: get_reading(s, c),
        )


_READING_DECISION = entity.DatedDecision(
    anchor_column="recorded_on",
    audit_action="ldtsreading.status",
    before_code="ldts_verified_before_reading",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="ldts_reading",
    label="inventory reading",
    message="inventory reading {code} was recorded by {actor};"
    " a second person must verify it",
    on_column="verified_on",
    table="ldts_readings",
    transitions=READING_TRANSITIONS,
)


def set_reading_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, READING_STATUSES, "status")
    return entity.second_person_dated_status(
        store,
        actor,
        lookup=reading_row,
        get_one=get_reading,
        code=code,
        target=target,
        on=on,
        decision=_READING_DECISION,
    )


def latest_verified(store: Store, store_id: int) -> Row | None:
    """Newest verified inventory reading for a store, if any."""
    return store.fetch_one(
        "SELECT * FROM ldts_readings"
        " WHERE store_id = ? AND status = 'verified'"
        " ORDER BY recorded_on DESC, id DESC LIMIT 1",
        (store_id,),
    )
