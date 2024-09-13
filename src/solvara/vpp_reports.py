"""Virtual power plant reporting: capacity, dispatch, market, availability.

Each report derives from the same presenters ``show`` uses, so a
report row and a shown entity can never disagree, and carries the
negative flag the CLI exits 1 on: an active portfolio below its
target capacity or with a failed dispatch signal, dispatch
performance below the portfolio availability target, or accepted
bid value still unsettled past its delivery day.
"""

from __future__ import annotations

from solvara import entity, sites
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_or_today
from solvara.units import ratio_bp
from solvara.vpp_availability import list_availability
from solvara.vpp_dispatch import list_signals
from solvara.vpp_market import list_bids
from solvara.vpp_portfolios import list_portfolios
from solvara.vpp_settlements import list_settlements


def portfolio_report(
    store: Store, *, site_code: str | None = None, as_of: str | None = None
) -> Payload:
    sites.require_site_filter(store, site_code)
    rows: list[Payload] = [
        {
            "portfolio": p["code"],
            "site": p["site"],
            "market_zone": p["market_zone"],
            "kind": p["kind"],
            "status": p["status"],
            "active_capacity_w": p["active_capacity_w"],
            "target_capacity_w": p["target_capacity_w"],
            "target_cover_bp": p["target_cover_bp"],
            "meets_target": p["meets_target"],
            "active_enrollments": p["active_enrollments"],
            "open_signals": p["open_signals"],
            "failed_signals": p["failed_signals"],
            "dispatch_success_bp": p["dispatch_success_bp"],
            "latest_baseline_on": p["latest_baseline_on"],
        }
        for p in list_portfolios(store, site_code=site_code)
    ]
    concern = any(
        (r["status"] == "active" and not r["meets_target"]) or int(r["failed_signals"]) > 0
        for r in rows
    )
    return {
        "as_of": day_or_today(as_of, "as_of"),
        "portfolio_count": len(rows),
        "active_count": entity.count_where(rows, "status", "active"),
        "active_capacity_w": entity.total_of(rows, "active_capacity_w"),
        "target_capacity_w": sum(
            int(r["target_capacity_w"]) for r in rows if r["status"] == "active"
        ),
        "below_target_count": sum(
            1 for r in rows if r["status"] == "active" and not r["meets_target"]
        ),
        "active_enrollments": entity.total_of(rows, "active_enrollments"),
        "open_signals": entity.total_of(rows, "open_signals"),
        "failed_signals": entity.total_of(rows, "failed_signals"),
        "has_portfolio_concern": concern,
        "portfolios": rows,
    }


def dispatch_report(store: Store, *, as_of: str | None = None) -> Payload:
    day = day_or_today(as_of, "as_of")
    signals = list_signals(store)
    portfolios = {str(p["code"]): p for p in list_portfolios(store)}
    rows: list[Payload] = []
    for s in signals:
        portfolio = portfolios[str(s["portfolio"])]
        target_bp = int(portfolio["availability_target_bp"])
        performance = s["performance_bp"]
        rows.append(
            {
                "signal": s["code"],
                "portfolio": s["portfolio"],
                "kind": s["kind"],
                "dispatch_on": s["dispatch_on"],
                "status": s["status"],
                "requested_power_w": s["requested_power_w"],
                "delivered_power_w": s["delivered_power_w"],
                "performance_bp": performance,
                "availability_target_bp": target_bp,
                "below_target": (performance is not None and int(performance) < target_bp),
                "baseline": s["baseline"],
                "response_vs_baseline_w": s["response_vs_baseline_w"],
            }
        )
    completed = [r for r in rows if r["status"] == "completed"]
    requested = entity.total_of(completed, "requested_power_w")
    delivered = entity.total_of(completed, "delivered_power_w")
    overdue_open = sum(
        1 for r in rows if r["status"] in ("issued", "acknowledged") and str(r["dispatch_on"]) < day
    )
    concern = (
        any(bool(r["below_target"]) for r in rows)
        or entity.count_where(rows, "status", "failed") > 0
        or overdue_open > 0
    )
    return {
        "as_of": day,
        "signal_count": len(rows),
        "open_count": sum(1 for r in rows if r["status"] in ("issued", "acknowledged")),
        "completed_count": len(completed),
        "failed_count": entity.count_where(rows, "status", "failed"),
        "cancelled_count": entity.count_where(rows, "status", "cancelled"),
        "requested_power_w": requested,
        "delivered_power_w": delivered,
        "overall_performance_bp": ratio_bp(delivered, requested),
        "below_target_count": entity.count_flag(rows, "below_target"),
        "overdue_open_count": overdue_open,
        "has_dispatch_concern": concern,
        "signals": rows,
    }


