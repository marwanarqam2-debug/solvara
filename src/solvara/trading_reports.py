"""Trading reports: limits, hedge ratio, imbalance and site totals.

Reports never invent a price or a forecast: a hedge ratio without a
forecast is partial, an imbalance charge needs the complete
balancing series, and mark-to-market totals count the positions
they could not price instead of silently dropping them.
"""

from __future__ import annotations

from datetime import datetime

from solvara import market, metering, trading, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import format_instant
from solvara.units import exact_cents, format_cents, ratio_bp


def forecast_wh(
    store: Store, site_id: int, start: datetime, end: datetime, source: str | None = None
) -> tuple[int, int]:
    """(expected Wh, forecast count) for active forecasts in the window.

    Only forecasts whose whole window falls inside [start, end)
    count; overlapping sources sum, so operators filter by source
    when several models forecast the same site.
    """
    row = store.fetch_one(
        "SELECT COALESCE(SUM(expected_wh), 0) AS wh, COUNT(*) AS n FROM forecasts"
        " WHERE site_id = ? AND status = 'active'"
        " AND valid_from >= ? AND valid_to <= ?"
        " AND (? IS NULL OR source = ?)",
        (site_id, format_instant(start), format_instant(end), source, source),
    )
    return (int(row["wh"]), int(row["n"])) if row else (0, 0)


def position_limits(
    store: Store, *, site_code: str, period_start: str, period_end: str
) -> Payload:
    """Open volume against the rated capacity-hour limit for a period."""
    start, end, slots = market.hourly_period(period_start, period_end)
    site = get_site_row(store, site_code)
    rated_w, limit_wh = trading.rated_capacity_wh(store, site_code, slots)
    open_wh = trading.open_volume_wh(store, int(site["id"]), start, end)
    count = store.fetch_one(
        "SELECT COUNT(*) AS n FROM trade_positions WHERE site_id = ?"
        " AND status = 'open' AND period_start < ? AND ? < period_end",
        (site["id"], format_instant(end), format_instant(start)),
    )
    return {
        "site": site["code"],
        "period_start": format_instant(start),
        "period_end": format_instant(end),
        "slots": slots,
        "rated_w": rated_w,
        "limit_wh": limit_wh,
        "open_volume_wh": open_wh,
        "open_positions": int(count["n"]) if count else 0,
        "headroom_wh": limit_wh - open_wh,
        "utilization_bp": ratio_bp(open_wh, limit_wh) if limit_wh else None,
        "over_limit": open_wh > limit_wh,
    }


def hedge_report(
    store: Store,
    *,
    site_code: str,
    period_start: str,
    period_end: str,
    source: str | None = None,
) -> Payload:
    """Net open position against forecast generation, in basis points.

    Positions count when their whole period falls inside the window.
    A long book hedges expected generation sales; shorts subtract.
    Over-hedged means the net long exceeds the forecast itself.
    """
    start, end, _slots = market.hourly_period(period_start, period_end)
    site = get_site_row(store, site_code)
    source = validate.require_name(source, "source", max_len=80) if source else None
    expected_wh, forecasts = forecast_wh(store, int(site["id"]), start, end, source)
    rows = store.fetch_all(
        "SELECT * FROM trade_positions WHERE site_id = ?"
        " AND period_start >= ? AND period_end <= ? ORDER BY period_start, code",
        (site["id"], format_instant(start), format_instant(end)),
    )
    open_rows = [row for row in rows if row["status"] == "open"]
    long_wh = sum(int(r["volume_wh"]) for r in open_rows if int(r["volume_wh"]) > 0)
    short_wh = -sum(int(r["volume_wh"]) for r in open_rows if int(r["volume_wh"]) < 0)
    net_wh = long_wh - short_wh
    hedge_bp = ratio_bp(net_wh, expected_wh) if expected_wh else None
    return {
        "site": site["code"],
        "period_start": format_instant(start),
        "period_end": format_instant(end),
        "source": source,
        "forecasts": forecasts,
        "forecast_wh": expected_wh,
        "open_positions": len(open_rows),
        "long_wh": long_wh,
        "short_wh": short_wh,
        "net_open_wh": net_wh,
        "gross_open_wh": long_wh + short_wh,
        "closed_net_wh": sum(
            int(r["volume_wh"]) for r in rows if r["status"] == "closed"
        ),
        "settled_net_wh": sum(
            int(r["volume_wh"]) for r in rows if r["status"] == "settled"
        ),
        "hedge_bp": hedge_bp,
        "gross_hedge_bp": (
            ratio_bp(long_wh + short_wh, expected_wh) if expected_wh else None
        ),
        "unhedged_wh": expected_wh - net_wh,
        "over_hedged": hedge_bp is not None and hedge_bp > 10_000,
        "partial": forecasts == 0,
    }


