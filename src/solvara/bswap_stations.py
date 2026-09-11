"""Swap stations: where a depleted pack becomes a charged one.

A station is one battery-swap site on one network, serving one
vehicle kind -- passenger cars, vans or trucks -- in one mode:
a robotic bay that lifts the pack from below, a drive-through
lane, or a manual-assist bay where a crew guides the lift. It
fixes bay count, charged-pack slot capacity, and the promises a
swap must meet there: the turnaround ceiling, the ready-pack
state-of-charge floor and the pack health floor. The envelope
is physical, not aspirational: a manual bay does not turn a
vehicle in a robot's two minutes or hold a robotic rack's pack
inventory, a truck station may not promise car-grade health
floors, and no station holds fewer ready packs than bays, so a
bay never waits on the rack. One live station reference per
network per site. Approval and retirement are second-person,
and retirement needs no unverified swap or check left open and
no approved pack lot still allocated. Child figures are
derived from lot, swap and check rows.

Distinct from EV charging and V2G (``ev_*``: the vehicle waits
on a cable), second-life packs (``secondlife_*``: retired
packs reused stationary) and the gigafactory (``giga_*``:
making new cells): this is the exchange itself, judged on a
charged, healthy pack handed over inside the turnaround.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.report_rows import share_checker
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day

from solvara.bswap_stations_records import (
    VEHICLE_KINDS as VEHICLE_KINDS,
    SWAP_MODES as SWAP_MODES,
    STATION_STATUSES as STATION_STATUSES,
    STATION_TRANSITIONS as STATION_TRANSITIONS,
    OPEN_STATUSES as OPEN_STATUSES,
    MAX_BAYS as MAX_BAYS,
    MAX_PACK_SLOTS as MAX_PACK_SLOTS,
    MIN_TURNAROUND_SECONDS as MIN_TURNAROUND_SECONDS,
    MIN_READY_SOC_FLOOR_BP as MIN_READY_SOC_FLOOR_BP,
    MIN_HEALTH_FLOOR_BP as MIN_HEALTH_FLOOR_BP,
    require_range as require_range,
    _SELECT as _SELECT,
    _SPEC as _SPEC,
    station_row as station_row,
    bay_cap as bay_cap,
    pack_slot_cap as pack_slot_cap,
    turnaround_floor_seconds as turnaround_floor_seconds,
    station_totals as station_totals,
    present_station as present_station,
    get_station as get_station,
    list_stations as list_stations,
)


def require_open_station(store: Store, code: str) -> Row:
    """Station row for child records; retired stations take none."""
    row = station_row(store, code)
    if row["status"] not in OPEN_STATUSES:
        raise errors.ConflictError(
            f"swap station {code} is {row['status']}",
            code="bswap_station_retired",
        )
    return row


def require_active_station(store: Store, code: str) -> Row:
    """Station row for a swap; only active stations swap."""
    row = require_open_station(store, code)
    if row["status"] != "active":
        raise errors.ConflictError(
            f"swap station {code} is {row['status']};"
            " a swap transaction needs an active station",
            code="bswap_station_not_active",
        )
    return row


def add_station(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    network_ref: str,
    station_ref: str,
    vehicle_kind: str,
    swap_mode: str,
    commissioned_on: str,
    bay_count: int,
    pack_slots: int,
    max_turnaround_seconds: int,
    min_ready_soc_bp: int,
    min_pack_health_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    vehicle_kind = validate.require_choice(vehicle_kind, VEHICLE_KINDS, "vehicle_kind")
    swap_mode = validate.require_choice(swap_mode, SWAP_MODES, "swap_mode")
    network_ref = validate.require_code(network_ref, "network_ref")
    station_ref = validate.require_code(station_ref, "station_ref")
    commissioned = parse_day(commissioned_on, "commissioned_on").isoformat()
    require_range("bay_count", bay_count, 1, 64)
    require_range("pack_slots", pack_slots, 1, 512)
    require_range("max_turnaround_seconds", max_turnaround_seconds, 60, 3_600)
    require_range("min_ready_soc_bp", min_ready_soc_bp, 5_000, 10_000)
    require_range("min_pack_health_bp", min_pack_health_bp, 5_000, 10_000)
    if bay_count > MAX_BAYS[swap_mode]:
        raise errors.ValidationError(
            f"bay_count {bay_count} exceeds the {swap_mode} cap {MAX_BAYS[swap_mode]}",
            code="bswap_bays_above_mode",
        )
    if pack_slots > MAX_PACK_SLOTS[swap_mode]:
        raise errors.ValidationError(
            f"pack_slots {pack_slots} exceeds the {swap_mode} cap" f" {MAX_PACK_SLOTS[swap_mode]}",
            code="bswap_slots_above_mode",
        )
    if pack_slots < bay_count:
        raise errors.ValidationError(
            f"pack_slots {pack_slots} is below bay_count {bay_count};"
            " every bay needs a ready pack",
            code="bswap_slots_below_bays",
        )
    floor = MIN_TURNAROUND_SECONDS[swap_mode]
    if max_turnaround_seconds < floor:
        raise errors.ValidationError(
            f"max_turnaround_seconds {max_turnaround_seconds} is below"
            f" the {swap_mode} floor {floor}",
            code="bswap_turnaround_below_mode",
        )
    soc_floor = MIN_READY_SOC_FLOOR_BP[vehicle_kind]
    if min_ready_soc_bp < soc_floor:
        raise errors.ValidationError(
            f"min_ready_soc_bp {min_ready_soc_bp} is below the"
            f" {vehicle_kind} floor {soc_floor}",
            code="bswap_ready_soc_floor_too_low",
        )
    health_floor = MIN_HEALTH_FLOOR_BP[vehicle_kind]
    if min_pack_health_bp < health_floor:
        raise errors.ValidationError(
            f"min_pack_health_bp {min_pack_health_bp} is below the"
            f" {vehicle_kind} floor {health_floor}",
            code="bswap_health_floor_too_low",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = get_site_row(store, site_code)
        clash = store.fetch_one(
            "SELECT code FROM bswap_stations WHERE site_id = ?"
            " AND network_ref = ? AND station_ref = ?"
            " AND status <> 'retired'",
            (site["id"], network_ref, station_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"site {site_code} already has live station"
                f" {clash['code']} for {network_ref}/{station_ref}",
                code="bswap_station_duplicate_ref",
            )
        return entity.create_row(
            store,
            actor,
            table="bswap_stations",
            label="swap station",
            values={
                "code": code,
                "site_id": site["id"],
                "network_ref": network_ref,
                "station_ref": station_ref,
                "vehicle_kind": vehicle_kind,
                "swap_mode": swap_mode,
                "status": "draft",
                "commissioned_on": commissioned,
                "bay_count": bay_count,
                "pack_slots": pack_slots,
                "max_turnaround_seconds": max_turnaround_seconds,
                "min_ready_soc_bp": min_ready_soc_bp,
                "min_pack_health_bp": min_pack_health_bp,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "retired_by": None,
                "retired_on": None,
                "note": note,
            },
            audit_action="bswapstation.add",
            entity="bswap_station",
            detail=f"{site_code} {vehicle_kind} {network_ref}/{station_ref}",
            present_row=lambda s, c: get_station(s, c),
        )


def set_station_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, STATION_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = station_row(store, code)
        entity.check_transition(
            "swap station", code, str(row["status"]), target, STATION_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "active":
            if day < str(row["commissioned_on"]):
                raise errors.ValidationError(
                    f"activation on {day} precedes commissioned_on {row['commissioned_on']}",
                    code="bswap_station_activated_before_commissioned",
                )
            if row["status"] == "draft":
                entity.second_person(
                    row, "created_by", actor, "swap station", code, "registered", "approve it"
                )
                extra = {"approved_by": actor, "approved_on": day}
        if target == "retired":
            entity.second_person(
                row, "created_by", actor, "swap station", code, "registered", "retire it"
            )
            if day < str(row["commissioned_on"]):
                raise errors.ValidationError(
                    f"retired_on {day} precedes commissioned_on {row['commissioned_on']}",
                    code="bswap_station_retired_before_commissioned",
                )
            entity.require_no_blockers(
                store,
                row,
                "swap station",
                (
                    (
                        "SELECT code FROM bswap_pack_lots"
                        " WHERE station_id = ? AND status = 'approved'"
                        " ORDER BY code LIMIT 1",
                        "approved pack lot",
                        "bswap_station_lots_approved",
                    ),
                    (
                        "SELECT code FROM bswap_swaps"
                        " WHERE station_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified swap transaction",
                        "bswap_station_swaps_unverified",
                    ),
                    (
                        "SELECT code FROM bswap_checks"
                        " WHERE station_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified safety check",
                        "bswap_station_checks_unverified",
                    ),
                ),
            )
            extra = {"retired_by": actor, "retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="bswap_stations",
            label="swap station",
            row=row,
            target=target,
            transitions=STATION_TRANSITIONS,
            audit_action="bswapstation.status",
            entity="bswap_station",
            extra=extra,
        )
        return get_station(store, code)


active_share_bp = share_checker("status", "active")
