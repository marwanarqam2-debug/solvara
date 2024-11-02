"""Customer heat-meter readings.

Split from dh_meters at the reading seam: the meter register stays
there. Readings are cumulative watt-hours with the supply/return
temperatures and flow at read time. A reading may not go backwards
against the previous live reading or forwards past the next one,
may not predate installation, and may not be taken while the
substation (or its whole network) is under an active isolation
covering the read date. Verification is second-person; only
verified readings value delivered heat at the network heat price
in reporting. The delta against the previous live reading, the
mean temperature drop and the implied value are derived in
presentation, never stored, so voiding a bad reading re-derives
its neighbours. Re-exported from dh_meters.
"""

from __future__ import annotations

from solvara import dh_substations, entity, errors, validate
from solvara import district_heat as dh
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import energy_value_cents, format_kwh, require_non_negative

READING_STATUSES = entity.RECORDED_VERIFIED_STATUSES
READING_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}


_READING_SELECT = (
    "SELECT dh_meter_readings.*, dh_heat_meters.code AS meter_code,"
    " dh_heat_meters.multiplier AS multiplier,"
    " dh_substations.code AS substation_code,"
    " dh_networks.code AS network_code,"
    " dh_networks.heat_price_micro_cents_per_kwh AS heat_price"
    " FROM dh_meter_readings"
    " JOIN dh_heat_meters ON dh_heat_meters.id = dh_meter_readings.meter_id"
    " JOIN dh_substations ON dh_substations.id = dh_heat_meters.substation_id"
    " JOIN dh_networks ON dh_networks.id = dh_substations.network_id"
)
_READING_SPEC: entity.Spec = (
    "code",
    ("meter", "meter_code"),
    ("substation", "substation_code"),
    ("network", "network_code"),
    "read_on",
    "cumulative_wh",
    entity.kwh_field("cumulative_kwh", "cumulative_wh"),
    "supply_tenths_c",
    entity.tenths_field("supply_c", "supply_tenths_c"),
    "return_tenths_c",
    entity.tenths_field("return_c", "return_tenths_c"),
    "flow_milli_m3",
    entity.milli_field("flow_m3", "flow_milli_m3"),
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
reading_row = entity.row_lookup(_READING_SELECT, "dh_meter_readings", "heat meter reading")


def present_reading(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _READING_SPEC)
    previous = store.fetch_one(
        "SELECT cumulative_wh, read_on FROM dh_meter_readings"
        " WHERE meter_id = ? AND status != 'void' AND read_on < ?"
        " ORDER BY read_on DESC, id DESC LIMIT 1",
        (row["meter_id"], row["read_on"]),
    )
    delta = (
        int(row["cumulative_wh"]) - int(previous["cumulative_wh"]) if previous is not None else None
    )
    presented["previous_read_on"] = previous["read_on"] if previous is not None else None
    presented["delta_wh"] = delta
    presented["delta_kwh"] = format_kwh(delta) if delta is not None else None
    presented["value_cents"] = (
        energy_value_cents(delta, int(row["heat_price"])) if delta is not None else None
    )
    presented["delta_tenths_c"] = int(row["supply_tenths_c"]) - int(row["return_tenths_c"])
    return presented


get_reading = entity.derived_presenter(reading_row, present_reading)
list_readings = entity.presenting_lister(
    "list_readings",
    _READING_SELECT,
    _READING_SPEC,
    "dh_meter_readings.read_on, dh_meter_readings.code",
    (
        ("meter_code", "dh_heat_meters.code", validate.optional_code),
        ("substation_code", "dh_substations.code", validate.optional_code),
        ("network_code", "dh_networks.code", validate.optional_code),
        ("status", "dh_meter_readings.status", validate.choice_filter(READING_STATUSES, "status")),
    ),
    get_reading,
)


def add_reading(
    store: Store,
    actor: str,
    *,
    code: str,
    meter_code: str,
    read_on: str,
    cumulative_wh: int,
    supply_tenths_c: int,
    return_tenths_c: int,
    flow_milli_m3: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(read_on, "read_on")
    require_non_negative(cumulative_wh, "cumulative")
    dh.require_temps(supply_tenths_c, return_tenths_c, 1)
    require_non_negative(flow_milli_m3, "flow")
    note = validate.optional_text(note, "note")
    with store.transaction():
        from solvara.dh_meters import meter_row

        meter = meter_row(store, meter_code)
        if meter["status"] != "active":
            raise errors.ConflictError(
                f"heat meter {meter_code} is {meter['status']}; readings need an active meter",
                code="meter_not_active",
            )
        if day.isoformat() < str(meter["installed_on"]):
            raise errors.ValidationError(
                f"read_on {day} precedes installed_on {meter['installed_on']}",
                code="read_before_installed",
            )
        substation = dh_substations.substation_row(store, str(meter["substation_code"]))
        dh.require_within_design(
            dh.network_row(store, str(meter["network_code"])), supply_tenths_c, return_tenths_c
        )
        isolated = store.fetch_one(
            "SELECT code FROM dh_isolations WHERE status = 'active'"
            " AND starts_on <= ? AND ? < ends_on"
            " AND (substation_id = ? OR (substation_id IS NULL AND network_id = ?))"
            " ORDER BY code LIMIT 1",
            (day.isoformat(), day.isoformat(), substation["id"], substation["network_id"]),
        )
        if isolated is not None:
            raise errors.ConflictError(
                f"substation {meter['substation_code']} is under active isolation"
                f" {isolated['code']} on {day}",
                code="substation_isolated",
            )
        duplicate = store.fetch_one(
            "SELECT code FROM dh_meter_readings WHERE meter_id = ? AND read_on = ?"
            " AND status != 'void'",
            (meter["id"], day.isoformat()),
        )
        if duplicate is not None:
            raise errors.ConflictError(
                f"heat meter {meter_code} already has live reading {duplicate['code']}"
                f" on {day}",
                code="reading_duplicate_day",
            )
        previous = store.fetch_one(
            "SELECT code, cumulative_wh FROM dh_meter_readings WHERE meter_id = ?"
            " AND status != 'void' AND read_on < ? ORDER BY read_on DESC LIMIT 1",
            (meter["id"], day.isoformat()),
        )
        if previous is not None and cumulative_wh < int(previous["cumulative_wh"]):
            raise errors.ValidationError(
                f"cumulative {cumulative_wh} Wh goes backwards from reading"
                f" {previous['code']} at {previous['cumulative_wh']} Wh",
                code="reading_backwards",
            )
        following = store.fetch_one(
            "SELECT code, cumulative_wh FROM dh_meter_readings WHERE meter_id = ?"
            " AND status != 'void' AND read_on > ? ORDER BY read_on LIMIT 1",
            (meter["id"], day.isoformat()),
        )
        if following is not None and cumulative_wh > int(following["cumulative_wh"]):
            raise errors.ValidationError(
                f"cumulative {cumulative_wh} Wh passes later reading"
                f" {following['code']} at {following['cumulative_wh']} Wh",
                code="reading_backwards",
            )
        return entity.create_row(
            store,
            actor,
            table="dh_meter_readings",
            label="heat meter reading",
            values={
                "code": code,
                "meter_id": meter["id"],
                "read_on": day.isoformat(),
                "cumulative_wh": cumulative_wh,
                "supply_tenths_c": supply_tenths_c,
                "return_tenths_c": return_tenths_c,
                "flow_milli_m3": flow_milli_m3,
                "status": "recorded",
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="dhreading.add",
            entity="dh_meter_reading",
            detail=f"reading at {meter_code} on {day}",
            present_row=lambda s, c: get_reading(s, c),
        )


_READING_DECISION = entity.DatedDecision(
    anchor_column="read_on",
    audit_action="dhreading.status",
    before_code="verified_before_read",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="dh_meter_reading",
    label="heat meter reading",
    message="heat meter reading {code} was recorded by {actor};" " a second person must verify it",
    on_column="verified_on",
    table="dh_meter_readings",
    transitions=READING_TRANSITIONS,
)


def set_reading_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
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
