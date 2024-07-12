"""Peer-to-peer trading reports.

The community report rolls the book up per market — members, open
orders, traded watt-hours at a volume-weighted clearing price,
paid and unpaid settlement money with fees, overdue position as
of a day, and open disputes — and flags concern when money is
overdue, a dispute is open, or a suspended community still has
open orders. The member statement is the same ledger from one
member's side: bought and sold energy, paid and received money,
unpaid and overdue balances, and live credit exposure against
their limit.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.p2p_communities import community_row, list_communities
from solvara.p2p_members import list_members, member_row
from solvara.p2p_orders import buyer_exposure_cents
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_or_today
from solvara.units import half_up_div


def _aggregate(store: Store, sql: str, params: tuple[object, ...]) -> dict[str, int]:
    row = entity.require_written(store.fetch_one(sql, params))
    return {key: int(value or 0) for key, value in row.items()}


def community_report(
    store: Store,
    *,
    community_code: str | None = None,
    as_of: str | None = None,
) -> Payload:
    day = day_or_today(as_of, "as_of")
    communities = list_communities(store, status=None, pricing_model=None, site_code=None)
    if community_code is not None:
        wanted = validate.require_code(community_code, "community")
        communities = [c for c in communities if c["code"] == wanted]
        if not communities:
            community_row(store, wanted)  # raises typed not-found
    rows: list[Payload] = []
    for community in communities:
        totals = _aggregate(
            store,
            "SELECT"
            " (SELECT COALESCE(SUM(quantity_wh), 0) FROM p2p_trades"
            "   JOIN p2p_communities ON p2p_communities.id = p2p_trades.community_id"
            "   WHERE p2p_communities.code = ?"
            "   AND p2p_trades.status != 'cancelled') AS traded_wh,"
            " (SELECT COALESCE(SUM(quantity_wh * price_micro), 0) FROM p2p_trades"
            "   JOIN p2p_communities ON p2p_communities.id = p2p_trades.community_id"
            "   WHERE p2p_communities.code = ?"
            "   AND p2p_trades.status != 'cancelled') AS weighted_price,"
            " (SELECT COALESCE(SUM(amount_cents), 0) FROM p2p_settlements"
            "   JOIN p2p_trades ON p2p_trades.id = p2p_settlements.trade_id"
            "   JOIN p2p_communities ON p2p_communities.id = p2p_trades.community_id"
            "   WHERE p2p_communities.code = ?"
            "   AND p2p_settlements.status = 'paid') AS paid_cents,"
            " (SELECT COALESCE(SUM(fee_cents), 0) FROM p2p_settlements"
            "   JOIN p2p_trades ON p2p_trades.id = p2p_settlements.trade_id"
            "   JOIN p2p_communities ON p2p_communities.id = p2p_trades.community_id"
            "   WHERE p2p_communities.code = ?"
            "   AND p2p_settlements.status = 'paid') AS fee_cents,"
            " (SELECT COALESCE(SUM(amount_cents), 0) FROM p2p_settlements"
            "   JOIN p2p_trades ON p2p_trades.id = p2p_settlements.trade_id"
            "   JOIN p2p_communities ON p2p_communities.id = p2p_trades.community_id"
            "   WHERE p2p_communities.code = ?"
            "   AND p2p_settlements.status = 'issued'"
            "   AND p2p_settlements.due_on < ?) AS overdue_cents",
            (community["code"],) * 4 + (community["code"], day),
        )
        traded = totals["traded_wh"]
        rows.append(
            {
                "community": community["code"],
                "site": community["site"],
                "status": community["status"],
                "pricing_model": community["pricing_model"],
                "active_members": community["active_members"],
                "open_orders": community["open_orders"],
                "trades": community["trades"],
                "traded_wh": traded,
                "avg_price_micro": (
                    half_up_div(totals["weighted_price"], traded) if traded else None
                ),
                "paid_cents": totals["paid_cents"],
                "fee_cents": totals["fee_cents"],
                "unpaid_cents": community["unpaid_cents"],
                "overdue_cents": totals["overdue_cents"],
                "open_disputes": community["open_disputes"],
            }
        )
    concern = any(
        int(row["overdue_cents"]) > 0
        or int(row["open_disputes"]) > 0
        or (row["status"] == "suspended" and int(row["open_orders"]) > 0)
        for row in rows
    )
    return {
        "as_of": day,
        "community_count": len(rows),
        "traded_wh": entity.total_of(rows, "traded_wh"),
        "paid_cents": entity.total_of(rows, "paid_cents"),
        "fee_cents": entity.total_of(rows, "fee_cents"),
        "unpaid_cents": entity.total_of(rows, "unpaid_cents"),
        "overdue_cents": entity.total_of(rows, "overdue_cents"),
        "open_dispute_count": entity.total_of(rows, "open_disputes"),
        "has_community_concern": concern,
        "communities": rows,
    }


def member_statement(
    store: Store,
    *,
    community_code: str | None = None,
    as_of: str | None = None,
) -> Payload:
    day = day_or_today(as_of, "as_of")
    members = list_members(
        store, community_code=community_code, status=None, role=None, kind=None
    )
    rows: list[Payload] = []
    for member in members:
        row = member_row(store, str(member["code"]))
        totals = _aggregate(
            store,
            "SELECT"
            " (SELECT COALESCE(SUM(amount_cents), 0) FROM p2p_settlements"
            "   JOIN p2p_trades ON p2p_trades.id = p2p_settlements.trade_id"
            "   JOIN p2p_orders ON p2p_orders.id = p2p_trades.bid_id"
            "   WHERE p2p_orders.member_id = ?"
            "   AND p2p_settlements.status = 'paid') AS paid_cents,"
            " (SELECT COALESCE(SUM(amount_cents - fee_cents), 0)"
            "   FROM p2p_settlements"
            "   JOIN p2p_trades ON p2p_trades.id = p2p_settlements.trade_id"
            "   JOIN p2p_orders ON p2p_orders.id = p2p_trades.offer_id"
            "   WHERE p2p_orders.member_id = ?"
            "   AND p2p_settlements.status = 'paid') AS received_cents,"
            " (SELECT COALESCE(SUM(amount_cents), 0) FROM p2p_settlements"
            "   JOIN p2p_trades ON p2p_trades.id = p2p_settlements.trade_id"
            "   JOIN p2p_orders ON p2p_orders.id = p2p_trades.bid_id"
            "   WHERE p2p_orders.member_id = ?"
            "   AND p2p_settlements.status = 'issued'"
            "   AND p2p_settlements.due_on < ?) AS overdue_cents,"
            " (SELECT COUNT(*) FROM p2p_disputes"
            "   JOIN p2p_trades ON p2p_trades.id = p2p_disputes.trade_id"
            "   JOIN p2p_orders ON p2p_orders.id IN"
            "     (p2p_trades.offer_id, p2p_trades.bid_id)"
            "   WHERE p2p_orders.member_id = ?"
            "   AND p2p_disputes.status IN ('open','investigating'))"
            "   AS open_disputes",
            (row["id"], row["id"], row["id"], day, row["id"]),
        )
        exposure = buyer_exposure_cents(store, row["id"])
        rows.append(
            {
                "member": member["code"],
                "community": member["community"],
                "role": member["role"],
                "status": member["status"],
                "bought_wh": member["bought_wh"],
                "sold_wh": member["sold_wh"],
                "paid_cents": totals["paid_cents"],
                "received_cents": totals["received_cents"],
                "unpaid_cents": member["unpaid_cents"],
                "overdue_cents": totals["overdue_cents"],
                "exposure_cents": exposure,
                "credit_limit_cents": member["credit_limit_cents"],
                "open_disputes": totals["open_disputes"],
            }
        )
    concern = any(
        int(row["overdue_cents"]) > 0
        or int(row["open_disputes"]) > 0
        or int(row["exposure_cents"]) > int(row["credit_limit_cents"])
        for row in rows
    )
    return {
        "as_of": day,
        "member_count": len(rows),
        "bought_wh": entity.total_of(rows, "bought_wh"),
        "sold_wh": entity.total_of(rows, "sold_wh"),
        "paid_cents": entity.total_of(rows, "paid_cents"),
        "received_cents": entity.total_of(rows, "received_cents"),
        "unpaid_cents": entity.total_of(rows, "unpaid_cents"),
        "overdue_cents": entity.total_of(rows, "overdue_cents"),
        "has_member_concern": concern,
        "members": rows,
    }
