"""Market bids: capacity offered from a VPP portfolio.

A bid offers part of a portfolio's active enrolled capacity into
one market for an exact minute window on a delivery day, at an
exact price per kWh. Offered power may never exceed the active
capacity covering the delivery day, and submitted bids overlapping
one window may never offer more than that capacity between them,
so the same flexibility cannot be sold into two clearings.
Submission needs an active portfolio; acceptance and rejection
are second-person decisions dated no later than delivery, and an
accepted bid records the accepted power (never above the offer)
with its exact energy value derived half-up once.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import energy_value_cents, ratio_bp, require_non_negative, require_positive
from solvara.vpp_dispatch import window_bounds
from solvara.vpp_enrollments import active_capacity_w
from solvara.vpp_portfolios import require_active_portfolio, require_live_portfolio

MARKETS = ("day_ahead", "intraday", "balancing", "capacity", "ancillary")
BID_STATUSES = ("draft", "submitted", "accepted", "rejected", "cancelled")
BID_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("submitted", "cancelled"),
    "submitted": ("accepted", "rejected", "cancelled"),
    "accepted": (),
    "rejected": (),
    "cancelled": (),
}

_SELECT = (
    "SELECT vpp_market_bids.*, vpp_portfolios.code AS portfolio_code,"
    " vpp_portfolios.status AS portfolio_status FROM vpp_market_bids"
    " JOIN vpp_portfolios ON vpp_portfolios.id = vpp_market_bids.portfolio_id"
)
_SPEC: entity.Spec = (
    "code",
    ("portfolio", "portfolio_code"),
    "market",
    "delivery_on",
    "start_minute",
    "duration_minutes",
    "offered_power_w",
    entity.kw_field("offered_power_kw", "offered_power_w"),
    "accepted_power_w",
    entity.kw_field("accepted_power_kw", "accepted_power_w", optional=True),
    "price_micro_cents_per_kwh",
    entity.price_field("price_usd_per_kwh", "price_micro_cents_per_kwh"),
    "status",
    "created_by",
    "decided_by",
    "decided_on",
    *entity.SPEC_TAIL,
)
bid_row = entity.row_lookup(_SELECT, "vpp_market_bids", "market bid")


def _energy_wh(power_w: int, duration_minutes: int) -> int:
    return power_w * duration_minutes // 60


def present_bid(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    duration = int(row["duration_minutes"])
    offered = int(row["offered_power_w"])
    presented["end_minute"] = int(row["start_minute"]) + duration
    presented["offered_energy_wh"] = _energy_wh(offered, duration)
    presented["offered_value_cents"] = energy_value_cents(
        _energy_wh(offered, duration), int(row["price_micro_cents_per_kwh"])
    )
    capacity = active_capacity_w(store, row["portfolio_id"], str(row["delivery_on"]))
    presented["active_capacity_w"] = capacity
    presented["offered_share_bp"] = ratio_bp(offered, capacity)
    if row["accepted_power_w"] is None:
        presented["accepted_energy_wh"] = None
        presented["accepted_value_cents"] = None
        presented["acceptance_bp"] = None
    else:
        accepted = int(row["accepted_power_w"])
        presented["accepted_energy_wh"] = _energy_wh(accepted, duration)
        presented["accepted_value_cents"] = energy_value_cents(
            _energy_wh(accepted, duration), int(row["price_micro_cents_per_kwh"])
        )
        presented["acceptance_bp"] = ratio_bp(accepted, offered)
    return presented


get_bid = entity.derived_presenter(bid_row, present_bid)
list_bids = entity.presenting_lister(
    "list_bids",
    _SELECT,
    _SPEC,
    "vpp_market_bids.delivery_on, vpp_market_bids.start_minute, vpp_market_bids.code",
    (
        ("portfolio_code", "vpp_portfolios.code", validate.optional_code),
        ("status", "vpp_market_bids.status", validate.choice_filter(BID_STATUSES, "status")),
        ("market", "vpp_market_bids.market", validate.choice_filter(MARKETS, "market")),
    ),
    get_bid,
)


def _check_offer(store: Store, row: Row, offered_w: int) -> None:
    """Offered power fits active capacity, alone and with open bids."""
    capacity = active_capacity_w(store, row["portfolio_id"], str(row["delivery_on"]))
    if offered_w > capacity:
        raise errors.ValidationError(
            f"offered_power {offered_w} W exceeds portfolio"
            f" {row['portfolio_code']} active capacity {capacity} W"
            f" on {row['delivery_on']}",
            code="bid_exceeds_active_capacity",
        )
    overlapping = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(offered_power_w), 0) AS total"
            " FROM vpp_market_bids WHERE portfolio_id = ?"
            " AND delivery_on = ? AND status IN ('submitted','accepted')"
            " AND id != ? AND start_minute < ?"
            " AND ? < start_minute + duration_minutes",
            (
                row["portfolio_id"],
                row["delivery_on"],
                row["id"],
                int(row["start_minute"]) + int(row["duration_minutes"]),
                row["start_minute"],
            ),
        )
    )
    total = int(overlapping["total"]) + offered_w
    if total > capacity:
        raise errors.ConflictError(
            f"submitted and accepted bids on portfolio {row['portfolio_code']}"
            f" overlapping that window would total {total} W,"
            f" above its {capacity} W active capacity on {row['delivery_on']}",
            code="bid_window_oversold",
        )


def add_bid(
    store: Store,
    actor: str,
    *,
    code: str,
    portfolio_code: str,
    market: str,
    delivery_on: str,
    start_minute: int,
    duration_minutes: int,
    offered_power_w: int,
    price_micro_cents_per_kwh: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    market = validate.require_choice(market, MARKETS, "market")
    day = parse_day(delivery_on, "delivery_on").isoformat()
    window_bounds(start_minute, duration_minutes)
    require_positive(offered_power_w, "offered_power")
    require_non_negative(price_micro_cents_per_kwh, "price")
    note = validate.optional_text(note, "note")
    with store.transaction():
        portfolio = require_live_portfolio(store, portfolio_code)
        capacity = active_capacity_w(store, portfolio["id"], day)
        if offered_power_w > capacity:
            raise errors.ValidationError(
                f"offered_power {offered_power_w} W exceeds portfolio"
                f" {portfolio_code} active capacity {capacity} W on {day}",
                code="bid_exceeds_active_capacity",
            )
        return entity.create_row(
            store,
            actor,
            table="vpp_market_bids",
            label="market bid",
            values={
                "code": code,
                "portfolio_id": portfolio["id"],
                "market": market,
                "delivery_on": day,
                "start_minute": start_minute,
                "duration_minutes": duration_minutes,
                "offered_power_w": offered_power_w,
                "price_micro_cents_per_kwh": price_micro_cents_per_kwh,
                "status": "draft",
                "accepted_power_w": None,
                "decided_by": None,
                "decided_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="vppbid.add",
            entity="vpp_market_bid",
            detail=f"{market} bid on {portfolio_code} for {day}",
            present_row=lambda s, c: get_bid(s, c),
        )


def set_bid_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    accepted_power_w: int | None = None,
) -> Payload:
    target = validate.require_choice(status, BID_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = bid_row(store, code)
        entity.check_transition("market bid", code, str(row["status"]), target, BID_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "submitted":
            require_active_portfolio(store, str(row["portfolio_code"]))
            _check_offer(store, row, int(row["offered_power_w"]))
        if target in ("accepted", "rejected"):
            entity.second_person(
                row, "created_by", actor, "market bid", code, "created", "decide it"
            )
            if day > str(row["delivery_on"]):
                raise errors.ValidationError(
                    f"decided_on {day} is after delivery_on {row['delivery_on']}",
                    code="bid_decided_late",
                )
            extra = {"decided_by": actor, "decided_on": day}
        if target == "accepted":
            if accepted_power_w is None:
                raise errors.ValidationError(
                    "accepting a market bid needs the accepted power",
                    code="accepted_power_required",
                )
            require_positive(accepted_power_w, "accepted_power")
            if accepted_power_w > int(row["offered_power_w"]):
                raise errors.ValidationError(
                    f"accepted_power {accepted_power_w} W exceeds offered"
                    f" {row['offered_power_w']} W",
                    code="accepted_exceeds_offered",
                )
            extra["accepted_power_w"] = accepted_power_w
        elif accepted_power_w is not None:
            raise errors.ValidationError(
                "accepted power is recorded only on acceptance",
                code="accepted_power_not_applicable",
            )
        entity.apply_status_change(
            store,
            actor,
            table="vpp_market_bids",
            label="market bid",
            row=row,
            target=target,
            transitions=BID_TRANSITIONS,
            audit_action="vppbid.status",
            entity="vpp_market_bid",
            extra=extra,
        )
        return get_bid(store, code)
