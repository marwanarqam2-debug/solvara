"""Community solar reporting: carve-out, subscriptions, credits.

Reports read the same derived figures the registers present, so a
report can never disagree with ``show``. Bad news exits 1: a garden
whose low-income carve-out is unmet while its general pool is full
or low-income subscribers wait, offers left to expire undecided, and
bill credits whose fee exceeds their value.
"""

from __future__ import annotations

from solvara import batchfetch, entity, sites, validate
from solvara import community_solar as cs
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import date_or_today, day_or_today, day_window, parse_day
from solvara.units import mean_int, ratio_bp


def garden_report(
    store: Store, *, site_code: str | None = None, as_of: str | None = None
) -> Payload:
    """Per-garden subscription and low-income carve-out position."""
    sites.require_site_filter(store, site_code)
    day = day_or_today(as_of, "as_of")
    gardens = cs.list_gardens(store, site_code=site_code)
    # One grouped count for every garden, not a count per garden.
    waiting_by_garden = batchfetch.totals(
        store,
        "SELECT cs_gardens.code AS garden_code, COUNT(*) AS n FROM cs_waitlist"
        " JOIN cs_subscribers ON cs_subscribers.id = cs_waitlist.subscriber_id"
        " JOIN cs_gardens ON cs_gardens.id = cs_waitlist.garden_id",
        "cs_gardens.code",
        [garden["code"] for garden in gardens],
        key="garden_code",
        tail=" AND cs_waitlist.status IN ('waiting','offered')"
        " AND cs_subscribers.kind = 'low_income' GROUP BY cs_gardens.code",
    )
    rows: list[Payload] = []
    shortfall: list[str] = []
    for garden in gardens:
        waiting_low = waiting_by_garden.get(garden["code"], {"n": 0})["n"]
        concern = bool(
            garden["status"] == "open"
            and not garden["carveout_met"]
            and (garden["general_available_shares"] == 0 or waiting_low)
        )
        if concern:
            shortfall.append(str(garden["code"]))
        rows.append(
            {
                "garden": garden["code"],
                "site": garden["site"],
                "status": garden["status"],
                "total_shares": garden["total_shares"],
                "reserved_shares": garden["reserved_shares"],
                "subscribed_bp": garden["subscribed_bp"],
                "carveout_shares": garden["carveout_shares"],
                "low_income_reserved_shares": garden["low_income_reserved_shares"],
                "carveout_met": garden["carveout_met"],
                "general_available_shares": garden["general_available_shares"],
                "low_income_waiting": int(waiting_low),
                "carveout_concern": concern,
            }
        )
    return {
        "as_of": day,
        "garden_count": len(rows),
        "total_shares": sum(int(r["total_shares"]) for r in rows),
        "reserved_shares": sum(int(r["reserved_shares"]) for r in rows),
        "carveout_shares": sum(int(r["carveout_shares"]) for r in rows),
        "low_income_reserved_shares": sum(int(r["low_income_reserved_shares"]) for r in rows),
        "carveout_shortfall_gardens": shortfall,
        "has_carveout_shortfall": bool(shortfall),
        "gardens": rows,
    }


