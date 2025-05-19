"""Agrivoltaic water-energy nexus systems: the promise register.

A system binds one site's irrigation water to the energy that
moves it. The register fixes what later records are judged
against: a daily water budget in litres, storage capacity, pump
power, a solar-share target and a specific-energy ceiling in
watt-hours per cubic metre pumped. Activation needs a
commissioned date; retiring is refused while a pumping run is
confirmed or a seasonal allocation is active, so committed water
never outlives the system that promised it. Storage autonomy in
days and the daily budget in cubic metres derive from the stored
litres, never from a typed figure.
"""

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import optional_day
from solvara.units import half_up_div, require_bp, require_non_negative, require_positive

WATER_SOURCES = (
    "borehole",
    "canal",
    "river",
    "recycled",
    "rainwater_harvest",
    "municipal",
)
IRRIGATION_METHODS = ("drip", "sprinkler", "pivot", "flood", "subsurface")
SYSTEM_STATUSES = ("draft", "active", "suspended", "retired")
SYSTEM_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}

_SELECT = (
    "SELECT avnx_systems.*, sites.code AS site_code FROM avnx_systems"
    " JOIN sites ON sites.id = avnx_systems.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "water_source",
    "irrigation_method",
    "irrigated_area_milli_ha",
    entity.milli_field("irrigated_area_ha", "irrigated_area_milli_ha"),
    "pump_power_w",
    entity.kw_field("pump_power_kw", "pump_power_w"),
    "storage_capacity_litres",
    "daily_budget_litres",
    "target_solar_share_bp",
    entity.bp_field("target_solar_share_percent", "target_solar_share_bp"),
    "max_energy_wh_per_m3",
    "status",
    "commissioned_on",
    "created_by",
    *entity.SPEC_TAIL,
)
system_row = entity.row_lookup(_SELECT, "avnx_systems", "nexus system", "avnx_system_not_found")


def present_system(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    budget = int(row["daily_budget_litres"])
    presented["daily_budget_m3_milli"] = budget
    presented["storage_capacity_m3_milli"] = int(row["storage_capacity_litres"])
    presented["storage_days_milli"] = half_up_div(
        int(row["storage_capacity_litres"]) * 1000, budget
    )
    presented["budget_litres_per_ha_milli"] = half_up_div(
        budget * 1_000_000, int(row["irrigated_area_milli_ha"])
    )
    presented["max_daily_energy_wh"] = half_up_div(
        budget * int(row["max_energy_wh_per_m3"]), 1000
    )
    return presented


get_system = entity.derived_presenter(system_row, present_system)
list_systems = entity.presenting_lister(
    "list_systems",
    _SELECT,
    _SPEC,
    "avnx_systems.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "avnx_systems.status", validate.choice_filter(SYSTEM_STATUSES, "status")),
        (
            "water_source",
            "avnx_systems.water_source",
            validate.choice_filter(WATER_SOURCES, "water_source"),
        ),
    ),
    get_system,
)


def require_system(store: Store, code: str, *, active: bool = False) -> Row:
    """System row for a child record; optionally only an active one."""
    row = system_row(store, code)
    if active and row["status"] != "active":
        raise errors.ConflictError(
            f"nexus system {code} is {row['status']}, not active",
            code="avnx_system_not_active",
        )
    if row["status"] == "retired":
        raise errors.ConflictError(f"nexus system {code} is retired", code="avnx_system_retired")
    return row


def add_system(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    water_source: str,
    irrigation_method: str,
    irrigated_area_milli_ha: int,
    pump_power_w: int,
    storage_capacity_litres: int,
    daily_budget_litres: int,
    target_solar_share_bp: int,
    max_energy_wh_per_m3: int,
    commissioned_on: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    water_source = validate.require_choice(water_source, WATER_SOURCES, "water_source")
    irrigation_method = validate.require_choice(
        irrigation_method, IRRIGATION_METHODS, "irrigation_method"
    )
    require_positive(irrigated_area_milli_ha, "irrigated_area")
    require_positive(pump_power_w, "pump_power")
    require_non_negative(storage_capacity_litres, "storage_capacity")
    require_positive(daily_budget_litres, "daily_budget")
    require_bp(target_solar_share_bp, "target_solar_share", positive=True)
    require_positive(max_energy_wh_per_m3, "max_energy_per_m3")
    if max_energy_wh_per_m3 > 10_000:
        raise errors.ValidationError(
            "specific energy ceiling must be at most 10000 Wh per m3",
            code="avnx_specific_energy_out_of_range",
        )
    commissioned = optional_day(commissioned_on, "commissioned_on")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="avnx_systems",
            label="nexus system",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "water_source": water_source,
                "irrigation_method": irrigation_method,
                "irrigated_area_milli_ha": irrigated_area_milli_ha,
                "pump_power_w": pump_power_w,
                "storage_capacity_litres": storage_capacity_litres,
                "daily_budget_litres": daily_budget_litres,
                "target_solar_share_bp": target_solar_share_bp,
                "max_energy_wh_per_m3": max_energy_wh_per_m3,
                "status": "draft",
                "commissioned_on": commissioned,
                "created_by": actor,
                "note": note,
            },
            audit_action="avnxsystem.add",
            entity="avnx_system",
            detail=f"{water_source} {irrigation_method} budget {daily_budget_litres}L/day",
            present_row=lambda s, c: get_system(s, c),
        )


def set_system_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, SYSTEM_STATUSES, "status")

    def guard(row: Row) -> None:
        if target == "active" and row["commissioned_on"] is None:
            raise errors.ConflictError(
                f"nexus system {code} has no commissioned_on date",
                code="avnx_system_not_commissioned",
            )
        if target == "retired":
            open_rows = store.fetch_one(
                "SELECT (SELECT COUNT(*) FROM avnx_pumping_runs"
                " WHERE system_id = ? AND status = 'confirmed')"
                " + (SELECT COUNT(*) FROM avnx_allocations"
                " WHERE system_id = ? AND status = 'active') AS n",
                (row["id"], row["id"]),
            )
            if open_rows is not None and int(open_rows["n"]):
                raise errors.ConflictError(
                    f"nexus system {code} still has confirmed pumping"
                    " runs or an active allocation",
                    code="avnx_system_commitments_open",
                )

    entity.lifecycle_status(
        store,
        actor,
        table="avnx_systems",
        label="nexus system",
        lookup=system_row,
        code=code,
        target=target,
        transitions=SYSTEM_TRANSITIONS,
        audit_action="avnxsystem.status",
        entity="avnx_system",
        spec=_SPEC,
        guard=guard,
    )
    return get_system(store, code)
