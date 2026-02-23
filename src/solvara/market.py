"""Energy market prices: hourly series, completeness and averages.

A market price is one hourly slot in one region for one market kind
(day-ahead, intraday or balancing), priced in micro-cents per kWh so
settlement arithmetic stays exact integer work. Prices may be
negative, as day-ahead prices regularly are. A series is complete
for a period when every hourly slot in it is present; money
calculations (position P&L, PPA settlement, imbalance) require a
complete series and refuse to price over gaps, while the
completeness and average reports state the gaps explicitly.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from solvara import entity, validate
from solvara.entity_present import present_all
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, parse_instant, require_period
from solvara.units import format_price_micro

PRICE_KINDS = ("day_ahead", "intraday", "balancing")
# $100 per kWh in micro-cents: far above any real print, low enough
# that volume-times-price products stay comfortably in int64 range
# for the volumes the position limits allow.
MAX_PRICE_MICRO = 10_000_000_000
MAX_SLOTS = 8_784  # one leap year of hourly slots
_MISSING_LIST_CAP = 168

_SELECT = "SELECT * FROM market_prices"
_SPEC: entity.Spec = (
    "code",
    "region",
    "kind",
    "period_start",
    "period_end",
    "price_micro_cents_per_kwh",
    entity.price_field("price_usd_per_kwh", "price_micro_cents_per_kwh"),
    "source",
    "note",
)
price_row = entity.row_lookup(_SELECT, "market_prices", "market price")
get_price = entity.presenter(price_row, _SPEC)


def require_region(text: str) -> str:
    """Market regions are uppercase codes: GB, DE-LU, US-CAISO."""
    return validate.require_code(text, "region")


def require_price_micro(value: int, field: str = "price") -> int:
    if abs(value) > MAX_PRICE_MICRO:
        raise ValidationError(
            f"{field} is outside the supported price range", code="price_out_of_range"
        )
    return value


def hourly_period(
    period_start: str, period_end: str, field: str = "period"
) -> tuple[datetime, datetime, int]:
    """Parse a whole-hour period; return (start, end, slot count).

    Market periods align to the hour boundary and span whole hours,
    so completeness is a slot count, never a prorating question.
    """
    start = parse_instant(period_start, "period_start")
    end = parse_instant(period_end, "period_end")
    require_period(start, end, field)
    for moment, name in ((start, "period_start"), (end, "period_end")):
        if moment.minute or moment.second or moment.microsecond:
            raise ValidationError(
                f"{name} must align to the hour boundary", code="period_not_hourly"
            )
    seconds = int((end - start).total_seconds())
    if seconds % 3600 != 0:
        raise ValidationError(f"{field} must span whole hours", code="period_not_hourly")
    slots = seconds // 3600
    if slots > MAX_SLOTS:
        raise ValidationError(
            f"{field} spans {slots} hourly slots, over the {MAX_SLOTS} maximum",
            code="period_too_long",
        )
    return start, end, slots


def add_price(
    store: Store,
    actor: str,
    *,
    code: str,
    region: str,
    kind: str,
    period_start: str,
    period_end: str,
    price_micro_cents_per_kwh: int,
    source: str,
    note: str = "",
) -> Payload:
    """Record one hourly price slot; overlaps in the series refused."""
    code = validate.require_code(code)
    region = require_region(region)
    kind = validate.require_choice(kind, PRICE_KINDS, "kind")
    require_price_micro(price_micro_cents_per_kwh)
    source = validate.require_name(source, "source", max_len=80)
    note = validate.optional_text(note, "note")
    start, end, slots = hourly_period(period_start, period_end, "price period")
    if slots != 1:
        raise ValidationError(
            "a market price covers exactly one hourly slot", code="price_not_hourly"
        )
    with store.transaction():
        entity.require_unique_code(store, "market_prices", code, "market price")
        overlap = store.fetch_one(
            "SELECT code FROM market_prices WHERE region = ? AND kind = ?"
            " AND period_start < ? AND ? < period_end LIMIT 1",
            (region, kind, format_instant(end), format_instant(start)),
        )
        if overlap is not None:
            raise ConflictError(
                f"{kind} price for {region} overlaps {overlap['code']}",
                code="market_price_overlap",
            )
        return entity.create_row(
            store,
            actor,
            table="market_prices",
            label="market price",
            values={
                "code": code,
                "region": region,
                "kind": kind,
                "period_start": format_instant(start),
                "period_end": format_instant(end),
                "price_micro_cents_per_kwh": price_micro_cents_per_kwh,
                "source": source,
                "note": note,
            },
            audit_action="market.price_add",
            entity="market_price",
            detail=f"{region} {kind} {format_instant(start)}",
            lookup=price_row,
            spec=_SPEC,
        )


def list_prices(
    store: Store,
    *,
    region: str | None = None,
    kind: str | None = None,
    period_from: str | None = None,
    period_to: str | None = None,
) -> list[Payload]:
    """Prices in one series slice, oldest slot first."""
    region = require_region(region) if region is not None else None
    kind = validate.require_choice(kind, PRICE_KINDS, "kind") if kind is not None else None
    start = parse_instant(period_from, "from") if period_from else None
    end = parse_instant(period_to, "to") if period_to else None
    if start is not None and end is not None:
        require_period(start, end, "price list period")
    rows = store.fetch_all(
        f"{_SELECT} WHERE (? IS NULL OR region = ?) AND (? IS NULL OR kind = ?)"
        " AND (? IS NULL OR period_start >= ?) AND (? IS NULL OR period_start < ?)"
        " ORDER BY region, kind, period_start",
        (
            region,
            region,
            kind,
            kind,
            format_instant(start) if start else None,
            format_instant(start) if start else None,
            format_instant(end) if end else None,
            format_instant(end) if end else None,
        ),
    )
    return present_all(rows, _SPEC)


def series_rows(store: Store, region: str, kind: str, start: datetime, end: datetime) -> list[Row]:
    """Price rows whose slots fall inside [start, end), oldest first."""
    return store.fetch_all(
        f"{_SELECT} WHERE region = ? AND kind = ?"
        " AND period_start >= ? AND period_start < ? ORDER BY period_start",
        (region, kind, format_instant(start), format_instant(end)),
    )


def missing_slots(rows: list[Row], start: datetime, slots: int) -> list[str]:
    """Hourly slot starts in the period with no price row."""
    present = {str(row["period_start"]) for row in rows}
    return [
        stamp
        for offset in range(slots)
        if (stamp := format_instant(start + timedelta(hours=offset))) not in present
    ]


def completeness(
    store: Store, *, region: str, kind: str, period_start: str, period_end: str
) -> Payload:
    """Hourly completeness of one series over a period."""
    region = require_region(region)
    kind = validate.require_choice(kind, PRICE_KINDS, "kind")
    start, end, slots = hourly_period(period_start, period_end)
    rows = series_rows(store, region, kind, start, end)
    missing = missing_slots(rows, start, slots)
    return {
        "region": region,
        "kind": kind,
        "period_start": format_instant(start),
        "period_end": format_instant(end),
        "expected_slots": slots,
        "present_slots": len(rows),
        "missing_slots": len(missing),
        "missing": missing[:_MISSING_LIST_CAP],
        "missing_truncated": len(missing) > _MISSING_LIST_CAP,
        "complete": not missing,
    }


def average_price(
    store: Store, *, region: str, kind: str, period_start: str, period_end: str
) -> Payload:
    """Exact average over the present slots, gaps stated, never filled.

    The average is reported as a sum over slots plus the whole
    micro-cent average when it divides exactly; a fractional average
    is reported as null rather than rounded.
    """
    report = completeness(
        store,
        region=region,
        kind=kind,
        period_start=period_start,
        period_end=period_end,
    )
    start = parse_instant(period_start, "period_start")
    end = parse_instant(period_end, "period_end")
    rows = series_rows(store, str(report["region"]), str(report["kind"]), start, end)
    prices = [int(row["price_micro_cents_per_kwh"]) for row in rows]
    total = sum(prices)
    count = len(prices)
    average = total // count if count and total % count == 0 else None
    return {
        **report,
        "price_sum_micro_cents_per_kwh": total,
        "average_micro_cents_per_kwh": average,
        "average_usd_per_kwh": (format_price_micro(average) if average is not None else None),
        "min_micro_cents_per_kwh": min(prices) if prices else None,
        "max_micro_cents_per_kwh": max(prices) if prices else None,
    }


def require_complete_series(
    store: Store, region: str, kind: str, start: datetime, end: datetime, slots: int
) -> tuple[int, int]:
    """(slots, price sum) for a complete series, else conflict.

    Money is never priced over a gap: the caller either has every
    hourly slot or gets a typed refusal naming the missing count.
    """
    rows = series_rows(store, region, kind, start, end)
    missing = missing_slots(rows, start, slots)
    if missing:
        raise ConflictError(
            f"{kind} price series for {region} is missing {len(missing)} of"
            f" {slots} hourly slots from {missing[0]}",
            code="price_series_incomplete",
        )
    return slots, sum(int(row["price_micro_cents_per_kwh"]) for row in rows)
