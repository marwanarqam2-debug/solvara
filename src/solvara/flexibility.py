"""Flexible load portfolios and the loads enrolled in them.

A portfolio aggregates flexible demand at one site under one
aggregator: HVAC, refrigeration, EV charging and the like that can
reduce, increase or shift consumption on instruction. The portfolio
declares how response will be measured — the baseline methodology
(rolling average, X-of-Y, or meter-before/after), how many sample
days feed it, the largest same-day adjustment allowed, the minimum
dispatch notice and the longest event it will accept — so an event
can never quietly change the rules it is settled under.

Each enrolled load declares its flexible capacity in exact watts,
its typical (baseline) demand, ramp, maximum sustained duration,
recovery time after an event and the minutes-of-day window in
which it may be called. A reduce/shift load may not promise more
than its typical demand; an increase load may, because absorbing
surplus is bounded by equipment, not by current consumption.
Capacity rollups count active loads only: enrolled, suspended and
withdrawn loads are visible in the register but never sold.
"""

from __future__ import annotations

from solvara import entity, sites, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import format_kw, ratio_bp, require_bp, require_positive

BASELINE_METHODS = ("rolling_average", "x_of_y", "meter_before_after")
PORTFOLIO_STATUSES = ("draft", "active", "suspended", "retired")
LOAD_KINDS = (
    "hvac",
    "refrigeration",
    "water_heating",
    "ev_charging",
    "industrial_process",
    "lighting",
    "battery",
    "other",
)
DIRECTIONS = ("reduce", "increase", "shift")
LOAD_STATUSES = ("enrolled", "active", "suspended", "withdrawn")

PORTFOLIO_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
LOAD_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "enrolled": ("active", "withdrawn"),
    "active": ("suspended", "withdrawn"),
    "suspended": ("active", "withdrawn"),
    "withdrawn": (),
}

_PORTFOLIO_SELECT = (
    "SELECT flex_portfolios.*, sites.code AS site_code"
    " FROM flex_portfolios JOIN sites ON sites.id = flex_portfolios.site_id"
)
_PORTFOLIO_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "aggregator_name",
    "region",
    "baseline_method",
    "baseline_days",
    "baseline_x_days",
    "adjustment_cap_bp",
    entity.bp_field("adjustment_cap_percent", "adjustment_cap_bp"),
    "min_notice_minutes",
    "max_event_minutes",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
portfolio_row = entity.row_lookup(_PORTFOLIO_SELECT, "flex_portfolios", "flex portfolio")

_LOAD_SELECT = (
    "SELECT flex_loads.*, flex_portfolios.code AS portfolio_code,"
    " flex_portfolios.status AS portfolio_status,"
    " sites.code AS site_code FROM flex_loads"
    " JOIN flex_portfolios ON flex_portfolios.id = flex_loads.portfolio_id"
    " JOIN sites ON sites.id = flex_portfolios.site_id"
)
_LOAD_SPEC: entity.Spec = (
    "code",
    ("portfolio", "portfolio_code"),
    ("site", "site_code"),
    "load_name",
    "customer_ref",
    "load_kind",
    "direction",
    "enrolled_w",
    entity.kw_field("enrolled_kw", "enrolled_w"),
    "baseline_w",
    entity.kw_field("baseline_kw", "baseline_w"),
    "ramp_minutes",
    "max_duration_minutes",
    "recovery_minutes",
    "window_start_minute",
    "window_end_minute",
    "status",
    "enrolled_on",
    "created_by",
    *entity.SPEC_TAIL,
)
load_row = entity.row_lookup(_LOAD_SELECT, "flex_loads", "flex load")


def active_capacity_w(store: Store, portfolio_id: object, direction: str | None = None) -> int:
    """Active enrolled watts, optionally for one direction only."""
    row = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(enrolled_w), 0) AS total FROM flex_loads"
            " WHERE portfolio_id = ? AND status = 'active'"
            " AND (? IS NULL OR direction = ?)",
            (portfolio_id, direction, direction),
        )
    )
    return int(row["total"])


