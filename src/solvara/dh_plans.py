"""Maintenance isolations and seasonal demand plans.

Split from dh_ops at the planning seam: regimes and daily records
stay there. An isolation takes a substation — or, with no
substation named, the whole network — out of service for
maintenance over a window; overlapping open isolations on the same
scope are refused, and an active isolation blocks substation
activation and meter readings. A seasonal plan forecasts demand
and peak for one season and year; approval is second-person and
refuses a forecast peak beyond network capacity plus active
storage discharge, so a plan that cannot be served is not approved
as if it could. Re-exported from dh_ops.
"""

from __future__ import annotations

from solvara import dh_substations, entity, errors, validate
from solvara import district_heat as dh
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive

ISOLATION_STATUSES = ("planned", "active", "completed", "cancelled")
ISOLATION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("active", "cancelled"),
    "active": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
PLAN_STATUSES = ("draft", "approved", "locked")
PLAN_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved",),
    "approved": ("locked",),
    "locked": (),
}

_ISOLATION_SELECT = (
    "SELECT dh_isolations.*, dh_networks.code AS network_code,"
    " dh_substations.code AS substation_code FROM dh_isolations"
    " JOIN dh_networks ON dh_networks.id = dh_isolations.network_id"
    " LEFT JOIN dh_substations ON dh_substations.id = dh_isolations.substation_id"
)
_ISOLATION_SPEC: entity.Spec = (
    "code",
    ("network", "network_code"),
    ("substation", "substation_code"),
    "reason",
    "starts_on",
    "ends_on",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
isolation_row = entity.row_lookup(_ISOLATION_SELECT, "dh_isolations", "heat isolation")


def present_isolation(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _ISOLATION_SPEC)
    presented["scope"] = "substation" if row["substation_id"] is not None else "network"
    presented["duration_days"] = (
        parse_day(str(row["ends_on"]), "ends_on") - parse_day(str(row["starts_on"]), "starts_on")
    ).days
    return presented


get_isolation = entity.derived_presenter(isolation_row, present_isolation)
list_isolations = entity.presenting_lister(
    "list_isolations",
    _ISOLATION_SELECT,
    _ISOLATION_SPEC,
    "dh_isolations.starts_on, dh_isolations.code",
    (
        ("network_code", "dh_networks.code", validate.optional_code),
        ("substation_code", "dh_substations.code", validate.optional_code),
        (
            "status",
            "dh_isolations.status",
            validate.choice_filter(ISOLATION_STATUSES, "status"),
        ),
    ),
    get_isolation,
)


def add_isolation(
    store: Store,
    actor: str,
    *,
    code: str,
    network_code: str,
    substation_code: str | None = None,
    reason: str,
    starts_on: str,
    ends_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    reason = validate.require_name(reason, "reason")
    start = parse_day(starts_on, "starts_on")
    end = parse_day(ends_on, "ends_on")
    if end <= start:
        raise errors.ValidationError(
            f"ends_on {end} must follow starts_on {start}", code="bad_period"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        network = dh.require_live_network(store, network_code)
        substation_id: int | None = None
        if substation_code:
            substation = dh_substations.require_live_substation(store, substation_code)
            if int(substation["network_id"]) != int(network["id"]):
                raise errors.ValidationError(
                    f"substation {substation_code} does not belong to network {network_code}",
                    code="substation_network_mismatch",
                )
            substation_id = int(substation["id"])
        overlap = store.fetch_one(
            "SELECT code FROM dh_isolations WHERE network_id = ?"
            " AND status IN ('planned','active')"
            " AND starts_on < ? AND ? < ends_on"
            " AND (substation_id IS NULL OR ? IS NULL OR substation_id = ?)"
            " ORDER BY code LIMIT 1",
            (
                network["id"],
                end.isoformat(),
                start.isoformat(),
                substation_id,
                substation_id,
            ),
        )
        if overlap is not None:
            raise errors.ConflictError(
                f"open isolation {overlap['code']} already covers part of this scope" " and window",
                code="isolation_overlap",
            )
        return entity.create_row(
            store,
            actor,
            table="dh_isolations",
            label="heat isolation",
            values={
                "code": code,
                "network_id": network["id"],
                "substation_id": substation_id,
                "reason": reason,
                "starts_on": start.isoformat(),
                "ends_on": end.isoformat(),
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="dhisolation.add",
            entity="dh_isolation",
            detail=f"isolation on {network_code}",
            present_row=lambda s, c: get_isolation(s, c),
        )


set_isolation_status = entity.status_setter(
    ISOLATION_STATUSES,
    table="dh_isolations",
    label="heat isolation",
    lookup=isolation_row,
    transitions=ISOLATION_TRANSITIONS,
    audit_action="dhisolation.status",
    entity="dh_isolation",
    get_one=get_isolation,
)

_PLAN_SELECT = (
    "SELECT dh_seasonal_plans.*, dh_networks.code AS network_code,"
    " dh_networks.capacity_w AS network_capacity_w FROM dh_seasonal_plans"
    " JOIN dh_networks ON dh_networks.id = dh_seasonal_plans.network_id"
)
_PLAN_SPEC: entity.Spec = (
    "code",
    ("network", "network_code"),
    "season",
    "year",
    "forecast_demand_wh",
    entity.kwh_field("forecast_demand_kwh", "forecast_demand_wh"),
    "forecast_peak_w",
    entity.kw_field("forecast_peak_kw", "forecast_peak_w"),
    "planned_supply_tenths_c",
    entity.tenths_field("planned_supply_c", "planned_supply_tenths_c"),
    "status",
    "created_by",
    "approved_by",
    "approved_on",
    *entity.SPEC_TAIL,
)
plan_row = entity.row_lookup(_PLAN_SELECT, "dh_seasonal_plans", "seasonal heat plan")


def _active_discharge_w(store: Store, network_id: int) -> int:
    row = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(max_discharge_w), 0) AS w FROM dh_storage_tanks"
            " WHERE network_id = ? AND status = 'active'",
            (network_id,),
        )
    )
    return int(row["w"])


def present_plan(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _PLAN_SPEC)
    discharge = _active_discharge_w(store, int(row["network_id"]))
    servable = int(row["network_capacity_w"]) + discharge
    presented["storage_discharge_w"] = discharge
    presented["servable_peak_w"] = servable
    presented["peak_vs_capacity_bp"] = ratio_bp(
        int(row["forecast_peak_w"]), int(row["network_capacity_w"])
    )
    presented["needs_storage"] = int(row["forecast_peak_w"]) > int(row["network_capacity_w"])
    presented["servable"] = int(row["forecast_peak_w"]) <= servable
    return presented


get_plan = entity.derived_presenter(plan_row, present_plan)
list_plans = entity.presenting_lister(
    "list_plans",
    _PLAN_SELECT,
    _PLAN_SPEC,
    "dh_seasonal_plans.year, dh_seasonal_plans.season, dh_seasonal_plans.code",
    (
        ("network_code", "dh_networks.code", validate.optional_code),
        ("status", "dh_seasonal_plans.status", validate.choice_filter(PLAN_STATUSES, "status")),
        ("season", "dh_seasonal_plans.season", validate.choice_filter(dh.SEASONS, "season")),
    ),
    get_plan,
)


def add_plan(
    store: Store,
    actor: str,
    *,
    code: str,
    network_code: str,
    season: str,
    year: int,
    forecast_demand_wh: int,
    forecast_peak_w: int,
    planned_supply_tenths_c: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    season = validate.require_choice(season, dh.SEASONS, "season")
    if not 2000 <= year <= 2200:
        raise errors.ValidationError("year must be between 2000 and 2200", code="bad_year")
    require_non_negative(forecast_demand_wh, "forecast_demand")
    require_positive(forecast_peak_w, "forecast_peak")
    note = validate.optional_text(note, "note")
    with store.transaction():
        network = dh.require_live_network(store, network_code)
        if planned_supply_tenths_c > int(network["design_supply_tenths_c"]) or (
            planned_supply_tenths_c < int(network["design_return_tenths_c"]) + 50
        ):
            raise errors.ValidationError(
                f"planned supply {planned_supply_tenths_c / 10:g} C sits outside network"
                f" {network_code} design regime",
                code="temp_outside_design",
            )
        duplicate = store.fetch_one(
            "SELECT code FROM dh_seasonal_plans WHERE network_id = ? AND season = ?"
            " AND year = ?",
            (network["id"], season, year),
        )
        if duplicate is not None:
            raise errors.ConflictError(
                f"network {network_code} already has {season} {year} plan {duplicate['code']}",
                code="plan_duplicate_season",
            )
        return entity.create_row(
            store,
            actor,
            table="dh_seasonal_plans",
            label="seasonal heat plan",
            values={
                "code": code,
                "network_id": network["id"],
                "season": season,
                "year": year,
                "forecast_demand_wh": forecast_demand_wh,
                "forecast_peak_w": forecast_peak_w,
                "planned_supply_tenths_c": planned_supply_tenths_c,
                "status": "draft",
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "note": note,
            },
            audit_action="dhseasonplan.add",
            entity="dh_seasonal_plan",
            detail=f"{season} {year} plan on {network_code}",
            present_row=lambda s, c: get_plan(s, c),
        )


def set_plan_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> approved (second person, servable peak) -> locked."""
    target = validate.require_choice(status, PLAN_STATUSES, "status")
    day = parse_day(on, "on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = plan_row(store, code)
        entity.check_transition(
            "seasonal heat plan", code, str(row["status"]), target, PLAN_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "approved":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"seasonal plan {code} was drafted by {actor};" " a second person must approve it",
            )
            servable = int(row["network_capacity_w"]) + _active_discharge_w(
                store, int(row["network_id"])
            )
            if int(row["forecast_peak_w"]) > servable:
                raise errors.ConflictError(
                    f"forecast peak {row['forecast_peak_w']} W exceeds servable"
                    f" {servable} W (network capacity plus active storage discharge)"
                    f" on {row['network_code']}",
                    code="plan_peak_unservable",
                )
            extra = {"approved_by": actor, "approved_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="dh_seasonal_plans",
            label="seasonal heat plan",
            row=row,
            target=target,
            transitions=PLAN_TRANSITIONS,
            audit_action="dhseasonplan.status",
            entity="dh_seasonal_plan",
            extra=extra,
        )
        return get_plan(store, code)
