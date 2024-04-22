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

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import half_up_div, ratio_bp, require_bp, require_non_negative, require_positive

BUILDING_KINDS = (
    "office",
    "retail",
    "warehouse",
    "school",
    "hospital",
    "residential",
    "industrial",
    "mixed_use",
    "other",
)
HEATING_FUELS = (
    "gas",
    "electric",
    "oil",
    "district_heat",
    "heat_pump",
    "biomass",
    "other",
)
BUILDING_STATUSES = ("draft", "active", "suspended", "retired")
BUILDING_TRANSITIONS = entity.DRAFT_ACTIVE_LIFECYCLE
AUDIT_LEVELS = ("walkthrough", "detailed", "investment_grade")
AUDIT_STATUSES = ("recorded", "verified", "void")
AUDIT_TRANSITIONS = entity.RECORDED_VERIFIED_LIFECYCLE

_BUILDING_SELECT = (
    "SELECT retrofit_buildings.*, sites.code AS site_code"
    " FROM retrofit_buildings"
    " JOIN sites ON sites.id = retrofit_buildings.site_id"
)
_BUILDING_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "kind",
    "floor_area_m2",
    "year_built",
    "baseline_energy_wh",
    entity.kwh_field("baseline_energy_kwh", "baseline_energy_wh"),
    "baseline_year",
    "heating_fuel",
    "status",
    "opened_on",
    "created_by",
    *entity.SPEC_TAIL,
)
building_row = entity.row_lookup(_BUILDING_SELECT, "retrofit_buildings", "building")

require_live_building = entity.status_guard(
    building_row,
    "building",
    forbidden={"retired": ("building_retired", "is retired")},
)
require_active_building = entity.status_guard(
    building_row,
    "building",
    forbidden={"retired": ("building_retired", "is retired")},
    required=("active", "building_not_active", "; retrofit work needs an active building"),
)


def present_building(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _BUILDING_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM retrofit_audits WHERE building_id = ?"
            "   AND status = 'verified') AS verified_audits,"
            " (SELECT COUNT(*) FROM retrofit_measures WHERE building_id = ?"
            "   AND status = 'proposed') AS proposed_measures,"
            " (SELECT COUNT(*) FROM retrofit_measures WHERE building_id = ?"
            "   AND status = 'approved') AS approved_measures,"
            " (SELECT COUNT(*) FROM retrofit_measures WHERE building_id = ?"
            "   AND status = 'installed') AS installed_measures,"
            " (SELECT COALESCE(SUM(est_annual_saving_wh), 0)"
            "   FROM retrofit_measures WHERE building_id = ?"
            "   AND status IN ('approved','installed'))"
            "   AS committed_saving_wh,"
            " (SELECT COUNT(*) FROM retrofit_packages WHERE building_id = ?"
            "   AND status IN ('draft','approved','in_progress'))"
            "   AS open_packages,"
            " (SELECT COALESCE(SUM(actual_cost_cents), 0)"
            "   FROM retrofit_installations"
            "   JOIN retrofit_packages"
            "     ON retrofit_packages.id = retrofit_installations.package_id"
            "   WHERE retrofit_packages.building_id = ?"
            "   AND retrofit_installations.status IN ('completed','verified'))"
            "   AS invested_cents,"
            " (SELECT COALESCE(SUM(baseline_wh + adjustment_wh - actual_wh), 0)"
            "   FROM retrofit_mv_records WHERE building_id = ?"
            "   AND status = 'verified') AS verified_saving_wh,"
            " (SELECT COALESCE(SUM(paid_cents), 0) FROM retrofit_incentives"
            "   WHERE building_id = ? AND status = 'paid')"
            "   AS incentives_paid_cents,"
            " (SELECT COUNT(*) FROM retrofit_complaints"
            "   WHERE building_id = ?"
            "   AND status IN ('open','investigating'))"
            "   AS open_complaints",
            (row["id"],) * 10,
        )
    )
    for key in (
        "verified_audits",
        "proposed_measures",
        "approved_measures",
        "installed_measures",
        "committed_saving_wh",
        "open_packages",
        "invested_cents",
        "verified_saving_wh",
        "incentives_paid_cents",
        "open_complaints",
    ):
        presented[key] = int(totals[key])
    baseline = int(row["baseline_energy_wh"])
    presented["baseline_intensity_wh_per_m2"] = half_up_div(baseline, int(row["floor_area_m2"]))
    presented["committed_saving_bp"] = ratio_bp(presented["committed_saving_wh"], baseline)
    presented["verified_saving_bp"] = ratio_bp(presented["verified_saving_wh"], baseline)
    presented["net_invested_cents"] = (
        presented["invested_cents"] - presented["incentives_paid_cents"]
    )
    return presented


get_building = entity.derived_presenter(building_row, present_building)
list_buildings = entity.presenting_lister(
    "list_buildings",
    _BUILDING_SELECT,
    _BUILDING_SPEC,
    "retrofit_buildings.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "retrofit_buildings.status",
            validate.choice_filter(BUILDING_STATUSES, "status"),
        ),
        ("kind", "retrofit_buildings.kind", validate.choice_filter(BUILDING_KINDS, "kind")),
    ),
    get_building,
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


def set_building_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> active (stamps opened_on) / suspended / retired."""
    target = validate.require_choice(status, BUILDING_STATUSES, "status")
    day = day_or_today(on)
    with store.transaction():
        row = building_row(store, code)
        entity.check_transition("building", code, str(row["status"]), target, BUILDING_TRANSITIONS)
        _building_status_guard(store, code, target)(row)
        extra: dict[str, object] = {}
        if target == "active" and row["opened_on"] is None:
            extra = {"opened_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="retrofit_buildings",
            label="building",
            row=row,
            target=target,
            transitions=BUILDING_TRANSITIONS,
            audit_action="rbbuilding.status",
            entity="retrofit_building",
            extra=extra,
        )
        return get_building(store, code)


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
    return entity.second_person_dated_status(
        store,
        actor,
        lookup=audit_row,
        get_one=get_audit,
        code=code,
        target=target,
        on=on,
        decision=_AUDIT_DECISION,
    )