def present_portfolio(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _PORTFOLIO_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM flex_loads WHERE portfolio_id = ?)"
            "   AS load_count,"
            " (SELECT COUNT(*) FROM flex_loads WHERE portfolio_id = ?"
            "   AND status = 'active') AS active_load_count,"
            " (SELECT COALESCE(SUM(committed_w), 0) FROM flex_contracts"
            "   WHERE portfolio_id = ? AND status = 'active')"
            "   AS committed_w,"
            " (SELECT COUNT(*) FROM flex_contracts"
            "   JOIN flex_events ON flex_events.contract_id = flex_contracts.id"
            "   WHERE flex_contracts.portfolio_id = ?) AS event_count,"
            " (SELECT COUNT(*) FROM flex_contracts"
            "   JOIN flex_events ON flex_events.contract_id = flex_contracts.id"
            "   WHERE flex_contracts.portfolio_id = ?"
            "   AND flex_events.status IN ('scheduled','dispatched'))"
            "   AS open_event_count",
            (row["id"],) * 5,
        )
    )
    capacity = {d: active_capacity_w(store, row["id"], d) for d in DIRECTIONS}
    presented["load_count"] = int(totals["load_count"])
    presented["active_load_count"] = int(totals["active_load_count"])
    presented["active_capacity_w"] = sum(capacity.values())
    presented["active_capacity_kw"] = format_kw(sum(capacity.values()))
    presented["capacity_by_direction_w"] = capacity
    presented["committed_w"] = int(totals["committed_w"])
    presented["committed_share_bp"] = ratio_bp(int(totals["committed_w"]), sum(capacity.values()))
    presented["event_count"] = int(totals["event_count"])
    presented["open_event_count"] = int(totals["open_event_count"])
    return presented


get_portfolio = entity.derived_presenter(portfolio_row, present_portfolio)
list_portfolios = entity.presenting_lister(
    "list_portfolios",
    _PORTFOLIO_SELECT,
    _PORTFOLIO_SPEC,
    "flex_portfolios.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "flex_portfolios.status", validate.choice_filter(PORTFOLIO_STATUSES, "status")),
        (
            "baseline_method",
            "flex_portfolios.baseline_method",
            validate.choice_filter(BASELINE_METHODS, "baseline_method"),
        ),
        ("aggregator_name", "flex_portfolios.aggregator_name", validate.name_filter("aggregator")),
    ),
    get_portfolio,
)


def _check_method(baseline_method: str, baseline_days: int, baseline_x_days: int | None) -> None:
    if not 1 <= baseline_days <= 60:
        raise ValidationError("baseline_days must be 1..60", code="baseline_days_out_of_range")
    if baseline_method == "x_of_y":
        if baseline_x_days is None:
            raise ValidationError(
                "x_of_y baseline requires baseline_x_days", code="baseline_x_required"
            )
        if not 1 <= baseline_x_days <= baseline_days:
            raise ValidationError(
                "baseline_x_days must be 1..baseline_days", code="baseline_x_out_of_range"
            )
    elif baseline_x_days is not None:
        raise ValidationError(
            f"baseline_x_days applies only to x_of_y, not {baseline_method}",
            code="baseline_x_not_applicable",
        )


def add_portfolio(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    aggregator_name: str,
    region: str = "",
    baseline_method: str = "x_of_y",
    baseline_days: int = 10,
    baseline_x_days: int | None = None,
    adjustment_cap_bp: int = 2000,
    min_notice_minutes: int = 60,
    max_event_minutes: int = 240,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    aggregator_name = validate.require_name(aggregator_name, "aggregator_name")
    region = validate.optional_text(region, "region", max_len=80)
    baseline_method = validate.require_choice(baseline_method, BASELINE_METHODS, "baseline_method")
    _check_method(baseline_method, baseline_days, baseline_x_days)
    require_bp(adjustment_cap_bp, "adjustment_cap")
    if not 0 <= min_notice_minutes <= 10080:
        raise ValidationError("min_notice_minutes must be 0..10080", code="notice_out_of_range")
    if not 15 <= max_event_minutes <= 1440:
        raise ValidationError("max_event_minutes must be 15..1440", code="max_event_out_of_range")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="flex_portfolios",
            label="flex portfolio",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "aggregator_name": aggregator_name,
                "region": region,
                "baseline_method": baseline_method,
                "baseline_days": baseline_days,
                "baseline_x_days": baseline_x_days,
                "adjustment_cap_bp": adjustment_cap_bp,
                "min_notice_minutes": min_notice_minutes,
                "max_event_minutes": max_event_minutes,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="flexportfolio.add",
            entity="flex_portfolio",
            detail=f"{aggregator_name} at {site_code}, baseline {baseline_method}",
            present_row=lambda s, c: get_portfolio(s, c),
        )