def imbalance_report(
    store: Store,
    *,
    site_code: str,
    region: str,
    period_start: str,
    period_end: str,
    forecast_volume_wh: int | None = None,
    actual_volume_wh: int | None = None,
    source: str | None = None,
) -> Payload:
    """Imbalance charge for forecast-versus-actual deviation.

    Deviation is actual minus forecast. A shortfall buys the missing
    energy at the balancing price (positive charge); a surplus sells
    at balancing (negative charge, a credit). Forecast defaults to
    active forecasts in the window, actual to metered generation;
    either may be stated explicitly. The balancing series must be
    complete and the charge exact cents.
    """
    region = market.require_region(region)
    start, end, slots = market.hourly_period(period_start, period_end)
    site = get_site_row(store, site_code)
    source = validate.require_name(source, "source", max_len=80) if source else None
    partial = False
    if forecast_volume_wh is None:
        forecast_volume_wh, forecasts = forecast_wh(
            store, int(site["id"]), start, end, source
        )
        if forecasts == 0:
            raise ValidationError(
                f"no active forecast for {site_code} in the period;"
                " state --forecast-kwh explicitly",
                code="forecast_missing",
            )
    if forecast_volume_wh < 0:
        raise ValidationError("forecast volume must not be negative", code="negative_value")
    if actual_volume_wh is None:
        energy = metering.energy_between(
            store, site_code=site_code, kind="generation", start=start, end=end
        )
        actual_volume_wh = int(energy["energy_wh"])
        partial = bool(energy["partial"]) or int(energy["intervals"]) == 0
    if actual_volume_wh < 0:
        raise ValidationError("actual volume must not be negative", code="negative_value")
    slots, price_sum = market.require_complete_series(
        store, region, "balancing", start, end, slots
    )
    deviation_wh = actual_volume_wh - forecast_volume_wh
    charge = exact_cents(
        -deviation_wh * price_sum, slots * 1_000_000_000, "imbalance charge"
    )
    direction = "balanced"
    if deviation_wh < 0:
        direction = "shortfall"
    elif deviation_wh > 0:
        direction = "surplus"
    return {
        "site": site["code"],
        "region": region,
        "period_start": format_instant(start),
        "period_end": format_instant(end),
        "forecast_wh": forecast_volume_wh,
        "actual_wh": actual_volume_wh,
        "deviation_wh": deviation_wh,
        "direction": direction,
        "balancing_slots": slots,
        "balancing_price_sum_micro_cents_per_kwh": price_sum,
        "balancing_average_micro_cents_per_kwh": (
            price_sum // slots if price_sum % slots == 0 else None
        ),
        "charge_cents": charge,
        "charge_usd": format_cents(charge),
        "partial": partial,
    }


def _site_totals(rows: list[Row]) -> Payload:
    open_rows = [row for row in rows if row["status"] == "open"]
    return {
        "positions": len(rows),
        "open_positions": len(open_rows),
        "closed_positions": sum(1 for row in rows if row["status"] == "closed"),
        "settled_positions": sum(1 for row in rows if row["status"] == "settled"),
        "long_open_wh": sum(
            int(r["volume_wh"]) for r in open_rows if int(r["volume_wh"]) > 0
        ),
        "short_open_wh": -sum(
            int(r["volume_wh"]) for r in open_rows if int(r["volume_wh"]) < 0
        ),
        "net_open_wh": sum(int(r["volume_wh"]) for r in open_rows),
        "realized_pnl_cents": sum(
            int(r["realized_pnl_cents"] or 0)
            for r in rows
            if r["status"] in ("closed", "settled")
        ),
        "settled_pnl_cents": sum(
            int(r["realized_pnl_cents"] or 0)
            for r in rows
            if r["status"] == "settled"
        ),
    }


