"""Temperature regimes, daily records, isolations, seasonal plans.

A regime is the supply/return pair a network runs for one season
over an effective window, inside the design regime; two active
regimes for the same network and season may not overlap, so the
operating point is never ambiguous. A daily record states supplied
and delivered watt-hours, the peak and the mean temperatures;
delivered may not exceed supplied and the peak may not exceed
network capacity, so the derived loss is exact and never negative.
Confirmation is second-person, locking is final.

An isolation takes a substation — or, with no substation named,
the whole network — out of service for maintenance over a window;
overlapping open isolations on the same scope are refused, and an
active isolation blocks substation activation and meter readings.
A seasonal plan forecasts demand and peak for one season and year;
approval is second-person and refuses a forecast peak beyond
network capacity plus active storage discharge, so a plan that
cannot be served is not approved as if it could.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import dh_substations, entity, errors, validate
from solvara import district_heat as dh
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import format_kwh, ratio_bp, require_non_negative, require_positive

REGIME_STATUSES = ("draft", "active", "retired")
REGIME_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("retired",),
    "retired": (),
}
DAILY_STATUSES = ("draft", "confirmed", "locked")
DAILY_TRANSITIONS = entity.CONFIRMED_LOCKED_LIFECYCLE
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

_REGIME_SELECT = (
    "SELECT dh_regimes.*, dh_networks.code AS network_code,"
    " dh_networks.status AS network_status FROM dh_regimes"
    " JOIN dh_networks ON dh_networks.id = dh_regimes.network_id"
)
_REGIME_SPEC: entity.Spec = (
    "code",
    ("network", "network_code"),
    "name",
    "season",
    "supply_tenths_c",
    entity.tenths_field("supply_c", "supply_tenths_c"),
    "return_tenths_c",
    entity.tenths_field("return_c", "return_tenths_c"),
    "effective_from",
    "effective_to",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
regime_row = entity.row_lookup(_REGIME_SELECT, "dh_regimes", "temperature regime")


def present_regime(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _REGIME_SPEC)
    presented["delta_tenths_c"] = int(row["supply_tenths_c"]) - int(row["return_tenths_c"])
    days = (
        parse_day(str(row["effective_to"]), "effective_to")
        - parse_day(str(row["effective_from"]), "effective_from")
    ).days
    presented["effective_days"] = days
    return presented


get_regime = entity.derived_presenter(regime_row, present_regime)
list_regimes = entity.presenting_lister(
    "list_regimes",
    _REGIME_SELECT,
    _REGIME_SPEC,
    "dh_regimes.effective_from, dh_regimes.code",
    (
        ("network_code", "dh_networks.code", validate.optional_code),
        ("status", "dh_regimes.status", validate.choice_filter(REGIME_STATUSES, "status")),
        ("season", "dh_regimes.season", validate.choice_filter(dh.SEASONS, "season")),
    ),
    get_regime,
)


def add_regime(
    store: Store,
    actor: str,
    *,
    code: str,
    network_code: str,
    name: str,
    season: str,
    supply_tenths_c: int,
    return_tenths_c: int,
    effective_from: str,
    effective_to: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    season = validate.require_choice(season, dh.SEASONS, "season")
    dh.require_temps(supply_tenths_c, return_tenths_c, 50)
    start = parse_day(effective_from, "effective_from")
    end = parse_day(effective_to, "effective_to")
    if end <= start:
        raise errors.ValidationError(
            f"effective_to {end} must follow effective_from {start}", code="bad_period"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        network = dh.require_live_network(store, network_code)
        dh.require_within_design(network, supply_tenths_c, return_tenths_c)
        return entity.create_row(
            store,
            actor,
            table="dh_regimes",
            label="temperature regime",
            values={
                "code": code,
                "network_id": network["id"],
                "name": name,
                "season": season,
                "supply_tenths_c": supply_tenths_c,
                "return_tenths_c": return_tenths_c,
                "effective_from": start.isoformat(),
                "effective_to": end.isoformat(),
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="dhregime.add",
            entity="dh_regime",
            detail=f"{season} regime on {network_code}",
            present_row=lambda s, c: get_regime(s, c),
        )


def _regime_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active":
            if row["network_status"] == "retired":
                raise errors.ConflictError(
                    f"heat network {row['network_code']} is retired", code="network_retired"
                )
            overlap = store.fetch_one(
                "SELECT code FROM dh_regimes WHERE network_id = ? AND season = ?"
                " AND status = 'active' AND id != ?"
                " AND effective_from < ? AND ? < effective_to ORDER BY code LIMIT 1",
                (
                    row["network_id"],
                    row["season"],
                    row["id"],
                    row["effective_to"],
                    row["effective_from"],
                ),
            )
            if overlap is not None:
                raise errors.ConflictError(
                    f"active {row['season']} regime {overlap['code']} already covers part of"
                    f" this window on network {row['network_code']}",
                    code="regime_overlap",
                )

    return guard


set_regime_status = entity.status_setter(
    REGIME_STATUSES,
    table="dh_regimes",
    label="temperature regime",
    lookup=regime_row,
    transitions=REGIME_TRANSITIONS,
    audit_action="dhregime.status",
    entity="dh_regime",
    get_one=get_regime,
    guard_factory=_regime_guard,
)

_DAILY_SELECT = (
    "SELECT dh_daily_records.*, dh_networks.code AS network_code,"
    " dh_networks.capacity_w AS network_capacity_w,"
    " dh_networks.loss_target_bp AS loss_target_bp FROM dh_daily_records"
    " JOIN dh_networks ON dh_networks.id = dh_daily_records.network_id"
)
_DAILY_SPEC: entity.Spec = (
    "code",
    ("network", "network_code"),
    "period_on",
    "supplied_wh",
    entity.kwh_field("supplied_kwh", "supplied_wh"),
    "delivered_wh",
    entity.kwh_field("delivered_kwh", "delivered_wh"),
    "peak_w",
    entity.kw_field("peak_kw", "peak_w"),
    "avg_supply_tenths_c",
    entity.tenths_field("avg_supply_c", "avg_supply_tenths_c"),
    "avg_return_tenths_c",
    entity.tenths_field("avg_return_c", "avg_return_tenths_c"),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
daily_row = entity.row_lookup(_DAILY_SELECT, "dh_daily_records", "daily heat record")


def present_daily(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _DAILY_SPEC)
    supplied = int(row["supplied_wh"])
    delivered = int(row["delivered_wh"])
    loss = supplied - delivered
    presented["loss_wh"] = loss
    presented["loss_kwh"] = format_kwh(loss)
    presented["loss_bp"] = ratio_bp(loss, supplied)
    presented["loss_target_bp"] = int(row["loss_target_bp"])
    presented["loss_above_target"] = bool(
        presented["loss_bp"] is not None and int(presented["loss_bp"]) > int(row["loss_target_bp"])
    )
    presented["peak_bp"] = ratio_bp(int(row["peak_w"]), int(row["network_capacity_w"]))
    presented["load_factor_bp"] = ratio_bp(supplied, int(row["peak_w"]) * 24)
    presented["delta_tenths_c"] = int(row["avg_supply_tenths_c"]) - int(row["avg_return_tenths_c"])
    return presented


get_daily = entity.derived_presenter(daily_row, present_daily)
list_daily = entity.presenting_lister(
    "list_daily",
    _DAILY_SELECT,
    _DAILY_SPEC,
    "dh_daily_records.period_on, dh_daily_records.code",
    (
        ("network_code", "dh_networks.code", validate.optional_code),
        ("status", "dh_daily_records.status", validate.choice_filter(DAILY_STATUSES, "status")),
    ),
    get_daily,
)


def add_daily(
    store: Store,
    actor: str,
    *,
    code: str,
    network_code: str,
    period_on: str,
    supplied_wh: int,
    delivered_wh: int,
    peak_w: int,
    avg_supply_tenths_c: int,
    avg_return_tenths_c: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(period_on, "period_on")
    require_non_negative(supplied_wh, "supplied")
    require_non_negative(delivered_wh, "delivered")
    require_non_negative(peak_w, "peak")
    dh.require_temps(avg_supply_tenths_c, avg_return_tenths_c, 1)
    if delivered_wh > supplied_wh:
        raise errors.ValidationError(
            f"delivered {delivered_wh} Wh exceeds supplied {supplied_wh} Wh;"
            " losses cannot be negative",
            code="delivered_exceeds_supplied",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        network = dh.require_active_network(store, network_code)
        dh.require_within_design(network, avg_supply_tenths_c, avg_return_tenths_c)
        if peak_w > int(network["capacity_w"]):
            raise errors.ValidationError(
                f"peak {peak_w} W exceeds network {network_code} capacity"
                f" {network['capacity_w']} W",
                code="peak_exceeds_capacity",
            )
        if supplied_wh > peak_w * 24:
            raise errors.ValidationError(
                f"supplied {supplied_wh} Wh exceeds a day at peak {peak_w} W",
                code="supplied_exceeds_peak",
            )
        duplicate = store.fetch_one(
            "SELECT code FROM dh_daily_records WHERE network_id = ? AND period_on = ?",
            (network["id"], day.isoformat()),
        )
        if duplicate is not None:
            raise errors.ConflictError(
                f"network {network_code} already has daily record {duplicate['code']}" f" on {day}",
                code="daily_duplicate_day",
            )
        return entity.create_row(
            store,
            actor,
            table="dh_daily_records",
            label="daily heat record",
            values={
                "code": code,
                "network_id": network["id"],
                "period_on": day.isoformat(),
                "supplied_wh": supplied_wh,
                "delivered_wh": delivered_wh,
                "peak_w": peak_w,
                "avg_supply_tenths_c": avg_supply_tenths_c,
                "avg_return_tenths_c": avg_return_tenths_c,
                "status": "draft",
                "created_by": actor,
                "confirmed_by": None,
                "confirmed_on": None,
                "note": note,
            },
            audit_action="dhdaily.add",
            entity="dh_daily_record",
            detail=f"daily record on {network_code} for {day}",
            present_row=lambda s, c: get_daily(s, c),
        )


def set_daily_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, DAILY_STATUSES, "status")
    return entity.confirmed_lifecycle(
        store,
        actor,
        lookup=daily_row,
        code=code,
        target=target,
        transitions=DAILY_TRANSITIONS,
        table="dh_daily_records",
        label="daily heat record",
        entity="dh_daily_record",
        audit_action="dhdaily.status",
        present_row=get_daily,
        period_column="period_on",
        period_label="period_on",
        on=on,
    )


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
