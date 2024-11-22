"""Temperature regimes and daily records.

A regime is the supply/return pair a network runs for one season
over an effective window, inside the design regime; two active
regimes for the same network and season may not overlap, so the
operating point is never ambiguous. A daily record states supplied
and delivered watt-hours, the peak and the mean temperatures;
delivered may not exceed supplied and the peak may not exceed
network capacity, so the derived loss is exact and never negative.
Confirmation is second-person, locking is final.

Isolations and seasonal plans live in dh_plans, re-exported here
so existing imports are unchanged.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import district_heat as dh
from solvara import entity, errors, validate
from solvara.dh_plans import ISOLATION_STATUSES as ISOLATION_STATUSES
from solvara.dh_plans import ISOLATION_TRANSITIONS as ISOLATION_TRANSITIONS
from solvara.dh_plans import PLAN_STATUSES as PLAN_STATUSES
from solvara.dh_plans import PLAN_TRANSITIONS as PLAN_TRANSITIONS
from solvara.dh_plans import add_isolation as add_isolation
from solvara.dh_plans import add_plan as add_plan
from solvara.dh_plans import get_isolation as get_isolation
from solvara.dh_plans import get_plan as get_plan
from solvara.dh_plans import isolation_row as isolation_row
from solvara.dh_plans import list_isolations as list_isolations
from solvara.dh_plans import list_plans as list_plans
from solvara.dh_plans import plan_row as plan_row
from solvara.dh_plans import present_isolation as present_isolation
from solvara.dh_plans import present_plan as present_plan
from solvara.dh_plans import set_isolation_status as set_isolation_status
from solvara.dh_plans import set_plan_status as set_plan_status
from solvara.entity_decisions import (
    confirmed_lifecycle,
    status_setter,
)
from solvara.entity_lifecycle import CONFIRMED_LOCKED_LIFECYCLE
from solvara.entity_present import (
    Spec,
    derived_presenter,
    kw_field,
    kwh_field,
    present,
    tenths_field,
)
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import format_kwh, ratio_bp, require_non_negative

REGIME_STATUSES = ("draft", "active", "retired")
REGIME_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("retired",),
    "retired": (),
}
DAILY_STATUSES = ("draft", "confirmed", "locked")
DAILY_TRANSITIONS = CONFIRMED_LOCKED_LIFECYCLE

_REGIME_SELECT = (
    "SELECT dh_regimes.*, dh_networks.code AS network_code,"
    " dh_networks.status AS network_status FROM dh_regimes"
    " JOIN dh_networks ON dh_networks.id = dh_regimes.network_id"
)
_REGIME_SPEC: Spec = (
    "code",
    ("network", "network_code"),
    "name",
    "season",
    "supply_tenths_c",
    tenths_field("supply_c", "supply_tenths_c"),
    "return_tenths_c",
    tenths_field("return_c", "return_tenths_c"),
    "effective_from",
    "effective_to",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
regime_row = entity.row_lookup(_REGIME_SELECT, "dh_regimes", "temperature regime")


def present_regime(_store: Store, row: Row) -> Payload:
    presented = present(row, _REGIME_SPEC)
    presented["delta_tenths_c"] = int(row["supply_tenths_c"]) - int(row["return_tenths_c"])
    days = (
        parse_day(str(row["effective_to"]), "effective_to")
        - parse_day(str(row["effective_from"]), "effective_from")
    ).days
    presented["effective_days"] = days
    return presented


get_regime = derived_presenter(regime_row, present_regime)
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


set_regime_status = status_setter(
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
_DAILY_SPEC: Spec = (
    "code",
    ("network", "network_code"),
    "period_on",
    "supplied_wh",
    kwh_field("supplied_kwh", "supplied_wh"),
    "delivered_wh",
    kwh_field("delivered_kwh", "delivered_wh"),
    "peak_w",
    kw_field("peak_kw", "peak_w"),
    "avg_supply_tenths_c",
    tenths_field("avg_supply_c", "avg_supply_tenths_c"),
    "avg_return_tenths_c",
    tenths_field("avg_return_c", "avg_return_tenths_c"),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
daily_row = entity.row_lookup(_DAILY_SELECT, "dh_daily_records", "daily heat record")


def present_daily(_store: Store, row: Row) -> Payload:
    presented = present(row, _DAILY_SPEC)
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


get_daily = derived_presenter(daily_row, present_daily)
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
    return confirmed_lifecycle(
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
