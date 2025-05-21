"""Seasonal allocations: water and energy capped together.

An allocation steers one system across a season -- dry, wet,
shoulder or drought response -- with a joint budget: litres of
water, watt-hours of energy and a minimum solar share of that
energy. Drafting keeps the joint budget coherent with the system
promise: water may not exceed the daily budget over the window,
and the implied specific energy may not breach the ceiling.
Activation is second-person, needs an active system and may not
overlap another active allocation; completion is refused while
a balance inside the window is still unverified, so a season
never closes on uncertified days.
"""

from __future__ import annotations

from datetime import date

from solvara import entity, errors, validate
from solvara import avnx_runs as runs
from solvara import avnx_systems as systems
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import half_up_div, require_bp, require_positive

ALLOCATION_KINDS = ("dry_season", "wet_season", "shoulder", "drought_response")
ALLOCATION_STATUSES = ("draft", "active", "completed", "cancelled")
ALLOCATION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "cancelled"),
    "active": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}

_SELECT = (
    "SELECT avnx_allocations.*, avnx_systems.code AS system_code,"
    " avnx_systems.status AS system_status"
    " FROM avnx_allocations"
    " JOIN avnx_systems ON avnx_systems.id = avnx_allocations.system_id"
)
_SPEC: entity.Spec = (
    "code",
    ("system", "system_code"),
    "system_status",
    "kind",
    "starts_on",
    "ends_on",
    "water_budget_litres",
    "energy_budget_wh",
    entity.kwh_field("energy_budget_kwh", "energy_budget_wh"),
    "min_solar_share_bp",
    entity.bp_field("min_solar_share_percent", "min_solar_share_bp"),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
allocation_row = entity.row_lookup(
    _SELECT, "avnx_allocations", "seasonal allocation", "avnx_allocation_not_found"
)


def window_days(row: Row) -> int:
    starts = date.fromisoformat(str(row["starts_on"]))
    ends = date.fromisoformat(str(row["ends_on"]))
    return (ends - starts).days


def present_allocation(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    days = window_days(row)
    water = int(row["water_budget_litres"])
    energy = int(row["energy_budget_wh"])
    min_solar = half_up_div(energy * int(row["min_solar_share_bp"]), 10_000)
    presented["window_days"] = days
    presented["daily_water_litres"] = half_up_div(water, days)
    presented["daily_energy_wh"] = half_up_div(energy, days)
    presented["implied_specific_energy_wh_per_m3"] = runs.specific_energy_wh_per_m3(
        water, energy
    )
    presented["min_solar_wh"] = min_solar
    presented["max_grid_wh"] = energy - min_solar
    return presented


get_allocation = entity.derived_presenter(allocation_row, present_allocation)
list_allocations = entity.presenting_lister(
    "list_allocations",
    _SELECT,
    _SPEC,
    "avnx_allocations.starts_on, avnx_allocations.code",
    (
        ("system_code", "avnx_systems.code", validate.optional_code),
        (
            "status",
            "avnx_allocations.status",
            validate.choice_filter(ALLOCATION_STATUSES, "status"),
        ),
        ("kind", "avnx_allocations.kind", validate.choice_filter(ALLOCATION_KINDS, "kind")),
    ),
    get_allocation,
)


def add_allocation(
    store: Store,
    actor: str,
    *,
    code: str,
    system_code: str,
    kind: str,
    starts_on: str,
    ends_on: str,
    water_budget_litres: int,
    energy_budget_wh: int,
    min_solar_share_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, ALLOCATION_KINDS, "kind")
    starts = parse_day(starts_on, "starts_on")
    ends = parse_day(ends_on, "ends_on")
    if ends <= starts:
        raise errors.ValidationError(
            "ends_on must fall after starts_on", code="avnx_allocation_window_invalid"
        )
    require_positive(water_budget_litres, "water_budget")
    require_positive(energy_budget_wh, "energy_budget")
    require_bp(min_solar_share_bp, "min_solar_share")
    note = validate.optional_text(note, "note")
    with store.transaction():
        system = systems.require_system(store, system_code)
        days = (ends - starts).days
        if water_budget_litres > int(system["daily_budget_litres"]) * days:
            raise errors.ValidationError(
                "water budget exceeds the daily budget over the window",
                code="avnx_allocation_water_above_daily_budget",
            )
        implied = runs.specific_energy_wh_per_m3(water_budget_litres, energy_budget_wh)
        if implied > int(system["max_energy_wh_per_m3"]):
            raise errors.ValidationError(
                f"implied specific energy {implied}Wh/m3 breaches the"
                f" system ceiling of {system['max_energy_wh_per_m3']}Wh/m3",
                code="avnx_specific_energy_above_ceiling",
            )
        return entity.create_row(
            store,
            actor,
            table="avnx_allocations",
            label="seasonal allocation",
            values={
                "code": code,
                "system_id": system["id"],
                "kind": kind,
                "starts_on": starts.isoformat(),
                "ends_on": ends.isoformat(),
                "water_budget_litres": water_budget_litres,
                "energy_budget_wh": energy_budget_wh,
                "min_solar_share_bp": min_solar_share_bp,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="avnxalloc.add",
            entity="avnx_allocation",
            detail=f"{system_code} {kind} {water_budget_litres}L {energy_budget_wh}Wh",
            present_row=lambda s, c: get_allocation(s, c),
        )


def set_allocation_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, ALLOCATION_STATUSES, "status")
    confirmed_on = day_or_today(on, "on") if target == "active" else None
    if on is not None and target != "active":
        parse_day(on, "on")
    with store.transaction():
        row: Row = allocation_row(store, code)

        def guard() -> None:
            if target == "active":
                entity.require_second_person(
                    row["created_by"],
                    actor,
                    "the person who drafted the allocation cannot activate it",
                )
                if str(confirmed_on) < str(row["starts_on"]):
                    raise errors.ValidationError(
                        "activation date precedes starts_on",
                        code="avnx_confirmed_before_start",
                    )
                systems.require_system(store, str(row["system_code"]), active=True)
                clash = entity.overlapping_code(
                    store,
                    "avnx_allocations",
                    equals={"system_id": row["system_id"]},
                    statuses=("active",),
                    row=row,
                )
                if clash is not None:
                    raise errors.ConflictError(
                        f"allocation {clash} is already active over this window",
                        code="avnx_allocation_overlap",
                    )
            if target == "completed":
                unverified = store.fetch_one(
                    "SELECT COUNT(*) AS n FROM avnx_balances"
                    " WHERE system_id = ? AND status = 'recorded'"
                    " AND recorded_on >= ? AND recorded_on < ?",
                    (row["system_id"], row["starts_on"], row["ends_on"]),
                )
                if unverified is not None and int(unverified["n"]):
                    raise errors.ConflictError(
                        "balances inside the allocation window are"
                        " still unverified",
                        code="avnx_allocation_unverified_balances",
                    )

        extra: dict[str, object] = {}
        if target == "active":
            extra = {"confirmed_by": actor, "confirmed_on": confirmed_on}
        entity.apply_status_change(
            store,
            actor,
            table="avnx_allocations",
            label="seasonal allocation",
            row=row,
            target=target,
            transitions=ALLOCATION_TRANSITIONS,
            audit_action="avnxalloc.status",
            entity="avnx_allocation",
            guard=guard,
            extra=extra,
        )
        return get_allocation(store, code)