def subscription_report(
    store: Store, *, garden_code: str | None = None, as_of: str | None = None
) -> Payload:
    """Subscription mix, churn and waitlist ageing, optionally per garden."""
    if garden_code is not None:
        cs.garden_row(store, garden_code)
    day = date_or_today(as_of, "as_of")
    garden_filter = validate.optional_code(garden_code, "garden")
    rows = store.fetch_all(
        "SELECT cs_subscriptions.status AS status, cs_subscriptions.shares AS shares,"
        " cs_subscriptions.is_low_income AS is_low_income,"
        " cs_subscribers.kind AS kind, cs_gardens.code AS garden"
        " FROM cs_subscriptions"
        " JOIN cs_gardens ON cs_gardens.id = cs_subscriptions.garden_id"
        " JOIN cs_subscribers ON cs_subscribers.id = cs_subscriptions.subscriber_id"
        " WHERE (? IS NULL OR cs_gardens.code = ?)",
        (garden_filter, garden_filter),
    )
    by_status = entity.grouped_rows(
        [dict(r) for r in rows],
        "status",
        lambda group: {
            "subscriptions": len(group),
            "shares": sum(int(r["shares"]) for r in group),
        },
    )
    by_kind = entity.grouped_rows(
        [dict(r) for r in rows if r["status"] in ("pending", "active", "suspended")],
        "kind",
        lambda group: {
            "subscriptions": len(group),
            "shares": sum(int(r["shares"]) for r in group),
        },
    )
    active = [r for r in rows if r["status"] == "active"]
    churned = [r for r in rows if r["status"] == "churned"]
    ended = [r for r in rows if r["status"] in ("churned", "transferred")]
    active_shares = sum(int(r["shares"]) for r in active)
    low_active = sum(int(r["shares"]) for r in active if r["is_low_income"])
    waitlist = store.fetch_all(
        "SELECT cs_waitlist.status AS status, cs_waitlist.joined_on AS joined_on,"
        " cs_waitlist.offer_expires_on AS offer_expires_on, cs_waitlist.code AS code"
        " FROM cs_waitlist JOIN cs_gardens ON cs_gardens.id = cs_waitlist.garden_id"
        " WHERE (? IS NULL OR cs_gardens.code = ?)",
        (garden_filter, garden_filter),
    )
    waiting = [r for r in waitlist if r["status"] == "waiting"]
    expired_offers = [
        str(r["code"])
        for r in waitlist
        if r["status"] == "offered" and str(r["offer_expires_on"]) < day.isoformat()
    ]
    wait_days = [(day - parse_day(str(r["joined_on"]), "joined_on")).days for r in waiting]
    return {
        "as_of": day.isoformat(),
        "garden": garden_code,
        "subscription_count": len(rows),
        "active_count": len(active),
        "active_shares": active_shares,
        "low_income_active_shares": low_active,
        "low_income_share_bp": ratio_bp(low_active, active_shares),
        "churned_count": len(churned),
        "transferred_count": len(ended) - len(churned),
        "churn_rate_bp": ratio_bp(len(churned), len(active) + len(ended)),
        "by_status": by_status,
        "by_kind": by_kind,
        "waitlisted_count": len(waiting),
        "offered_count": len([r for r in waitlist if r["status"] == "offered"]),
        "mean_wait_days": mean_int(wait_days),
        "max_wait_days": max(wait_days) if wait_days else None,
        "expired_offers": expired_offers,
        "has_expired_offers": bool(expired_offers),
    }


def credit_ledger(
    store: Store,
    *,
    garden_code: str | None = None,
    from_on: str | None = None,
    to_on: str | None = None,
) -> Payload:
    """Bill-credit money by status and garden over a period window."""
    if garden_code is not None:
        cs.garden_row(store, garden_code)
    start, end = day_window(from_on, to_on)
    garden_filter = validate.optional_code(garden_code, "garden")
    rows = store.fetch_all(
        "SELECT cs_bill_credits.status AS status,"
        " cs_bill_credits.allocated_wh AS allocated_wh,"
        " cs_bill_credits.credit_cents AS credit_cents,"
        " cs_bill_credits.fee_cents AS fee_cents,"
        " cs_bill_credits.net_cents AS net_cents,"
        " cs_bill_credits.applied_cents AS applied_cents,"
        " cs_gardens.code AS garden, cs_periods.period_start AS period_start"
        " FROM cs_bill_credits"
        " JOIN cs_periods ON cs_periods.id = cs_bill_credits.period_id"
        " JOIN cs_gardens ON cs_gardens.id = cs_periods.garden_id"
        " WHERE (? IS NULL OR cs_gardens.code = ?)"
        " AND (? IS NULL OR cs_periods.period_start >= ?)"
        " AND (? IS NULL OR cs_periods.period_start <= ?)"
        " ORDER BY cs_periods.period_start, cs_gardens.code",
        (garden_filter, garden_filter, start, start, end, end),
    )

    def totals(group: list[Payload]) -> dict[str, object]:
        return {
            "credits": len(group),
            "allocated_wh": sum(int(r["allocated_wh"]) for r in group),
            "credit_cents": sum(int(r["credit_cents"]) for r in group),
            "fee_cents": sum(int(r["fee_cents"]) for r in group),
            "net_cents": sum(int(r["net_cents"]) for r in group),
            "applied_cents": sum(int(r["applied_cents"]) for r in group),
        }

    live = [dict(r) for r in rows if r["status"] != "void"]
    negative = [r for r in live if int(r["net_cents"]) < 0]
    outstanding = sum(
        int(r["net_cents"]) - int(r["applied_cents"])
        for r in live
        if r["status"] in ("pending", "settled", "partially_applied")
    )
    return {
        "garden": garden_code,
        "from": start,
        "to": end,
        "credit_count": len(live),
        "allocated_wh": sum(int(r["allocated_wh"]) for r in live),
        "credit_cents": sum(int(r["credit_cents"]) for r in live),
        "fee_cents": sum(int(r["fee_cents"]) for r in live),
        "net_cents": sum(int(r["net_cents"]) for r in live),
        "applied_cents": sum(int(r["applied_cents"]) for r in live),
        "outstanding_cents": outstanding,
        "negative_count": len(negative),
        "negative_cents": sum(int(r["net_cents"]) for r in negative),
        "has_negative_credits": bool(negative),
        "by_status": entity.grouped_rows(live, "status", totals),
        "by_garden": entity.grouped_rows(live, "garden", totals),
    }