def trading_report(
    store: Store,
    *,
    period_start: str,
    period_end: str,
    site_code: str | None = None,
) -> Payload:
    """Position and PPA totals by site over a period.

    Positions overlapping the window count; finalized PPA
    settlements whose period falls inside it add their amount.
    Open positions are marked to market where the series is
    complete and the result is exact cents; the rest are counted
    as unpriced rather than dropped.
    """
    start, end, _slots = market.hourly_period(period_start, period_end)
    site = get_site_row(store, site_code) if site_code else None
    rows = store.fetch_all(
        "SELECT trade_positions.*, sites.code AS site_code FROM trade_positions"
        " JOIN sites ON sites.id = trade_positions.site_id"
        " WHERE trade_positions.period_start < ? AND ? < trade_positions.period_end"
        " AND (? IS NULL OR trade_positions.site_id = ?)"
        " ORDER BY sites.code, trade_positions.period_start, trade_positions.code",
        (
            format_instant(end), format_instant(start),
            int(site["id"]) if site else None, int(site["id"]) if site else None,
        ),
    )
    by_site: dict[str, list[Row]] = {}
    for row in rows:
        by_site.setdefault(str(row["site_code"]), []).append(row)
    ppa_rows = store.fetch_all(
        "SELECT sites.code AS site_code, COUNT(*) AS n,"
        " COALESCE(SUM(ppa_settlements.amount_cents), 0) AS cents"
        " FROM ppa_settlements"
        " JOIN ppa_terms ON ppa_terms.id = ppa_settlements.ppa_id"
        " JOIN contracts ON contracts.id = ppa_terms.contract_id"
        " JOIN sites ON sites.id = contracts.site_id"
        " WHERE ppa_settlements.status = 'finalized'"
        " AND ppa_settlements.period_start >= ? AND ppa_settlements.period_end <= ?"
        " AND (? IS NULL OR sites.id = ?) GROUP BY sites.code",
        (
            format_instant(start), format_instant(end),
            int(site["id"]) if site else None, int(site["id"]) if site else None,
        ),
    )
    ppa_by_site = {str(row["site_code"]): row for row in ppa_rows}
    sites: list[Payload] = []
    for code in sorted(set(by_site) | set(ppa_by_site)):
        totals = _site_totals(by_site.get(code, []))
        marked_cents = 0
        unpriced = 0
        for row in by_site.get(code, []):
            if row["status"] != "open":
                continue
            try:
                marked_cents += int(trading.position_pnl(store, str(row["code"]))["pnl_cents"])
            except (ConflictError, ValidationError):
                unpriced += 1
        ppa = ppa_by_site.get(code)
        sites.append({
            "site": code,
            **totals,
            "mark_to_market_cents": marked_cents,
            "unpriced_open_positions": unpriced,
            "ppa_finalized_settlements": int(ppa["n"]) if ppa else 0,
            "ppa_finalized_cents": int(ppa["cents"]) if ppa else 0,
        })
    keys = (
        "positions", "open_positions", "closed_positions", "settled_positions",
        "long_open_wh", "short_open_wh", "net_open_wh", "realized_pnl_cents",
        "settled_pnl_cents", "mark_to_market_cents", "unpriced_open_positions",
        "ppa_finalized_settlements", "ppa_finalized_cents",
    )
    return {
        "period_start": format_instant(start),
        "period_end": format_instant(end),
        "site": site["code"] if site else None,
        "sites": sites,
        "totals": {key: sum(int(entry[key]) for entry in sites) for key in keys},
        "partial": any(int(entry["unpriced_open_positions"]) for entry in sites),
    }
