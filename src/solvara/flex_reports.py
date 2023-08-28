"""Portfolio reporting for demand flexibility.

Reports derive from the registers they summarise — loads,
contracts, events, dispatches, measurements and settlements — so a
report can never disagree with the records underneath it. The
portfolio report answers the operator's questions for one
portfolio over an optional event-date window: how much capacity is
active by direction and kind, how much is committed, how events
performed against instruction (opt-outs and failures in the
denominator), and what availability, utilisation, penalties and
net settlement actually landed. The summary rolls the same figures
up per portfolio, optionally for one site, and flags
underperformance — a confirmed settlement whose performance fell
below its contract threshold — so the CLI can exit 1 on it.
"""

from __future__ import annotations

from solvara import entity, sites, validate
from solvara.flexibility import DIRECTIONS, get_portfolio, portfolio_row
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_window
from solvara.units import format_cents, format_kw, ratio_bp


def _event_totals(
    store: Store, portfolio_id: object, start: str | None, end: str | None
) -> dict[str, int]:
    row = entity.require_written(
        store.fetch_one(
            "SELECT"
            " COUNT(DISTINCT flex_events.id) AS event_count,"
            " COALESCE(SUM(CASE WHEN flex_events.status = 'settled'"
            "   THEN 1 ELSE 0 END), 0) AS settled_count,"
            " COALESCE(SUM(CASE WHEN flex_events.status IN"
            "   ('scheduled','dispatched') THEN 1 ELSE 0 END), 0)"
            "   AS open_count,"
            " COALESCE(SUM(CASE WHEN flex_events.status = 'cancelled'"
            "   THEN 1 ELSE 0 END), 0) AS cancelled_count"
            " FROM flex_events"
            " JOIN flex_contracts ON flex_contracts.id = flex_events.contract_id"
            " WHERE flex_contracts.portfolio_id = ?"
            " AND (? IS NULL OR date(flex_events.starts_at) >= ?)"
            " AND (? IS NULL OR date(flex_events.starts_at) <= ?)",
            (portfolio_id, start, start, end, end),
        )
    )
    money = entity.require_written(
        store.fetch_one(
            "SELECT"
            " COALESCE(SUM(flex_dispatches.instructed_w), 0) AS instructed_w,"
            " COALESCE(SUM(CASE WHEN flex_dispatches.status = 'opted_out'"
            "   THEN flex_dispatches.instructed_w ELSE 0 END), 0)"
            "   AS opted_out_w,"
            " COALESCE(SUM(CASE WHEN flex_dispatches.status = 'failed'"
            "   THEN flex_dispatches.instructed_w ELSE 0 END), 0)"
            "   AS failed_w"
            " FROM flex_dispatches"
            " JOIN flex_events ON flex_events.id = flex_dispatches.event_id"
            " JOIN flex_contracts ON flex_contracts.id = flex_events.contract_id"
            " WHERE flex_contracts.portfolio_id = ?"
            " AND flex_events.status IN ('measured','settled')"
            " AND (? IS NULL OR date(flex_events.starts_at) >= ?)"
            " AND (? IS NULL OR date(flex_events.starts_at) <= ?)",
            (portfolio_id, start, start, end, end),
        )
    )
    delivered = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(flex_measurements.delivered_w), 0) AS delivered_w,"
            " COALESCE(SUM(flex_measurements.delivered_wh), 0) AS delivered_wh"
            " FROM flex_measurements"
            " JOIN flex_events ON flex_events.id = flex_measurements.event_id"
            " JOIN flex_contracts ON flex_contracts.id = flex_events.contract_id"
            " WHERE flex_contracts.portfolio_id = ?"
            " AND (? IS NULL OR date(flex_events.starts_at) >= ?)"
            " AND (? IS NULL OR date(flex_events.starts_at) <= ?)",
            (portfolio_id, start, start, end, end),
        )
    )
    settled = entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS settlement_count,"
            " COALESCE(SUM(flex_settlements.availability_cents), 0)"
            "   AS availability_cents,"
            " COALESCE(SUM(flex_settlements.utilisation_cents), 0)"
            "   AS utilisation_cents,"
            " COALESCE(SUM(flex_settlements.penalty_cents), 0)"
            "   AS penalty_cents,"
            " COALESCE(SUM(flex_settlements.net_cents), 0) AS net_cents,"
            " COALESCE(SUM(CASE WHEN flex_settlements.performance_bp"
            "   < flex_contracts.threshold_bp THEN 1 ELSE 0 END), 0)"
            "   AS underperforming_count"
            " FROM flex_settlements"
            " JOIN flex_events ON flex_events.id = flex_settlements.event_id"
            " JOIN flex_contracts ON flex_contracts.id = flex_events.contract_id"
            " WHERE flex_contracts.portfolio_id = ?"
            " AND flex_settlements.status IN ('confirmed','paid')"
            " AND (? IS NULL OR date(flex_events.starts_at) >= ?)"
            " AND (? IS NULL OR date(flex_events.starts_at) <= ?)",
            (portfolio_id, start, start, end, end),
        )
    )
    totals: dict[str, int] = {}
    for source in (row, money, delivered, settled):
        for key, value in source.items():
            totals[key] = int(value)
    return totals


