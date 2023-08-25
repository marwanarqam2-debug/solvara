"""Enrolled flexible loads inside a portfolio.

A load declares its flexible capacity in exact watts, its typical
(baseline) demand, ramp, maximum sustained duration, recovery time
after an event and the minutes-of-day window in which it may be
called. A reduce/shift load may not promise more than its typical
demand; an increase load may, because absorbing surplus is bounded
by equipment, not by current consumption. Only active loads count
toward sellable capacity (see ``flexibility.active_capacity_w``).
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.errors import ConflictError, ValidationError
from solvara.flexibility import DIRECTIONS, portfolio_row
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import format_kw, ratio_bp, require_positive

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
LOAD_STATUSES = ("enrolled", "active", "suspended", "withdrawn")

LOAD_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "enrolled": ("active", "withdrawn"),
    "active": ("suspended", "withdrawn"),
    "suspended": ("active", "withdrawn"),
    "withdrawn": (),
}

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
