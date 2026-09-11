"""Retrofit buildings and their energy audits.

A building is the unit a retrofit programme works on: floor area,
year built, heating fuel and an annual baseline energy use for a
named baseline year, so every later saving claim is judged against
one recorded denominator instead of a moving estimate. Buildings
register draft, open active and may suspend; retirement is refused
while a package is still open, so work in progress is never
orphaned by closing its building.

An audit records what an auditor found: level (walkthrough,
detailed, investment-grade), the audited baseline and the
recommended saving share. Only a verified audit — second person,
dated no earlier than the audit itself — may anchor measures, so
an unverified recommendation can never justify spending.
"""

from __future__ import annotations  # noqa: I001

from collections.abc import Callable

from solvara import entity, errors, sites, validate
from solvara.entity_decisions import second_person_dated_status
from solvara.entity_setters import OpenedDecision, opened_status_setter
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import half_up_div, ratio_bp, require_bp, require_non_negative, require_positive

from solvara.retrofit_buildings_records import (
    BUILDING_KINDS as BUILDING_KINDS,
    HEATING_FUELS as HEATING_FUELS,
    BUILDING_STATUSES as BUILDING_STATUSES,
    BUILDING_TRANSITIONS as BUILDING_TRANSITIONS,
    AUDIT_LEVELS as AUDIT_LEVELS,
    AUDIT_STATUSES as AUDIT_STATUSES,
    AUDIT_TRANSITIONS as AUDIT_TRANSITIONS,
    _BUILDING_SELECT as _BUILDING_SELECT,
    _BUILDING_SPEC as _BUILDING_SPEC,
    building_row as building_row,
    require_live_building as require_live_building,
    require_active_building as require_active_building,
    present_building as present_building,
    get_building as get_building,
    list_buildings as list_buildings,
)