def market_report(store: Store, *, as_of: str | None = None) -> Payload:
    day = day_or_today(as_of, "as_of")
    bids = list_bids(store)
    settlements = list_settlements(store)
    rows: list[Payload] = [
        {
            "bid": b["code"],
            "portfolio": b["portfolio"],
            "market": b["market"],
            "delivery_on": b["delivery_on"],
            "status": b["status"],
            "offered_power_w": b["offered_power_w"],
            "accepted_power_w": b["accepted_power_w"],
            "acceptance_bp": b["acceptance_bp"],
            "accepted_value_cents": b["accepted_value_cents"],
        }
        for b in bids
    ]
    settled_portfolios = {str(s["portfolio"]) for s in settlements if s["status"] == "settled"}
    unsettled = [
        r
        for r in rows
        if r["status"] == "accepted"
        and str(r["delivery_on"]) < day
        and str(r["portfolio"]) not in settled_portfolios
    ]
    concern = bool(unsettled) or any(
        s["status"] in ("draft", "confirmed") and str(s["period_end"]) < day for s in settlements
    )
    return {
        "as_of": day,
        "bid_count": len(rows),
        "submitted_count": entity.count_where(rows, "status", "submitted"),
        "accepted_count": entity.count_where(rows, "status", "accepted"),
        "rejected_count": entity.count_where(rows, "status", "rejected"),
        "offered_power_w": entity.total_of(rows, "offered_power_w"),
        "accepted_power_w": entity.total_of(rows, "accepted_power_w"),
        "accepted_value_cents": entity.total_of(rows, "accepted_value_cents"),
        "settlement_count": len(settlements),
        "settled_count": entity.count_where(settlements, "status", "settled"),
        "settled_net_cents": sum(
            int(s["net_cents"]) for s in settlements if s["status"] == "settled"
        ),
        "open_settlement_net_cents": sum(
            int(s["net_cents"]) for s in settlements if s["status"] in ("draft", "confirmed")
        ),
        "unsettled_accepted_count": len(unsettled),
        "has_market_concern": concern,
        "bids": rows,
    }


def availability_report(store: Store, *, as_of: str | None = None) -> Payload:
    """Declared availability against contracted capacity and target.

    Verified declarations are judged against their portfolio's
    availability target; recorded declarations still unverified
    before ``as_of`` are overdue evidence. Either flags concern.
    """
    day = day_or_today(as_of, "as_of")
    portfolios = {str(p["code"]): p for p in list_portfolios(store)}
    rows: list[Payload] = []
    for a in list_availability(store):
        target_bp = int(portfolios[str(a["portfolio"])]["availability_target_bp"])
        rows.append(
            {
                "declaration": a["code"],
                "enrollment": a["enrollment"],
                "portfolio": a["portfolio"],
                "asset": a["asset"],
                "declared_on": a["declared_on"],
                "status": a["status"],
                "contracted_power_w": a["contracted_power_w"],
                "available_power_w": a["available_power_w"],
                "availability_bp": a["availability_bp"],
                "availability_target_bp": target_bp,
                "derated_w": a["derated_w"],
                "below_target": (
                    a["status"] == "verified"
                    and a["availability_bp"] is not None
                    and int(a["availability_bp"]) < target_bp
                ),
                "overdue_unverified": (a["status"] == "recorded" and str(a["declared_on"]) < day),
            }
        )
    verified = [r for r in rows if r["status"] == "verified"]
    contracted = entity.total_of(verified, "contracted_power_w")
    available = entity.total_of(verified, "available_power_w")
    concern = any(bool(r["below_target"]) or bool(r["overdue_unverified"]) for r in rows)
    return {
        "as_of": day,
        "declaration_count": len(rows),
        "verified_count": len(verified),
        "recorded_count": entity.count_where(rows, "status", "recorded"),
        "contracted_power_w": contracted,
        "available_power_w": available,
        "derated_w": contracted - available,
        "overall_availability_bp": ratio_bp(available, contracted),
        "below_target_count": entity.count_flag(rows, "below_target"),
        "overdue_unverified_count": entity.count_flag(rows, "overdue_unverified"),
        "has_availability_concern": concern,
        "declarations": rows,
    }