def require_active_portfolio(store: Store, code: str) -> Row:
    portfolio = portfolio_row(store, code)
    if portfolio["status"] != "active":
        raise ConflictError(
            f"flex portfolio {code} is {portfolio['status']}, not active",
            code="portfolio_not_active",
        )
    return portfolio


def set_portfolio_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, PORTFOLIO_STATUSES, "status")

    def guard(row: Row) -> None:
        if target == "active" and active_capacity_w(store, row["id"]) <= 0:
            raise ConflictError(
                f"flex portfolio {code} has no active load capacity;"
                " activate a load before activating the portfolio",
                code="no_active_capacity",
            )
        if target in ("suspended", "retired"):
            open_event = store.fetch_one(
                "SELECT flex_events.code AS code FROM flex_events"
                " JOIN flex_contracts ON flex_contracts.id = flex_events.contract_id"
                " WHERE flex_contracts.portfolio_id = ?"
                " AND flex_events.status = 'dispatched' ORDER BY flex_events.code LIMIT 1",
                (row["id"],),
            )
            if open_event is not None:
                raise ConflictError(
                    f"flex portfolio {code} has dispatched event"
                    f" {open_event['code']}; complete it first",
                    code="portfolio_has_dispatched_event",
                )
        if target == "retired":
            contract = store.fetch_one(
                "SELECT code FROM flex_contracts WHERE portfolio_id = ?"
                " AND status IN ('active','suspended') ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if contract is not None:
                raise ConflictError(
                    f"flex portfolio {code} still has live contract"
                    f" {contract['code']}; end it before retiring",
                    code="portfolio_has_live_contract",
                )

    return entity.lifecycle_status(
        store,
        actor,
        table="flex_portfolios",
        label="flex portfolio",
        lookup=portfolio_row,
        code=code,
        target=target,
        transitions=PORTFOLIO_TRANSITIONS,
        audit_action="flexportfolio.status",
        entity="flex_portfolio",
        present_row=lambda s, c, _row: get_portfolio(s, c),
        guard=guard,
    )


def present_load(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _LOAD_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM flex_baseline_samples WHERE load_id = ?"
            "   AND excluded = 0) AS usable_sample_count,"
            " (SELECT COUNT(*) FROM flex_dispatches WHERE load_id = ?)"
            "   AS dispatch_count,"
            " (SELECT COALESCE(SUM(delivered_wh), 0) FROM flex_measurements"
            "   WHERE load_id = ?) AS delivered_wh",
            (row["id"],) * 3,
        )
    )
    presented["usable_sample_count"] = int(totals["usable_sample_count"])
    presented["dispatch_count"] = int(totals["dispatch_count"])
    presented["delivered_wh"] = int(totals["delivered_wh"])
    presented["flexible_share_of_baseline_bp"] = ratio_bp(
        int(row["enrolled_w"]), int(row["baseline_w"])
    )
    return presented


