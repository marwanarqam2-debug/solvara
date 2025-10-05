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

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import optional_day
from solvara.units import half_up_div, ratio_bp, require_positive

STRUCTURES = ("single_post", "double_post", "long_span", "pergola")
DRAINAGES = ("gutter", "soakaway", "rain_garden", "direct")
CANOPY_STATUSES = ("draft", "active", "suspended", "retired")
CANOPY_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "suspended", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
# Module density over covered area, W/m2: below the floor the
# capacity is mistyped, above the ceiling it is not modules.
MIN_DENSITY_W_M2 = 60
MAX_DENSITY_W_M2 = 260
# Covered area per bay, m2, aisle share included.
MIN_AREA_PER_BAY_M2 = 12
MAX_AREA_PER_BAY_M2 = 45
MIN_CLEARANCE_MILLI_M = 2_200
MAX_CLEARANCE_MILLI_M = 6_000
MAX_TILT_MILLI_DEG = 35_000
# Design loads a parking canopy is built to, Pa.
MIN_SNOW_LOAD_PA = 300
MAX_SNOW_LOAD_PA = 5_000
MIN_WIND_LOAD_PA = 300
MAX_WIND_LOAD_PA = 3_000

_SELECT = (
    "SELECT scp_canopies.*, sites.code AS site_code FROM scp_canopies"
    " JOIN sites ON sites.id = scp_canopies.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "structure",
    "bay_capacity",
    "canopy_area_m2",
    "capacity_w",
    entity.kw_field("capacity_kw", "capacity_w"),
    "clearance_milli_m",
    entity.milli_field("clearance_m", "clearance_milli_m"),
    "tilt_milli_deg",
    entity.milli_field("tilt_deg", "tilt_milli_deg"),
    "azimuth_milli_deg",
    entity.milli_field("azimuth_deg", "azimuth_milli_deg"),
    "snow_load_pa",
    "wind_load_pa",
    "drainage",
    "status",
    "commissioned_on",
    "created_by",
    *entity.SPEC_TAIL,
)
canopy_row = entity.row_lookup(_SELECT, "scp_canopies", "solar canopy", "scp_canopy_not_found")


def present_canopy(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    counts = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM scp_bays WHERE canopy_id = ?"
            "   AND status <> 'retired') AS bays,"
            " (SELECT COUNT(*) FROM scp_bays WHERE canopy_id = ?"
            "   AND status = 'available') AS available_bays,"
            " (SELECT COUNT(*) FROM scp_bays WHERE canopy_id = ?"
            "   AND kind = 'ev' AND status <> 'retired') AS ev_bays,"
            " (SELECT COALESCE(SUM(charger_power_w), 0) FROM scp_bays"
            "   WHERE canopy_id = ? AND status = 'available')"
            "   AS charger_power_w,"
            " (SELECT COUNT(*) FROM scp_sessions"
            "   JOIN scp_bays ON scp_bays.id = scp_sessions.bay_id"
            "   WHERE scp_bays.canopy_id = ?"
            "   AND scp_sessions.status = 'confirmed') AS sessions,"
            " (SELECT COALESCE(SUM(scp_sessions.energy_wh), 0)"
            "   FROM scp_sessions"
            "   JOIN scp_bays ON scp_bays.id = scp_sessions.bay_id"
            "   WHERE scp_bays.canopy_id = ?"
            "   AND scp_sessions.status = 'confirmed') AS energy_wh,"
            " (SELECT COALESCE(SUM(scp_sessions.solar_wh), 0)"
            "   FROM scp_sessions"
            "   JOIN scp_bays ON scp_bays.id = scp_sessions.bay_id"
            "   WHERE scp_bays.canopy_id = ?"
            "   AND scp_sessions.status = 'confirmed') AS solar_wh,"
            " (SELECT COUNT(*) FROM scp_inspections"
            "   WHERE canopy_id = ? AND status = 'recorded')"
            "   AS unverified_inspections",
            (row["id"],) * 8,
        )
    )
    presented.update(
        entity.int_totals(
            counts,
            "bays",
            "available_bays",
            "ev_bays",
            "charger_power_w",
            "sessions",
            "energy_wh",
            "solar_wh",
            "unverified_inspections",
        )
    )
    area = int(row["canopy_area_m2"])
    capacity = int(row["capacity_w"])
    presented["density_w_m2"] = half_up_div(capacity, area)
    presented["area_per_bay_m2"] = half_up_div(area, int(row["bay_capacity"]))
    presented["capacity_per_bay_w"] = half_up_div(capacity, int(row["bay_capacity"]))
    presented["bay_fill_bp"] = ratio_bp(int(counts["bays"]), int(row["bay_capacity"]))
    presented["solar_share_bp"] = ratio_bp(int(counts["solar_wh"]), int(counts["energy_wh"]))
    # Snow load over the whole roof, as a mass equivalent.
    presented["snow_load_kg"] = half_up_div(int(row["snow_load_pa"]) * area, 10)
    return presented


get_canopy = entity.derived_presenter(canopy_row, present_canopy)
list_canopies = entity.presenting_lister(
    "list_canopies",
    _SELECT,
    _SPEC,
    "scp_canopies.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "scp_canopies.status", validate.choice_filter(CANOPY_STATUSES, "status")),
        ("structure", "scp_canopies.structure", validate.choice_filter(STRUCTURES, "structure")),
        ("drainage", "scp_canopies.drainage", validate.choice_filter(DRAINAGES, "drainage")),
    ),
    get_canopy,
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
            for sql, label, error_code in blockers:
                found = store.fetch_one(sql, (row["id"],))
                if found is not None:
                    raise errors.ConflictError(
                        f"solar canopy {code} still has {label} {found['code']}",
                        code=error_code,
                    )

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