def add_building(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    kind: str,
    floor_area_m2: int,
    year_built: int,
    baseline_energy_wh: int,
    baseline_year: int,
    heating_fuel: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    kind = validate.require_choice(kind, BUILDING_KINDS, "kind")
    heating_fuel = validate.require_choice(heating_fuel, HEATING_FUELS, "heating_fuel")
    require_positive(floor_area_m2, "floor_area_m2")
    if not 1600 <= year_built <= 2100:
        raise errors.ValidationError(
            f"year_built must be 1600..2100: {year_built}", code="year_out_of_range"
        )
    require_non_negative(baseline_energy_wh, "baseline_energy")
    if not 1990 <= baseline_year <= 2100:
        raise errors.ValidationError(
            f"baseline_year must be 1990..2100: {baseline_year}",
            code="year_out_of_range",
        )
    if baseline_year < year_built:
        raise errors.ValidationError(
            f"baseline_year {baseline_year} precedes year_built {year_built}",
            code="baseline_before_built",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="retrofit_buildings",
            label="building",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "kind": kind,
                "floor_area_m2": floor_area_m2,
                "year_built": year_built,
                "baseline_energy_wh": baseline_energy_wh,
                "baseline_year": baseline_year,
                "heating_fuel": heating_fuel,
                "status": "draft",
                "opened_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="rbbuilding.add",
            entity="retrofit_building",
            detail=f"{kind} building {name} at {site_code}",
            present_row=lambda s, c: get_building(s, c),
        )


def _building_status_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "retired":
            open_package = store.fetch_one(
                "SELECT code FROM retrofit_packages WHERE building_id = ?"
                " AND status IN ('draft','approved','in_progress')"
                " ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if open_package is not None:
                raise errors.ConflictError(
                    f"building {code} still has open package {open_package['code']}",
                    code="building_packages_open",
                )

    return guard


_BUILDING_DECISION = OpenedDecision(
    audit_action="rbbuilding.status",
    entity="retrofit_building",
    label="building",
    table="retrofit_buildings",
    transitions=BUILDING_TRANSITIONS,
)


set_building_status = opened_status_setter(
    BUILDING_STATUSES,
    lookup=building_row,
    get_one=get_building,
    decision=_BUILDING_DECISION,
    guard_factory=_building_status_guard,
)


_AUDIT_SELECT = (
    "SELECT retrofit_audits.*, retrofit_buildings.code AS building_code,"
    " retrofit_buildings.baseline_energy_wh AS building_baseline_wh"
    " FROM retrofit_audits"
    " JOIN retrofit_buildings"
    "   ON retrofit_buildings.id = retrofit_audits.building_id"
)
_AUDIT_SPEC: entity.Spec = (
    "code",
    ("building", "building_code"),
    "audit_level",
    "auditor",
    "audited_on",
    "baseline_wh",
    entity.kwh_field("baseline_kwh", "baseline_wh"),
    "recommended_saving_bp",
    entity.bp_field("recommended_saving_percent", "recommended_saving_bp"),
    "cost_cents",
    entity.cents_field("cost_usd", "cost_cents"),
    "status",
    "verified_by",
    "verified_on",
    "created_by",
    *entity.SPEC_TAIL,
)
audit_row = entity.row_lookup(_AUDIT_SELECT, "retrofit_audits", "energy audit")


def present_audit(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _AUDIT_SPEC)
    presented["recommended_saving_wh"] = half_up_div(
        int(row["baseline_wh"]) * int(row["recommended_saving_bp"]), 10_000
    )
    presented["baseline_vs_building_bp"] = ratio_bp(
        int(row["baseline_wh"]) - int(row["building_baseline_wh"]),
        int(row["building_baseline_wh"]),
    )
    return presented


get_audit = entity.derived_presenter(audit_row, present_audit)
list_audits = entity.presenting_lister(
    "list_audits",
    _AUDIT_SELECT,
    _AUDIT_SPEC,
    "retrofit_audits.audited_on, retrofit_audits.code",
    (
        ("building_code", "retrofit_buildings.code", validate.optional_code),
        ("status", "retrofit_audits.status", validate.choice_filter(AUDIT_STATUSES, "status")),
        (
            "audit_level",
            "retrofit_audits.audit_level",
            validate.choice_filter(AUDIT_LEVELS, "audit_level"),
        ),
    ),
    get_audit,
)


def add_audit(
    store: Store,
    actor: str,
    *,
    code: str,
    building_code: str,
    audit_level: str,
    auditor: str,
    audited_on: str,
    baseline_wh: int,
    recommended_saving_bp: int,
    cost_cents: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    audit_level = validate.require_choice(audit_level, AUDIT_LEVELS, "audit_level")
    auditor = validate.require_name(auditor, "auditor")
    day = parse_day(audited_on, "audited_on").isoformat()
    require_positive(baseline_wh, "baseline")
    require_bp(recommended_saving_bp, "recommended_saving")
    require_non_negative(cost_cents, "cost")
    note = validate.optional_text(note, "note")
    with store.transaction():
        building = require_live_building(store, building_code)
        return entity.create_row(
            store,
            actor,
            table="retrofit_audits",
            label="energy audit",
            values={
                "code": code,
                "building_id": building["id"],
                "audit_level": audit_level,
                "auditor": auditor,
                "audited_on": day,
                "baseline_wh": baseline_wh,
                "recommended_saving_bp": recommended_saving_bp,
                "cost_cents": cost_cents,
                "status": "recorded",
                "verified_by": None,
                "verified_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="rbaudit.add",
            entity="retrofit_audit",
            detail=f"{audit_level} audit of {building_code} by {auditor}",
            present_row=lambda s, c: get_audit(s, c),
        )


_AUDIT_DECISION = entity.DatedDecision(
    anchor_column="audited_on",
    audit_action="rbaudit.status",
    before_code="verified_before_audited",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="retrofit_audit",
    label="energy audit",
    message="energy audit {code} was recorded by {actor}; a second person must verify it",
    on_column="verified_on",
    table="retrofit_audits",
    transitions=AUDIT_TRANSITIONS,
)


def set_audit_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """recorded -> verified (second person, dated) / void."""
    target = validate.require_choice(status, AUDIT_STATUSES, "status")
    return second_person_dated_status(
        store,
        actor,
        lookup=audit_row,
        get_one=get_audit,
        code=code,
        target=target,
        on=on,
        decision=_AUDIT_DECISION,
    )