def _portfolio_figures(
    store: Store, portfolio: Payload, start: str | None, end: str | None
) -> Payload:
    totals = _event_totals(store, portfolio["id"], start, end)
    figures: Payload = {
        "portfolio": portfolio["code"],
        "site": portfolio["site"],
        "status": portfolio["status"],
        "active_capacity_w": portfolio["active_capacity_w"],
        "active_capacity_kw": portfolio["active_capacity_kw"],
        "capacity_by_direction_w": portfolio["capacity_by_direction_w"],
        "committed_w": portfolio["committed_w"],
        "event_count": totals["event_count"],
        "settled_event_count": totals["settled_count"],
        "open_event_count": totals["open_count"],
        "cancelled_event_count": totals["cancelled_count"],
        "instructed_w": totals["instructed_w"],
        "delivered_w": totals["delivered_w"],
        "delivered_kw": format_kw(totals["delivered_w"]),
        "delivered_wh": totals["delivered_wh"],
        "performance_bp": ratio_bp(totals["delivered_w"], totals["instructed_w"]),
        "opted_out_w": totals["opted_out_w"],
        "failed_w": totals["failed_w"],
        "opt_out_share_bp": ratio_bp(totals["opted_out_w"], totals["instructed_w"]),
        "settlement_count": totals["settlement_count"],
        "availability_cents": totals["availability_cents"],
        "utilisation_cents": totals["utilisation_cents"],
        "penalty_cents": totals["penalty_cents"],
        "penalty_usd": format_cents(totals["penalty_cents"]),
        "net_cents": totals["net_cents"],
        "net_usd": format_cents(totals["net_cents"]),
        "underperforming_count": totals["underperforming_count"],
    }
    return figures


def portfolio_report(
    store: Store,
    code: str,
    from_on: str | None = None,
    to_on: str | None = None,
) -> Payload:
    start, end = day_window(from_on, to_on)
    row = portfolio_row(store, code)
    presented = get_portfolio(store, code)
    presented["id"] = row["id"]
    figures = _portfolio_figures(store, presented, start, end)
    by_kind = store.fetch_all(
        "SELECT load_kind, COUNT(*) AS load_count,"
        " COALESCE(SUM(enrolled_w), 0) AS active_w FROM flex_loads"
        " WHERE portfolio_id = ? AND status = 'active'"
        " GROUP BY load_kind ORDER BY load_kind",
        (row["id"],),
    )
    contracts = store.fetch_all(
        "SELECT code, market, status, committed_w FROM flex_contracts"
        " WHERE portfolio_id = ? ORDER BY code",
        (row["id"],),
    )
    return {
        "code": code,
        "from": start,
        "to": end,
        **figures,
        "directions": list(DIRECTIONS),
        "active_by_kind": [
            {
                "load_kind": kind["load_kind"],
                "load_count": int(kind["load_count"]),
                "active_w": int(kind["active_w"]),
                "active_kw": format_kw(int(kind["active_w"])),
            }
            for kind in by_kind
        ],
        "contracts": [
            {
                "contract": contract["code"],
                "market": contract["market"],
                "status": contract["status"],
                "committed_w": int(contract["committed_w"]),
            }
            for contract in contracts
        ],
        "underperforming": figures["underperforming_count"] > 0,  # type: ignore[operator]
    }


def summary_report(
    store: Store,
    site_code: str | None = None,
    from_on: str | None = None,
    to_on: str | None = None,
) -> Payload:
    start, end = day_window(from_on, to_on)
    if site_code is not None:
        sites.check_site_filter(store, validate.require_code(site_code, "site"))
    rows = store.fetch_all(
        "SELECT flex_portfolios.code AS code FROM flex_portfolios"
        " JOIN sites ON sites.id = flex_portfolios.site_id"
        " WHERE (? IS NULL OR sites.code = ?) ORDER BY flex_portfolios.code",
        (site_code, site_code),
    )
    portfolios: list[Payload] = []
    for row in rows:
        code = str(row["code"])
        presented = get_portfolio(store, code)
        presented["id"] = portfolio_row(store, code)["id"]
        portfolios.append(_portfolio_figures(store, presented, start, end))
    totals = {
        key: sum(int(p[key]) for p in portfolios)  # type: ignore[arg-type]
        for key in (
            "active_capacity_w",
            "committed_w",
            "event_count",
            "settled_event_count",
            "open_event_count",
            "instructed_w",
            "delivered_w",
            "delivered_wh",
            "availability_cents",
            "utilisation_cents",
            "penalty_cents",
            "net_cents",
            "underperforming_count",
        )
    }
    return {
        "site": site_code,
        "from": start,
        "to": end,
        "portfolio_count": len(portfolios),
        "portfolios": portfolios,
        **totals,
        "net_usd": format_cents(totals["net_cents"]),
        "performance_bp": ratio_bp(totals["delivered_w"], totals["instructed_w"]),
        "underperforming": totals["underperforming_count"] > 0,
    }
