"""Trade positions against market prices, with exact P&L.

A position is a signed volume (positive long, negative short) for
one site over a whole-hour period, struck at a trade price with a
counterparty. Open volume is limited by the site's rated capacity
hours for the period: a site cannot be open for more energy than
its installed plant could generate in that window. Closing strikes
a close price and realizes P&L; settling is a second person's
confirmation that the closed position settled. P&L is exact cents
or refused: volume times price difference over 1e9 must divide
whole, never rounded.
"""

from __future__ import annotations

from datetime import datetime

from solvara import entity, market, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import require_open_site, site_capacity
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_stamp
from solvara.units import exact_cents, format_cents, format_kwh, format_price_micro

POSITION_STATUSES = ("open", "closed", "settled")
# Wh in one kWh times micro-cents in one cent: the exact divisor
# turning volume_wh * price_micro_cents_per_kwh into cents.
_CENT_DIVISOR = 1_000_000_000

_SELECT = (
    "SELECT trade_positions.*, sites.code AS site_code FROM trade_positions"
    " JOIN sites ON sites.id = trade_positions.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "region",
    "kind",
    "period_start",
    "period_end",
    "volume_wh",
    ("volume_kwh", lambda r: format_kwh(int(r["volume_wh"]))),
    ("direction", lambda r: "long" if int(r["volume_wh"]) > 0 else "short"),
    "price_micro_cents_per_kwh",
    ("price_usd_per_kwh", lambda r: format_price_micro(int(r["price_micro_cents_per_kwh"]))),
    "counterparty",
    "status",
    "close_price_micro_cents_per_kwh",
    (
        "close_price_usd_per_kwh",
        lambda r: (
            format_price_micro(int(r["close_price_micro_cents_per_kwh"]))
            if r["close_price_micro_cents_per_kwh"] is not None
            else None
        ),
    ),
    "realized_pnl_cents",
    (
        "realized_pnl_usd",
        lambda r: (
            format_cents(int(r["realized_pnl_cents"]))
            if r["realized_pnl_cents"] is not None
            else None
        ),
    ),
    "closed_by",
    "settled_by",
    "created_by",
    "note",
)
position_row = entity.row_lookup(_SELECT, "trade_positions", "trade position")
get_position = entity.presenter(position_row, _SPEC)

list_positions = entity.lister(
    "list_positions",
    _SELECT,
    _SPEC,
    "trade_positions.period_start, trade_positions.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "trade_positions.status", validate.choice_filter(POSITION_STATUSES, "status")),
        (
            "region",
            "trade_positions.region",
            lambda text: market.require_region(text) if text is not None else None,
        ),
        ("kind", "trade_positions.kind", validate.choice_filter(market.PRICE_KINDS, "kind")),
    ),
)


def rated_capacity_wh(store: Store, site_code: str, slots: int) -> tuple[int, int]:
    """(installed rated watts, capacity watt-hours over the slots)."""
    capacity = site_capacity(store, site_code)
    rated_w = int(capacity["installed_rated_w"])
    return rated_w, rated_w * slots


def open_volume_wh(store: Store, site_id: int, start: datetime, end: datetime) -> int:
    """Absolute open volume overlapping [start, end) at one site."""
    row = store.fetch_one(
        "SELECT COALESCE(SUM(ABS(volume_wh)), 0) AS volume FROM trade_positions"
        " WHERE site_id = ? AND status = 'open'"
        " AND period_start < ? AND ? < period_end",
        (site_id, format_instant(end), format_instant(start)),
    )
    return int(row["volume"]) if row else 0


def add_position(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    region: str,
    kind: str,
    period_start: str,
    period_end: str,
    volume_wh: int,
    price_micro_cents_per_kwh: int,
    counterparty: str,
    note: str = "",
) -> Payload:
    """Open a signed position inside the site's capacity-hour limit."""
    code = validate.require_code(code)
    region = market.require_region(region)
    kind = validate.require_choice(kind, market.PRICE_KINDS, "kind")
    market.require_price_micro(price_micro_cents_per_kwh)
    counterparty = validate.require_name(counterparty, "counterparty")
    note = validate.optional_text(note, "note")
    if volume_wh == 0:
        raise ValidationError("position volume must not be zero", code="zero_volume")
    start, end, slots = market.hourly_period(period_start, period_end, "position period")
    with store.transaction():
        site = require_open_site(store, site_code)
        rated_w, limit_wh = rated_capacity_wh(store, site_code, slots)
        existing_wh = open_volume_wh(store, int(site["id"]), start, end)
        if existing_wh + abs(volume_wh) > limit_wh:
            raise ConflictError(
                f"open volume {existing_wh + abs(volume_wh)}Wh would exceed the"
                f" {limit_wh}Wh capacity-hour limit at {site_code}"
                f" ({rated_w}W rated over {slots} hours)",
                code="position_limit_exceeded",
            )
        return entity.create_row(
            store,
            actor,
            table="trade_positions",
            label="trade position",
            values={
                "code": code,
                "site_id": site["id"],
                "region": region,
                "kind": kind,
                "period_start": format_instant(start),
                "period_end": format_instant(end),
                "volume_wh": volume_wh,
                "price_micro_cents_per_kwh": price_micro_cents_per_kwh,
                "counterparty": counterparty,
                "status": "open",
                "created_by": actor,
                "note": note,
            },
            audit_action="trade.add",
            entity="trade_position",
            detail=f"{'long' if volume_wh > 0 else 'short'} {volume_wh}Wh"
            f" {region} {kind} at {site_code}",
            lookup=position_row,
            spec=_SPEC,
        )


