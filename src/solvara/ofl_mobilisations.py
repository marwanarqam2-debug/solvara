"""Mobilisations: a campaign package staged from one O&M base.

A mobilisation states the campaign kind, its window, how many
turbines it plans to touch, the technicians, vessel days and
helicopter hours it consumes and the budget in exact cents.
Drafting refuses a package with neither vessel days nor helicopter
hours -- offshore work that cannot reach the field is not a
mobilisation -- and caps technicians per planned turbine so a
keying error cannot crew a campaign with an army. Activation is
second-person, needs the base active, and may not overlap another
active mobilisation of the same kind from the same base, so two
gearbox campaigns never promise the same quay twice. Duration,
technician-days, budget per turbine and per technician-day derive
from the stored integers.
"""

from __future__ import annotations

from datetime import date

from solvara import entity, errors, validate
from solvara import ofl_bases as bases
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import format_cents, half_up_div, require_non_negative, require_positive

MOBILISATION_KINDS = (
    "annual_service",
    "major_component",
    "cable_repair",
    "blade_campaign",
    "substation",
    "inspection",
)
MOBILISATION_STATUSES = ("draft", "active", "completed", "cancelled")
MOBILISATION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "cancelled"),
    "active": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
MAX_TECHNICIANS_PER_TURBINE = 24

_SELECT = (
    "SELECT ofl_mobilisations.*, ofl_bases.code AS base_code,"
    " ofl_bases.status AS base_status"
    " FROM ofl_mobilisations"
    " JOIN ofl_bases ON ofl_bases.id = ofl_mobilisations.base_id"
)
_SPEC: entity.Spec = (
    "code",
    ("base", "base_code"),
    "base_status",
    "kind",
    "starts_on",
    "ends_on",
    "planned_turbines",
    "technician_count",
    "vessel_days",
    "helicopter_milli_hours",
    entity.milli_field("helicopter_hours", "helicopter_milli_hours"),
    "budget_cents",
    entity.cents_field("budget", "budget_cents"),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
mobilisation_row = entity.row_lookup(
    _SELECT, "ofl_mobilisations", "mobilisation", "ofl_mobilisation_not_found"
)


def present_mobilisation(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    starts = date.fromisoformat(str(row["starts_on"]))
    ends = date.fromisoformat(str(row["ends_on"]))
    days = (ends - starts).days
    technicians = int(row["technician_count"])
    turbines = int(row["planned_turbines"])
    budget = int(row["budget_cents"])
    presented["duration_days"] = days
    presented["technician_days"] = technicians * days
    presented["turbines_per_day_milli"] = half_up_div(turbines * 1000, days)
    presented["budget_per_turbine_cents"] = half_up_div(budget, turbines)
    presented["budget_per_technician_day_cents"] = half_up_div(budget, technicians * days)
    presented["vessel_days_per_turbine_milli"] = half_up_div(
        int(row["vessel_days"]) * 1000, turbines
    )
    presented["budget_display"] = format_cents(budget)
    return presented


get_mobilisation = entity.derived_presenter(mobilisation_row, present_mobilisation)
list_mobilisations = entity.presenting_lister(
    "list_mobilisations",
    _SELECT,
    _SPEC,
    "ofl_mobilisations.starts_on, ofl_mobilisations.code",
    (
        ("base_code", "ofl_bases.code", validate.optional_code),
        (
            "status",
            "ofl_mobilisations.status",
            validate.choice_filter(MOBILISATION_STATUSES, "status"),
        ),
        ("kind", "ofl_mobilisations.kind", validate.choice_filter(MOBILISATION_KINDS, "kind")),
    ),
    get_mobilisation,
)


def add_mobilisation(
    store: Store,
    actor: str,
    *,
    code: str,
    base_code: str,
    kind: str,
    starts_on: str,
    ends_on: str,
    planned_turbines: int,
    technician_count: int,
    vessel_days: int,
    helicopter_milli_hours: int,
    budget_cents: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, MOBILISATION_KINDS, "kind")
    starts = parse_day(starts_on, "starts_on")
    ends = parse_day(ends_on, "ends_on")
    if ends <= starts:
        raise errors.ValidationError(
            "mobilisation ends_on must follow starts_on", code="ofl_window_inverted"
        )
    require_positive(planned_turbines, "planned_turbines")
    require_positive(technician_count, "technician_count")
    if technician_count > planned_turbines * MAX_TECHNICIANS_PER_TURBINE:
        raise errors.ValidationError(
            f"at most {MAX_TECHNICIANS_PER_TURBINE} technicians per planned turbine",
            code="ofl_crew_out_of_range",
        )
    require_non_negative(vessel_days, "vessel_days")
    require_non_negative(helicopter_milli_hours, "helicopter_hours")
    if vessel_days == 0 and helicopter_milli_hours == 0:
        raise errors.ValidationError(
            "a mobilisation needs vessel days or helicopter hours to reach the field",
            code="ofl_no_access_means",
        )
    require_positive(budget_cents, "budget")
    note = validate.optional_text(note, "note")
    with store.transaction():
        base = bases.require_base(store, base_code)
        return entity.create_row(
            store,
            actor,
            table="ofl_mobilisations",
            label="mobilisation",
            values={
                "code": code,
                "base_id": base["id"],
                "kind": kind,
                "starts_on": starts.isoformat(),
                "ends_on": ends.isoformat(),
                "planned_turbines": planned_turbines,
                "technician_count": technician_count,
                "vessel_days": vessel_days,
                "helicopter_milli_hours": helicopter_milli_hours,
                "budget_cents": budget_cents,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="oflmob.add",
            entity="ofl_mobilisation",
            detail=(
                f"{base_code} {kind} {planned_turbines} turbines"
                f" {starts.isoformat()}..{ends.isoformat()}"
            ),
            present_row=lambda s, c: get_mobilisation(s, c),
        )


def set_mobilisation_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, MOBILISATION_STATUSES, "status")
    confirmed_on = day_or_today(on, "on") if target == "active" else None
    if on is not None and target != "active":
        parse_day(on, "on")
    with store.transaction():
        row: Row = mobilisation_row(store, code)

        def guard() -> None:
            if target != "active":
                return
            entity.require_second_person(
                row["created_by"],
                actor,
                "the person who drafted the mobilisation cannot activate it",
            )
            if str(confirmed_on) < str(row["starts_on"]):
                raise errors.ValidationError(
                    "confirmation date precedes starts_on",
                    code="ofl_confirmed_before_start",
                )
            bases.require_base(store, str(row["base_code"]), active=True)
            clash = store.fetch_one(
                "SELECT code FROM ofl_mobilisations"
                " WHERE base_id = ? AND kind = ? AND status = 'active'"
                " AND id <> ? AND starts_on < ? AND ends_on > ?"
                " ORDER BY starts_on, id LIMIT 1",
                (row["base_id"], row["kind"], row["id"], row["ends_on"], row["starts_on"]),
            )
            if clash is not None:
                raise errors.ConflictError(
                    f"active {row['kind']} mobilisation {clash['code']}"
                    " already covers this window from the same base",
                    code="ofl_mobilisation_overlap",
                )

        extra: dict[str, object] = {}
        if target == "active":
            extra = {"confirmed_by": actor, "confirmed_on": confirmed_on}
        entity.apply_status_change(
            store,
            actor,
            table="ofl_mobilisations",
            label="mobilisation",
            row=row,
            target=target,
            transitions=MOBILISATION_TRANSITIONS,
            audit_action="oflmob.status",
            entity="ofl_mobilisation",
            guard=guard,
            extra=extra,
        )
        return get_mobilisation(store, code)
