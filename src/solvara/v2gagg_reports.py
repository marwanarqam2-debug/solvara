"""Aggregator pool report: membership, money in flight, concerns.

One batched scan over pools with their active membership and
export capacity, settlement counts, the net distributable cents of
confirmed and paid periods, how much of that net member allocations
already cover, and how many allocations are still unpaid or held.
A pool is a concern (exit 1 through the CLI) when it is active but
has fallen below its minimum membership, or when any allocation is
held -- held money is a member query or a meter dispute waiting on
a human, and it should not sit quietly. Draft and closed pools
report without raising concerns; they are not trading.
"""

from __future__ import annotations

from solvara import entity, sites
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import date_or_today
from solvara.units import half_up_div, ratio_bp


def pool_report(store: Store, site_code: str | None = None, as_of: str | None = None) -> Payload:
    sites.require_site_filter(store, site_code)
    day = date_or_today(as_of, "as_of")
    rows = store.fetch_all(
        "SELECT v2gagg_pools.code, v2gagg_pools.status,"
        " v2gagg_pools.market, v2gagg_pools.min_members,"
        " v2gagg_pools.fee_bp, sites.code AS site_code,"
        " (SELECT COUNT(*) FROM v2gagg_members"
        "   WHERE pool_id = v2gagg_pools.id AND status = 'active')"
        "   AS active_members,"
        " (SELECT COALESCE(SUM(export_limit_w), 0) FROM v2gagg_members"
        "   WHERE pool_id = v2gagg_pools.id AND status = 'active')"
        "   AS active_export_w,"
        " (SELECT COUNT(*) FROM v2gagg_settlements"
        "   WHERE pool_id = v2gagg_pools.id AND status = 'draft')"
        "   AS draft_settlements,"
        " (SELECT COUNT(*) FROM v2gagg_settlements"
        "   WHERE pool_id = v2gagg_pools.id AND status = 'confirmed')"
        "   AS confirmed_settlements,"
        " (SELECT COALESCE(SUM(exported_wh), 0) FROM v2gagg_settlements"
        "   WHERE pool_id = v2gagg_pools.id"
        "   AND status IN ('confirmed','paid')) AS exported_wh,"
        " (SELECT COALESCE(SUM(energy_revenue_cents + availability_cents), 0)"
        "   FROM v2gagg_settlements WHERE pool_id = v2gagg_pools.id"
        "   AND status IN ('confirmed','paid')) AS gross_cents,"
        " (SELECT COALESCE(SUM(imbalance_penalty_cents), 0)"
        "   FROM v2gagg_settlements WHERE pool_id = v2gagg_pools.id"
        "   AND status IN ('confirmed','paid')) AS penalty_cents,"
        " (SELECT COALESCE(SUM(a.gross_share_cents - a.degradation_cents), 0)"
        "   FROM v2gagg_allocations a"
        "   JOIN v2gagg_settlements s ON s.id = a.settlement_id"
        "   WHERE s.pool_id = v2gagg_pools.id AND a.status <> 'void')"
        "   AS allocated_cents,"
        " (SELECT COUNT(*) FROM v2gagg_allocations a"
        "   JOIN v2gagg_settlements s ON s.id = a.settlement_id"
        "   WHERE s.pool_id = v2gagg_pools.id"
        "   AND a.status IN ('pending','approved')) AS unpaid_allocations,"
        " (SELECT COUNT(*) FROM v2gagg_allocations a"
        "   JOIN v2gagg_settlements s ON s.id = a.settlement_id"
        "   WHERE s.pool_id = v2gagg_pools.id AND a.status = 'held')"
        "   AS held_allocations"
        " FROM v2gagg_pools"
        " JOIN sites ON sites.id = v2gagg_pools.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " ORDER BY v2gagg_pools.code",
        (site_code, site_code),
    )
    # Fee rounds per settlement, so sum the per-period split rather
    # than re-deriving it from aggregate gross.
    splits: dict[str, tuple[int, int]] = {}
    for split in store.fetch_all(
        "SELECT v2gagg_pools.code AS pool_code,"
        " v2gagg_settlements.energy_revenue_cents"
        " + v2gagg_settlements.availability_cents AS gross,"
        " v2gagg_pools.fee_bp AS fee_bp"
        " FROM v2gagg_settlements"
        " JOIN v2gagg_pools ON v2gagg_pools.id = v2gagg_settlements.pool_id"
        " WHERE v2gagg_settlements.status IN ('confirmed','paid')"
    ):
        gross_one = int(split["gross"])
        fee_one = half_up_div(gross_one * int(split["fee_bp"]), 10_000)
        gross_so_far, fee_so_far = splits.get(str(split["pool_code"]), (0, 0))
        splits[str(split["pool_code"])] = (gross_so_far + gross_one, fee_so_far + fee_one)
    pool_rows: list[Payload] = []
    for row in rows:
        gross, fee = splits.get(str(row["code"]), (0, 0))
        net = gross - fee - int(row["penalty_cents"])
        allocated = int(row["allocated_cents"])
        active_members = int(row["active_members"])
        below_min = active_members < int(row["min_members"])
        held = int(row["held_allocations"])
        trading = str(row["status"]) in ("active", "suspended")
        concern = bool(trading and ((below_min and row["status"] == "active") or held))
        pool_rows.append(
            {
                "pool": row["code"],
                "site": row["site_code"],
                "status": row["status"],
                "market": row["market"],
                "active_members": active_members,
                "min_members": int(row["min_members"]),
                "below_min_members": below_min,
                "active_export_limit_w": int(row["active_export_w"]),
                "draft_settlements": int(row["draft_settlements"]),
                "confirmed_settlements": int(row["confirmed_settlements"]),
                "exported_wh": int(row["exported_wh"]),
                "gross_cents": gross,
                "fee_cents": fee,
                "penalty_cents": int(row["penalty_cents"]),
                "net_distributable_cents": net,
                "allocated_cents": allocated,
                "unallocated_cents": net - allocated,
                "allocation_coverage_bp": ratio_bp(allocated, net) if net else None,
                "unpaid_allocations": int(row["unpaid_allocations"]),
                "held_allocations": held,
                "concern": concern,
            }
        )
    return {
        "as_of": day.isoformat(),
        "site": site_code,
        "pool_count": len(pool_rows),
        "active_count": entity.count_where(pool_rows, "status", "active"),
        "concern_count": entity.count_flag(pool_rows, "concern"),
        "active_members": entity.total_of(pool_rows, "active_members"),
        "active_export_limit_w": entity.total_of(pool_rows, "active_export_limit_w"),
        "exported_wh": entity.total_of(pool_rows, "exported_wh"),
        "net_distributable_cents": entity.total_of(pool_rows, "net_distributable_cents"),
        "allocated_cents": entity.total_of(pool_rows, "allocated_cents"),
        "unallocated_cents": entity.total_of(pool_rows, "unallocated_cents"),
        "unpaid_allocations": entity.total_of(pool_rows, "unpaid_allocations"),
        "held_allocations": entity.total_of(pool_rows, "held_allocations"),
        "has_v2gagg_concern": any(bool(r["concern"]) for r in pool_rows),
        "pools": pool_rows,
    }