def pnl_cents(volume_wh: int, price_diff_micro: int, slots: int = 1) -> int:
    """Exact P&L cents for a signed volume and a price difference.

    With ``slots`` the difference is against the sum of hourly
    prices, so the divisor carries the slot count; either way a
    fractional cent is refused, never rounded.
    """
    return exact_cents(volume_wh * price_diff_micro, _CENT_DIVISOR * slots, "pnl")


def close_position(
    store: Store, actor: str, code: str, *, close_price_micro_cents_per_kwh: int
) -> Payload:
    """Close an open position at a price, realizing exact P&L."""
    market.require_price_micro(close_price_micro_cents_per_kwh, "close_price")

    def extra(row: Row) -> dict[str, object]:
        realized = pnl_cents(
            int(row["volume_wh"]),
            close_price_micro_cents_per_kwh - int(row["price_micro_cents_per_kwh"]),
        )
        return {
            "close_price_micro_cents_per_kwh": close_price_micro_cents_per_kwh,
            "realized_pnl_cents": realized,
            "closed_by": actor,
            "closed_at": now_stamp(),
        }

    return entity.transitioned(
        store,
        actor,
        lookup=position_row,
        code=code,
        spec=_SPEC,
        table="trade_positions",
        label="trade position",
        allowed_from=("open",),
        target="closed",
        entity="trade_position",
        audit_action="trade.close",
        extra=extra,
        audit_detail_fn=lambda row: f"close_price={close_price_micro_cents_per_kwh}",
    )


def settle_position(store: Store, actor: str, code: str) -> Payload:
    """Settle a closed position; the closer cannot settle their own."""
    return entity.transitioned(
        store,
        actor,
        lookup=position_row,
        code=code,
        spec=_SPEC,
        table="trade_positions",
        label="trade position",
        allowed_from=("closed",),
        target="settled",
        entity="trade_position",
        audit_action="trade.settle",
        audit_detail="",
        guard=lambda row: entity.require_second_person(
            row["closed_by"], actor, "the closer cannot settle their own position"
        ),
        extra={"settled_by": actor, "settled_at": now_stamp()},
    )


def position_pnl(store: Store, code: str) -> Payload:
    """Realized P&L when closed, mark-to-market when open.

    Marking an open position needs the complete hourly series for
    its region and kind; a gap is a conflict, not an estimate.
    """
    row = position_row(store, code)
    base: Payload = {
        "code": row["code"],
        "site": row["site_code"],
        "region": row["region"],
        "kind": row["kind"],
        "status": row["status"],
        "direction": "long" if int(row["volume_wh"]) > 0 else "short",
        "volume_wh": int(row["volume_wh"]),
        "period_start": row["period_start"],
        "period_end": row["period_end"],
        "price_micro_cents_per_kwh": int(row["price_micro_cents_per_kwh"]),
        "price_usd_per_kwh": format_price_micro(int(row["price_micro_cents_per_kwh"])),
    }
    if row["status"] in ("closed", "settled"):
        realized = int(row["realized_pnl_cents"])
        return {
            **base,
            "pnl_kind": "realized",
            "close_price_micro_cents_per_kwh": int(row["close_price_micro_cents_per_kwh"]),
            "market_slots": None,
            "market_price_sum_micro_cents_per_kwh": None,
            "pnl_cents": realized,
            "pnl_usd": format_cents(realized),
            "complete": True,
        }
    start, end, slots = market.hourly_period(
        str(row["period_start"]), str(row["period_end"]), "position period"
    )
    slots, price_sum = market.require_complete_series(
        store, str(row["region"]), str(row["kind"]), start, end, slots
    )
    trade_sum = int(row["price_micro_cents_per_kwh"]) * slots
    marked = pnl_cents(int(row["volume_wh"]), price_sum - trade_sum, slots)
    return {
        **base,
        "pnl_kind": "mark_to_market",
        "close_price_micro_cents_per_kwh": None,
        "market_slots": slots,
        "market_price_sum_micro_cents_per_kwh": price_sum,
        "market_average_micro_cents_per_kwh": (
            price_sum // slots if price_sum % slots == 0 else None
        ),
        "pnl_cents": marked,
        "pnl_usd": format_cents(marked),
        "complete": True,
    }
