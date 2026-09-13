"""Solar canopies: the generating roof over a car park.

A canopy fixes what every bay, session and inspection under it
is judged against: structure, how many bays it shelters, covered
area, generating capacity, vehicle clearance, tilt and azimuth,
snow and wind design loads and drainage. The figures must agree
with each other: capacity density over the covered area stays in
the band real modules achieve, area per bay stays in the band a
parking space plus its share of aisle needs, clearance admits a
vehicle but not a building, and tilt stays shallow enough that
rain sheds without the structure becoming a sail. Bay counts,
charger capacity and confirmed-session energy are derived from
child rows, never stored. Activation needs a commissioned date,
and retirement is refused while a bay is available, a session is
unconfirmed or an inspection is unverified.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import optional_day
from solvara.units import require_positive

from solvara.scp_canopies_records import (
    STRUCTURES as STRUCTURES,
    DRAINAGES as DRAINAGES,
    CANOPY_STATUSES as CANOPY_STATUSES,
    CANOPY_TRANSITIONS as CANOPY_TRANSITIONS,
    MIN_DENSITY_W_M2 as MIN_DENSITY_W_M2,
    MAX_DENSITY_W_M2 as MAX_DENSITY_W_M2,
    MIN_AREA_PER_BAY_M2 as MIN_AREA_PER_BAY_M2,
    MAX_AREA_PER_BAY_M2 as MAX_AREA_PER_BAY_M2,
    MIN_CLEARANCE_MILLI_M as MIN_CLEARANCE_MILLI_M,
    MAX_CLEARANCE_MILLI_M as MAX_CLEARANCE_MILLI_M,
    MAX_TILT_MILLI_DEG as MAX_TILT_MILLI_DEG,
    MIN_SNOW_LOAD_PA as MIN_SNOW_LOAD_PA,
    MAX_SNOW_LOAD_PA as MAX_SNOW_LOAD_PA,
    MIN_WIND_LOAD_PA as MIN_WIND_LOAD_PA,
    MAX_WIND_LOAD_PA as MAX_WIND_LOAD_PA,
    _SELECT as _SELECT,
    _SPEC as _SPEC,
    canopy_row as canopy_row,
    present_canopy as present_canopy,
    get_canopy as get_canopy,
    list_canopies as list_canopies,
)


def require_live_canopy(store: Store, code: str) -> Row:
    """Canopy row for a child record; retired canopies take none."""
    row = canopy_row(store, code)
    if row["status"] == "retired":
        raise errors.ConflictError(f"solar canopy {code} is retired", code="scp_canopy_retired")
    return row


def require_active_canopy(store: Store, code: str) -> Row:
    row = canopy_row(store, code)
    if row["status"] != "active":
        raise errors.ConflictError(
            f"solar canopy {code} is {row['status']}, not active",
            code="scp_canopy_not_active",
        )
    return row


def _check_geometry(
    *,
    bay_capacity: int,
    canopy_area_m2: int,
    capacity_w: int,
    clearance_milli_m: int,
    tilt_milli_deg: int,
    snow_load_pa: int,
    wind_load_pa: int,
) -> None:
    if not MIN_DENSITY_W_M2 * canopy_area_m2 <= capacity_w <= MAX_DENSITY_W_M2 * canopy_area_m2:
        raise errors.ValidationError(
            "capacity density over the covered area is outside the module band",
            code="scp_density_out_of_band",
        )
    if not (
        MIN_AREA_PER_BAY_M2 * bay_capacity <= canopy_area_m2 <= MAX_AREA_PER_BAY_M2 * bay_capacity
    ):
        raise errors.ValidationError(
            "covered area per bay is outside the parking band",
            code="scp_area_per_bay_out_of_band",
        )
    if not MIN_CLEARANCE_MILLI_M <= clearance_milli_m <= MAX_CLEARANCE_MILLI_M:
        raise errors.ValidationError(
            "clearance must admit a vehicle without becoming a building",
            code="scp_clearance_out_of_band",
        )
    if tilt_milli_deg > MAX_TILT_MILLI_DEG:
        raise errors.ValidationError(
            "canopy tilt above 35 degrees becomes a sail",
            code="scp_tilt_too_steep",
        )
    if not MIN_SNOW_LOAD_PA <= snow_load_pa <= MAX_SNOW_LOAD_PA:
        raise errors.ValidationError(
            "snow design load is outside the canopy band", code="scp_snow_load_out_of_band"
        )
    if not MIN_WIND_LOAD_PA <= wind_load_pa <= MAX_WIND_LOAD_PA:
        raise errors.ValidationError(
            "wind design load is outside the canopy band", code="scp_wind_load_out_of_band"
        )


def add_canopy(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    structure: str,
    bay_capacity: int,
    canopy_area_m2: int,
    capacity_w: int,
    clearance_milli_m: int,
    tilt_milli_deg: int,
    azimuth_milli_deg: int,
    snow_load_pa: int,
    wind_load_pa: int,
    drainage: str,
    commissioned_on: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    structure = validate.require_choice(structure, STRUCTURES, "structure")
    drainage = validate.require_choice(drainage, DRAINAGES, "drainage")
    require_positive(bay_capacity, "bay_capacity")
    require_positive(canopy_area_m2, "canopy_area")
    require_positive(capacity_w, "capacity")
    require_positive(clearance_milli_m, "clearance")
    if not 0 <= tilt_milli_deg <= 90_000:
        raise errors.ValidationError("tilt is outside 0..90 degrees", code="scp_tilt_range")
    if not 0 <= azimuth_milli_deg < 360_000:
        raise errors.ValidationError("azimuth is outside 0..360 degrees", code="scp_azimuth_range")
    require_positive(snow_load_pa, "snow_load")
    require_positive(wind_load_pa, "wind_load")
    _check_geometry(
        bay_capacity=bay_capacity,
        canopy_area_m2=canopy_area_m2,
        capacity_w=capacity_w,
        clearance_milli_m=clearance_milli_m,
        tilt_milli_deg=tilt_milli_deg,
        snow_load_pa=snow_load_pa,
        wind_load_pa=wind_load_pa,
    )
    commissioned = optional_day(commissioned_on, "commissioned_on")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="scp_canopies",
            label="solar canopy",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "structure": structure,
                "bay_capacity": bay_capacity,
                "canopy_area_m2": canopy_area_m2,
                "capacity_w": capacity_w,
                "clearance_milli_m": clearance_milli_m,
                "tilt_milli_deg": tilt_milli_deg,
                "azimuth_milli_deg": azimuth_milli_deg,
                "snow_load_pa": snow_load_pa,
                "wind_load_pa": wind_load_pa,
                "drainage": drainage,
                "status": "draft",
                "commissioned_on": commissioned,
                "created_by": actor,
                "note": note,
            },
            audit_action="scpcanopy.add",
            entity="scp_canopy",
            detail=f"{structure} {bay_capacity} bays {capacity_w}W",
            present_row=lambda s, c: get_canopy(s, c),
        )


def set_canopy_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, CANOPY_STATUSES, "status")

    def guard(row: Row) -> None:
        if target == "active" and row["commissioned_on"] is None:
            raise errors.ConflictError(
                f"solar canopy {code} has no commissioned_on date",
                code="scp_canopy_not_commissioned",
            )
        if target == "retired":
            blockers = (
                (
                    "SELECT code FROM scp_bays WHERE canopy_id = ?"
                    " AND status = 'available' ORDER BY code LIMIT 1",
                    "available bay",
                    "scp_canopy_bays_available",
                ),
                (
                    "SELECT scp_sessions.code FROM scp_sessions"
                    " JOIN scp_bays ON scp_bays.id = scp_sessions.bay_id"
                    " WHERE scp_bays.canopy_id = ?"
                    " AND scp_sessions.status = 'recorded'"
                    " ORDER BY scp_sessions.code LIMIT 1",
                    "unconfirmed session",
                    "scp_canopy_sessions_unconfirmed",
                ),
                (
                    "SELECT code FROM scp_inspections WHERE canopy_id = ?"
                    " AND status = 'recorded' ORDER BY code LIMIT 1",
                    "unverified inspection",
                    "scp_canopy_inspections_unverified",
                ),
            )
            entity.require_no_blockers(store, row, "solar canopy", blockers)

    entity.lifecycle_status(
        store,
        actor,
        table="scp_canopies",
        label="solar canopy",
        lookup=canopy_row,
        code=code,
        target=target,
        transitions=CANOPY_TRANSITIONS,
        audit_action="scpcanopy.status",
        entity="scp_canopy",
        spec=_SPEC,
        guard=guard,
    )
    return get_canopy(store, code)
