"""Multi-day thermal dispatches: charging and discharging heat.

A dispatch moves a stated quantity of thermal energy into or out
of a store over a window of whole days, from a source (solar
surplus, waste heat, a heat pump) or to a sink (district heat, a
power block, process steam). Drafting checks the physics: power
inside the direction limit, energy no more than power times the
window, temperatures inside the store envelope and moving the way
the direction says. Confirmation is second-person and is the moment
heat is committed: the store must be active, overlapping confirmed
dispatches in the same direction must fit the power limit, an
opposite-direction overlap is refused outright (a store cannot
charge and discharge at once), and the latest verified inventory
reading before the window must leave room to charge or heat above
the reserve floor to discharge.
"""

from __future__ import annotations

from datetime import date

from solvara import entity, errors, validate
from solvara import ldts_stores as stores
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp, require_positive

DIRECTIONS = ("charge", "discharge")
SOURCES_SINKS = (
    "solar_surplus",
    "grid_import",
    "waste_heat",
    "heat_pump",
    "district_heat",
    "power_block",
    "industrial_heat",
    "process_steam",
)
DISPATCH_STATUSES = ("planned", "confirmed", "completed", "cancelled")
DISPATCH_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("confirmed", "cancelled"),
    "confirmed": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}

_SELECT = (
    "SELECT ldts_dispatches.*, ldts_stores.code AS store_code,"
    " ldts_stores.status AS store_status,"
    " ldts_stores.capacity_wh AS capacity_wh FROM ldts_dispatches"
    " JOIN ldts_stores ON ldts_stores.id = ldts_dispatches.store_id"
)
_SPEC: entity.Spec = (
    "code",
    ("store", "store_code"),
    "store_status",
    "direction",
    "source_sink",
    "starts_on",
    "ends_on",
    "power_w",
    entity.kw_field("power_kw", "power_w"),
    "energy_wh",
    entity.kwh_field("energy_kwh", "energy_wh"),
    "start_temp_tenths",
    entity.tenths_field("start_temp_c", "start_temp_tenths"),
    "end_temp_tenths",
    entity.tenths_field("end_temp_c", "end_temp_tenths"),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
dispatch_row = entity.row_lookup(
    _SELECT, "ldts_dispatches", "thermal dispatch", "ldts_dispatch_not_found"
)


def window_days(row: Row) -> int:
    starts = date.fromisoformat(str(row["starts_on"]))
    ends = date.fromisoformat(str(row["ends_on"]))
    return (ends - starts).days


def present_dispatch(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    days = window_days(row)
    presented["window_days"] = days
    presented["utilization_bp"] = ratio_bp(
        int(row["energy_wh"]), int(row["power_w"]) * 24 * days
    )
    presented["capacity_share_bp"] = ratio_bp(
        int(row["energy_wh"]), int(row["capacity_wh"])
    )
    return presented


get_dispatch = entity.derived_presenter(dispatch_row, present_dispatch)
list_dispatches = entity.presenting_lister(
    "list_dispatches",
    _SELECT,
    _SPEC,
    "ldts_dispatches.starts_on, ldts_dispatches.code",
    (
        ("store_code", "ldts_stores.code", validate.optional_code),
        ("status", "ldts_dispatches.status", validate.choice_filter(DISPATCH_STATUSES, "status")),
        ("direction", "ldts_dispatches.direction", validate.choice_filter(DIRECTIONS, "direction")),
    ),
    get_dispatch,
)


def add_dispatch(
    store: Store,
    actor: str,
    *,
    code: str,
    store_code: str,
    direction: str,
    source_sink: str,
    starts_on: str,
    ends_on: str,
    power_w: int,
    energy_wh: int,
    start_temp_tenths: int,
    end_temp_tenths: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    direction = validate.require_choice(direction, DIRECTIONS, "direction")
    source_sink = validate.require_choice(source_sink, SOURCES_SINKS, "source_sink")
    starts = parse_day(starts_on, "starts_on")
    ends = parse_day(ends_on, "ends_on")
    if ends <= starts:
        raise errors.ValidationError(
            "ends_on must fall after starts_on", code="ldts_dispatch_window_invalid"
        )
    require_positive(power_w, "power")
    require_positive(energy_wh, "energy")
    days = (ends - starts).days
    if energy_wh > power_w * 24 * days:
        raise errors.ValidationError(
            "energy exceeds power over the dispatch window",
            code="ldts_dispatch_energy_exceeds_power",
        )
    if direction == "charge" and end_temp_tenths < start_temp_tenths:
        raise errors.ValidationError(
            "a charge dispatch must not end colder than it starts",
            code="ldts_dispatch_temp_direction_invalid",
        )
    if direction == "discharge" and end_temp_tenths > start_temp_tenths:
        raise errors.ValidationError(
            "a discharge dispatch must not end hotter than it starts",
            code="ldts_dispatch_temp_direction_invalid",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        thermal = stores.require_store(store, store_code)
        limit = int(
            thermal["charge_power_w"] if direction == "charge" else thermal["discharge_power_w"]
        )
        if power_w > limit:
            raise errors.ValidationError(
                f"power exceeds the store {direction} limit of {limit}W",
                code="ldts_dispatch_power_above_limit",
            )
        if energy_wh > int(thermal["capacity_wh"]):
            raise errors.ValidationError(
                "energy exceeds the store capacity",
                code="ldts_dispatch_energy_above_capacity",
            )
        stores.check_temp(thermal, start_temp_tenths, "start_temp")
        stores.check_temp(thermal, end_temp_tenths, "end_temp")
        return entity.create_row(
            store,
            actor,
            table="ldts_dispatches",
            label="thermal dispatch",
            values={
                "code": code,
                "store_id": thermal["id"],
                "direction": direction,
                "source_sink": source_sink,
                "starts_on": starts.isoformat(),
                "ends_on": ends.isoformat(),
                "power_w": power_w,
                "energy_wh": energy_wh,
                "start_temp_tenths": start_temp_tenths,
                "end_temp_tenths": end_temp_tenths,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="ldtsdispatch.add",
            entity="ldts_dispatch",
            detail=f"{store_code} {direction} {energy_wh}Wh {starts}..{ends}",
            present_row=lambda s, c: get_dispatch(s, c),
        )


def _check_inventory(store: Store, row: Row, thermal: Row) -> None:
    """Latest verified reading must leave room / heat for the dispatch."""
    latest = store.fetch_one(
        "SELECT code, stored_wh FROM ldts_readings"
        " WHERE store_id = ? AND status = 'verified' AND recorded_on <= ?"
        " ORDER BY recorded_on DESC, id DESC LIMIT 1",
        (row["store_id"], row["starts_on"]),
    )
    if latest is None:
        return
    stored = int(latest["stored_wh"])
    energy = int(row["energy_wh"])
    if row["direction"] == "charge" and stored + energy > int(thermal["capacity_wh"]):
        raise errors.ConflictError(
            f"charging {energy}Wh would overflow the store past its"
            f" capacity on verified reading {latest['code']}",
            code="ldts_dispatch_would_overflow",
        )
    floor = stores.reserve_floor_wh(thermal)
    if row["direction"] == "discharge" and stored - energy < floor:
        raise errors.ConflictError(
            f"discharging {energy}Wh would drain the store below its"
            f" {floor}Wh reserve floor on verified reading {latest['code']}",
            code="ldts_dispatch_below_reserve",
        )


def set_dispatch_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, DISPATCH_STATUSES, "status")
    confirmed_on = day_or_today(on, "on") if target == "confirmed" else None
    if on is not None and target != "confirmed":
        parse_day(on, "on")
    with store.transaction():
        row: Row = dispatch_row(store, code)

        def guard() -> None:
            if target != "confirmed":
                return
            entity.require_second_person(
                row["created_by"],
                actor,
                "the person who planned the dispatch cannot confirm it",
            )
            if str(confirmed_on) < str(row["starts_on"]):
                raise errors.ValidationError(
                    "confirmation date precedes starts_on",
                    code="ldts_confirmed_before_start",
                )
            thermal = stores.require_store(store, str(row["store_code"]), active=True)
            overlaps = store.fetch_all(
                "SELECT direction, COALESCE(SUM(power_w), 0) AS total"
                " FROM ldts_dispatches WHERE store_id = ?"
                " AND status = 'confirmed' AND id <> ?"
                " AND starts_on < ? AND ends_on > ? GROUP BY direction",
                (row["store_id"], row["id"], row["ends_on"], row["starts_on"]),
            )
            for overlap in overlaps:
                if overlap["direction"] != row["direction"] and int(overlap["total"]):
                    raise errors.ConflictError(
                        "an opposite-direction dispatch is already confirmed"
                        " over this window; a store cannot charge and"
                        " discharge at once",
                        code="ldts_dispatch_direction_clash",
                    )
                if overlap["direction"] == row["direction"]:
                    limit = int(
                        thermal["charge_power_w"]
                        if row["direction"] == "charge"
                        else thermal["discharge_power_w"]
                    )
                    if int(overlap["total"]) + int(row["power_w"]) > limit:
                        raise errors.ConflictError(
                            "overlapping confirmed dispatches would exceed"
                            f" the store {row['direction']} limit of {limit}W",
                            code="ldts_dispatch_power_exceeded",
                        )
            _check_inventory(store, row, thermal)

        extra: dict[str, object] = {}
        if target == "confirmed":
            extra = {"confirmed_by": actor, "confirmed_on": confirmed_on}
        entity.apply_status_change(
            store,
            actor,
            table="ldts_dispatches",
            label="thermal dispatch",
            row=row,
            target=target,
            transitions=DISPATCH_TRANSITIONS,
            audit_action="ldtsdispatch.status",
            entity="ldts_dispatch",
            guard=guard,
            extra=extra,
        )
        return get_dispatch(store, code)