get_load = entity.derived_presenter(load_row, present_load)
list_loads = entity.presenting_lister(
    "list_loads",
    _LOAD_SELECT,
    _LOAD_SPEC,
    "flex_loads.code",
    (
        ("portfolio_code", "flex_portfolios.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "flex_loads.status", validate.choice_filter(LOAD_STATUSES, "status")),
        ("direction", "flex_loads.direction", validate.choice_filter(DIRECTIONS, "direction")),
        ("load_kind", "flex_loads.load_kind", validate.choice_filter(LOAD_KINDS, "load_kind")),
    ),
    get_load,
)


def add_load(
    store: Store,
    actor: str,
    *,
    code: str,
    portfolio_code: str,
    load_name: str,
    customer_ref: str = "",
    load_kind: str,
    direction: str,
    enrolled_w: int,
    baseline_w: int,
    ramp_minutes: int = 15,
    max_duration_minutes: int = 240,
    recovery_minutes: int = 60,
    window_start_minute: int = 0,
    window_end_minute: int = 1440,
    enrolled_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    load_name = validate.require_name(load_name, "load_name")
    customer_ref = validate.optional_text(customer_ref, "customer_ref", max_len=80)
    load_kind = validate.require_choice(load_kind, LOAD_KINDS, "load_kind")
    direction = validate.require_choice(direction, DIRECTIONS, "direction")
    require_positive(enrolled_w, "enrolled_kw")
    if baseline_w < 0:
        raise ValidationError("baseline_kw must not be negative", code="negative_value")
    if direction != "increase" and enrolled_w > baseline_w:
        raise ValidationError(
            f"a {direction} load cannot enrol {format_kw(enrolled_w)} kW"
            f" against a {format_kw(baseline_w)} kW baseline",
            code="enrolled_above_baseline",
        )
    for value, field, low, high in (
        (ramp_minutes, "ramp_minutes", 0, 240),
        (max_duration_minutes, "max_duration_minutes", 15, 1440),
        (recovery_minutes, "recovery_minutes", 0, 1440),
    ):
        if not low <= value <= high:
            raise ValidationError(f"{field} must be {low}..{high}", code=f"{field}_out_of_range")
    if not 0 <= window_start_minute < window_end_minute <= 1440:
        raise ValidationError(
            "availability window must satisfy 0 <= start < end <= 1440"
            " minutes of day (overnight windows are not supported)",
            code="bad_availability_window",
        )
    enrolled_day = parse_day(enrolled_on, "enrolled_on").isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        portfolio = portfolio_row(store, portfolio_code)
        if portfolio["status"] == "retired":
            raise ConflictError(
                f"flex portfolio {portfolio_code} is retired", code="portfolio_retired"
            )
        if customer_ref:
            taken = store.fetch_one(
                "SELECT code FROM flex_loads WHERE portfolio_id = ?"
                " AND customer_ref = ? AND status != 'withdrawn'",
                (portfolio["id"], customer_ref),
            )
            if taken is not None:
                raise ConflictError(
                    f"customer {customer_ref} already enrolled as {taken['code']}"
                    f" in portfolio {portfolio_code}",
                    code="customer_already_enrolled",
                )
        return entity.create_row(
            store,
            actor,
            table="flex_loads",
            label="flex load",
            values={
                "code": code,
                "portfolio_id": portfolio["id"],
                "load_name": load_name,
                "customer_ref": customer_ref,
                "load_kind": load_kind,
                "direction": direction,
                "enrolled_w": enrolled_w,
                "baseline_w": baseline_w,
                "ramp_minutes": ramp_minutes,
                "max_duration_minutes": max_duration_minutes,
                "recovery_minutes": recovery_minutes,
                "window_start_minute": window_start_minute,
                "window_end_minute": window_end_minute,
                "status": "enrolled",
                "enrolled_on": enrolled_day,
                "created_by": actor,
                "note": note,
            },
            audit_action="flexload.add",
            entity="flex_load",
            detail=(f"{direction} {format_kw(enrolled_w)} kW {load_kind}" f" in {portfolio_code}"),
            present_row=lambda s, c: get_load(s, c),
        )


def set_load_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, LOAD_STATUSES, "status")

    def guard(row: Row) -> None:
        if target == "active" and row["portfolio_status"] in ("suspended", "retired"):
            raise ConflictError(
                f"portfolio {row['portfolio_code']} is {row['portfolio_status']};"
                f" load {code} cannot activate",
                code="portfolio_not_open",
            )
        if target in ("suspended", "withdrawn"):
            live = store.fetch_one(
                "SELECT flex_dispatches.code AS code FROM flex_dispatches"
                " JOIN flex_events ON flex_events.id = flex_dispatches.event_id"
                " WHERE flex_dispatches.load_id = ?"
                " AND flex_events.status = 'dispatched'"
                " AND flex_dispatches.status IN ('instructed','acknowledged')"
                " ORDER BY flex_dispatches.code LIMIT 1",
                (row["id"],),
            )
            if live is not None:
                raise ConflictError(
                    f"flex load {code} is under live dispatch {live['code']};"
                    " finish the event first",
                    code="load_under_dispatch",
                )

    return entity.lifecycle_status(
        store,
        actor,
        table="flex_loads",
        label="flex load",
        lookup=load_row,
        code=code,
        target=target,
        transitions=LOAD_TRANSITIONS,
        audit_action="flexload.status",
        entity="flex_load",
        present_row=lambda s, c, _row: get_load(s, c),
        guard=guard,
    )
