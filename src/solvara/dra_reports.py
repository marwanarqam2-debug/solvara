"""Aggregator portfolio report: commitment, delivery and money due.

One batched scan over aggregators with their active programs,
verified-event performance and settlement position as of a date.
The report is a concern (exit 1 through the CLI) when an active
aggregator has no active program selling its envelope, when a
confirmed settlement is past its due date still unsettled, or when
verified performance across its events falls below 80% of what was
dispatched — the aggregator is being paid for load it does not
actually move.
"""

from __future__ import annotations

from solvara import entity, sites
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import date_or_today
from solvara.units import ratio_bp

PERFORMANCE_FLOOR_BP = 8000


def portfolio_report(
    store: Store, site_code: str | None = None, as_of: str | None = None
) -> Payload:
    sites.require_site_filter(store, site_code)
    day = date_or_today(as_of, "as_of")
    rows = store.fetch_all(
        "SELECT dra_aggregators.code, dra_aggregators.status,"
        " dra_aggregators.market, dra_aggregators.max_capacity_w,"
        " sites.code AS site_code,"
        " (SELECT COUNT(*) FROM dra_programs"
        "   WHERE aggregator_id = dra_aggregators.id"
        "   AND status = 'active') AS active_programs,"
        " (SELECT COALESCE(SUM(committed_capacity_w), 0)"
        "   FROM dra_programs WHERE aggregator_id = dra_aggregators.id"
        "   AND status = 'active' AND starts_on <= ? AND ends_on > ?)"
        "   AS committed_w,"
        " (SELECT COUNT(*) FROM dra_events"
        "   JOIN dra_programs ON dra_programs.id = dra_events.program_id"
        "   WHERE dra_programs.aggregator_id = dra_aggregators.id"
        "   AND dra_events.status = 'verified') AS verified_events,"
        " (SELECT COALESCE(SUM(dra_events.dispatched_wh), 0)"
        "   FROM dra_events"
        "   JOIN dra_programs ON dra_programs.id = dra_events.program_id"
        "   WHERE dra_programs.aggregator_id = dra_aggregators.id"
        "   AND dra_events.status = 'verified') AS dispatched_wh,"
        " (SELECT COALESCE(SUM(MIN(dra_events.curtailed_wh,"
        "        dra_events.dispatched_wh)), 0)"
        "   FROM dra_events"
        "   JOIN dra_programs ON dra_programs.id = dra_events.program_id"
        "   WHERE dra_programs.aggregator_id = dra_aggregators.id"
        "   AND dra_events.status = 'verified') AS performance_wh,"
        " (SELECT COUNT(*) FROM dra_settlements"
        "   JOIN dra_programs ON dra_programs.id = dra_settlements.program_id"
        "   WHERE dra_programs.aggregator_id = dra_aggregators.id"
        "   AND dra_settlements.status = 'confirmed'"
        "   AND dra_settlements.due_on < ?) AS overdue_count,"
        " (SELECT COALESCE(SUM(dra_settlements.net_cents), 0)"
        "   FROM dra_settlements"
        "   JOIN dra_programs ON dra_programs.id = dra_settlements.program_id"
        "   WHERE dra_programs.aggregator_id = dra_aggregators.id"
        "   AND dra_settlements.status = 'confirmed')"
        "   AS confirmed_due_cents,"
        " (SELECT COALESCE(SUM(dra_settlements.net_cents), 0)"
        "   FROM dra_settlements"
        "   JOIN dra_programs ON dra_programs.id = dra_settlements.program_id"
        "   WHERE dra_programs.aggregator_id = dra_aggregators.id"
        "   AND dra_settlements.status = 'settled')"
        "   AS settled_net_cents"
        " FROM dra_aggregators"
        " JOIN sites ON sites.id = dra_aggregators.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " ORDER BY dra_aggregators.code",
        (day.isoformat(), day.isoformat(), day.isoformat(), site_code, site_code),
    )
    aggregator_rows: list[Payload] = []
    for row in rows:
        performance_bp = ratio_bp(int(row["performance_wh"]), int(row["dispatched_wh"]))
        underperforming = performance_bp is not None and performance_bp < PERFORMANCE_FLOOR_BP
        idle = str(row["status"]) == "active" and int(row["active_programs"]) == 0
        overdue = int(row["overdue_count"]) > 0
        aggregator_rows.append(
            {
                "aggregator": row["code"],
                "site": row["site_code"],
                "status": row["status"],
                "market": row["market"],
                "max_capacity_w": int(row["max_capacity_w"]),
                "active_programs": int(row["active_programs"]),
                "committed_w": int(row["committed_w"]),
                "utilization_bp": ratio_bp(int(row["committed_w"]), int(row["max_capacity_w"])),
                "verified_events": int(row["verified_events"]),
                "dispatched_wh": int(row["dispatched_wh"]),
                "performance_wh": int(row["performance_wh"]),
                "performance_bp": performance_bp,
                "overdue_count": int(row["overdue_count"]),
                "confirmed_due_cents": int(row["confirmed_due_cents"]),
                "settled_net_cents": int(row["settled_net_cents"]),
                "idle": idle,
                "overdue": overdue,
                "underperforming": underperforming,
                "concern": bool(idle or overdue or underperforming),
            }
        )
    return {
        "as_of": day.isoformat(),
        "site": site_code,
        "aggregator_count": len(aggregator_rows),
        "active_count": entity.count_where(aggregator_rows, "status", "active"),
        "concern_count": entity.count_flag(aggregator_rows, "concern"),
        "overdue_count": entity.total_of(aggregator_rows, "overdue_count"),
        "committed_w": entity.total_of(aggregator_rows, "committed_w"),
        "confirmed_due_cents": entity.total_of(aggregator_rows, "confirmed_due_cents"),
        "settled_net_cents": entity.total_of(aggregator_rows, "settled_net_cents"),
        "has_dra_concern": any(bool(r["concern"]) for r in aggregator_rows),
        "aggregators": aggregator_rows,
    }
