"""Pumping runs: one day's water moved, and the energy it took.

A run states duration, litres pumped, total energy and the
solar-origin share of that energy. Drafting checks the physics
against the system promise: energy may not exceed pump power over
the duration, solar share must match the named source (direct
solar is all solar; grid and diesel carry none), and specific
energy -- watt-hours per cubic metre, derived, never typed --
may not breach the system's ceiling. Confirmation is
second-person and is the moment water is committed: the system
must be active and confirmed plus completed runs that day must
stay inside the daily water budget.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import avnx_systems as systems
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import half_up_div, ratio_bp, require_non_negative, require_positive

ENERGY_SOURCES = ("solar_direct", "battery", "grid", "diesel_backup", "mixed")
RUN_STATUSES = ("planned", "confirmed", "completed", "cancelled")
RUN_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("confirmed", "cancelled"),
    "confirmed": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}

_SELECT = (
    "SELECT avnx_pumping_runs.*, avnx_systems.code AS system_code,"
    " avnx_systems.status AS system_status,"
    " avnx_systems.daily_budget_litres AS daily_budget_litres,"
    " avnx_systems.target_solar_share_bp AS target_solar_share_bp,"
    " avnx_systems.max_energy_wh_per_m3 AS max_energy_wh_per_m3"
    " FROM avnx_pumping_runs"
    " JOIN avnx_systems ON avnx_systems.id = avnx_pumping_runs.system_id"
)
_SPEC: entity.Spec = (
    "code",
    ("system", "system_code"),
    "system_status",
    "run_on",
    "energy_source",
    "duration_minutes",
    "water_litres",
    "energy_wh",
    entity.kwh_field("energy_kwh", "energy_wh"),
    "solar_wh",
    entity.kwh_field("solar_kwh", "solar_wh"),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
run_row = entity.row_lookup(_SELECT, "avnx_pumping_runs", "pumping run", "avnx_run_not_found")


def specific_energy_wh_per_m3(water_litres: int, energy_wh: int) -> int:
    """Derived specific energy: Wh per cubic metre pumped, half-up."""
    return half_up_div(energy_wh * 1000, water_litres)


def present_run(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    water = int(row["water_litres"])
    energy = int(row["energy_wh"])
    solar = int(row["solar_wh"])
    presented["water_m3_milli"] = water
    presented["grid_wh"] = energy - solar
    presented["solar_share_bp"] = ratio_bp(solar, energy)
    presented["specific_energy_wh_per_m3"] = specific_energy_wh_per_m3(water, energy)
    presented["flow_litres_per_minute_milli"] = half_up_div(
        water * 1000, int(row["duration_minutes"])
    )
    presented["budget_share_bp"] = ratio_bp(water, int(row["daily_budget_litres"]))
    presented["meets_solar_target"] = (
        ratio_bp(solar, energy) or 0
    ) >= int(row["target_solar_share_bp"])
    return presented


get_run = entity.derived_presenter(run_row, present_run)
list_runs = entity.presenting_lister(
    "list_runs",
    _SELECT,
    _SPEC,
    "avnx_pumping_runs.run_on, avnx_pumping_runs.code",
    (
        ("system_code", "avnx_systems.code", validate.optional_code),
        ("status", "avnx_pumping_runs.status", validate.choice_filter(RUN_STATUSES, "status")),
        (
            "energy_source",
            "avnx_pumping_runs.energy_source",
            validate.choice_filter(ENERGY_SOURCES, "energy_source"),
        ),
    ),
    get_run,
)


def add_run(
    store: Store,
    actor: str,
    *,
    code: str,
    system_code: str,
    run_on: str,
    energy_source: str,
    duration_minutes: int,
    water_litres: int,
    energy_wh: int,
    solar_wh: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    run_day = parse_day(run_on, "run_on").isoformat()
    energy_source = validate.require_choice(energy_source, ENERGY_SOURCES, "energy_source")
    if not 1 <= duration_minutes <= 1440:
        raise errors.ValidationError(
            "duration must be between 1 and 1440 minutes", code="avnx_duration_out_of_range"
        )
    require_positive(water_litres, "water")
    require_positive(energy_wh, "energy")
    require_non_negative(solar_wh, "solar_energy")
    if solar_wh > energy_wh:
        raise errors.ValidationError(
            "solar energy exceeds total energy", code="avnx_solar_above_energy"
        )
    if energy_source == "solar_direct" and solar_wh != energy_wh:
        raise errors.ValidationError(
            "a solar_direct run is all solar energy", code="avnx_solar_share_mismatch"
        )
    if energy_source in ("grid", "diesel_backup") and solar_wh:
        raise errors.ValidationError(
            f"a {energy_source} run carries no solar energy", code="avnx_solar_share_mismatch"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        system = systems.require_system(store, system_code)
        if system["status"] == "draft":
            raise errors.ConflictError(
                f"nexus system {system_code} is still draft; pumping"
                " runs start once it is commissioned",
                code="avnx_system_not_active",
            )
        if energy_wh * 60 > int(system["pump_power_w"]) * duration_minutes:
            raise errors.ValidationError(
                "energy exceeds pump power over the run duration",
                code="avnx_energy_exceeds_pump_power",
            )
        specific = specific_energy_wh_per_m3(water_litres, energy_wh)
        if specific > int(system["max_energy_wh_per_m3"]):
            raise errors.ValidationError(
                f"specific energy {specific}Wh/m3 breaches the system"
                f" ceiling of {system['max_energy_wh_per_m3']}Wh/m3",
                code="avnx_specific_energy_above_ceiling",
            )
        return entity.create_row(
            store,
            actor,
            table="avnx_pumping_runs",
            label="pumping run",
            values={
                "code": code,
                "system_id": system["id"],
                "run_on": run_day,
                "energy_source": energy_source,
                "duration_minutes": duration_minutes,
                "water_litres": water_litres,
                "energy_wh": energy_wh,
                "solar_wh": solar_wh,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="avnxrun.add",
            entity="avnx_run",
            detail=f"{system_code} {water_litres}L {energy_wh}Wh on {run_day}",
            present_row=lambda s, c: get_run(s, c),
        )


def set_run_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, RUN_STATUSES, "status")
    confirmed_on = day_or_today(on, "on") if target == "confirmed" else None
    if on is not None and target != "confirmed":
        parse_day(on, "on")
    with store.transaction():
        row: Row = run_row(store, code)

        def guard() -> None:
            if target != "confirmed":
                return
            entity.require_second_person(
                row["created_by"],
                actor,
                "the person who planned the pumping run cannot confirm it",
            )
            if str(confirmed_on) < str(row["run_on"]):
                raise errors.ValidationError(
                    "confirmation date precedes run_on", code="avnx_confirmed_before_run"
                )
            system = systems.require_system(store, str(row["system_code"]), active=True)
            committed = store.fetch_one(
                "SELECT COALESCE(SUM(water_litres), 0) AS litres"
                " FROM avnx_pumping_runs WHERE system_id = ? AND run_on = ?"
                " AND status IN ('confirmed','completed') AND id <> ?",
                (row["system_id"], row["run_on"], row["id"]),
            )
            used = int(committed["litres"]) if committed is not None else 0
            if used + int(row["water_litres"]) > int(system["daily_budget_litres"]):
                raise errors.ConflictError(
                    "confirmed pumping that day would exceed the daily"
                    f" water budget of {system['daily_budget_litres']}L",
                    code="avnx_daily_budget_exceeded",
                )

        extra: dict[str, object] = {}
        if target == "confirmed":
            extra = {"confirmed_by": actor, "confirmed_on": confirmed_on}
        entity.apply_status_change(
            store,
            actor,
            table="avnx_pumping_runs",
            label="pumping run",
            row=row,
            target=target,
            transitions=RUN_TRANSITIONS,
            audit_action="avnxrun.status",
            entity="avnx_run",
            guard=guard,
            extra=extra,
        )
        return get_run(store, code)
