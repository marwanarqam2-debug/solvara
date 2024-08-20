"""Rollup views over contract-horizon items.

The classification seam lives in ``contract_horizon`` (which
contracts are live, banded, covered); this module only aggregates
those items -- band and cumulative totals, per-kind, per-site and
per-counterparty rollups, and the headline rollup -- so the two
halves stay separately readable and neither re-derives the other.
"""

from __future__ import annotations

from solvara.contracts import CONTRACT_KINDS
from solvara.render import Payload

LIVE_STATUSES = ("active", "suspended")
BANDS: tuple[tuple[str, int | None, int | None], ...] = (
    ("expired", None, 0),
    ("1_30", 1, 30),
    ("31_90", 31, 90),
    ("91_180", 91, 180),
    ("181_365", 181, 365),
    ("over_365", 366, None),
)
CUMULATIVE_DAYS = (30, 90, 180, 365)


def total_cents(items: list[Payload], key: str) -> int:
    return sum(int(i[key]) for i in items)


def count_flag(items: list[Payload], flag: str) -> int:
    return sum(1 for i in items if flag in i["flags"])


def totals(items: list[Payload]) -> Payload:
    return {
        "count": len(items),
        "active": sum(1 for i in items if i["status"] == "active"),
        "suspended": sum(1 for i in items if i["status"] == "suspended"),
        "annualised_fixed_fee_cents": total_cents(items, "annualised_fixed_fee_cents"),
        "remaining_fixed_fee_cents": total_cents(items, "remaining_fixed_fee_cents"),
        "unpriced": sum(1 for i in items if int(i["fixed_fee_cents"]) == 0),
        "uncovered": sum(1 for i in items if not i["renewal_covered"]),
    }


def group_rows(items: list[Payload], within_days: int, key: str, names: list[str]) -> list[Payload]:
    """Per-site/per-counterparty rollup rows for ``names`` in order."""
    rows: list[Payload] = []
    for name in names:
        own = [i for i in items if i[key] == name]
        live = [i for i in own if i["status"] in LIVE_STATUSES]
        rows.append(
            {
                key: name,
                "total": len(own),
                "live": len(live),
                "in_force": sum(1 for i in own if i["in_force"]),
                "expired_active": count_flag(own, "expired_but_active"),
                "expiring_within_days": sum(
                    1 for i in own if i["in_force"] and int(i["days_to_expiry"]) <= within_days
                ),
                "uncovered_within_warn": count_flag(own, "uncovered_renewal"),
                "annualised_live_cents": total_cents(live, "annualised_fixed_fee_cents"),
                "remaining_live_cents": total_cents(live, "remaining_fixed_fee_cents"),
                "nearest_expiry_days": min(
                    (int(i["days_to_expiry"]) for i in own if i["in_force"]), default=None
                ),
                "compliant": not (
                    count_flag(own, "expired_but_active") or count_flag(own, "uncovered_renewal")
                ),
            }
        )
    return rows


def pick(items: list[Payload], keys: str) -> list[Payload]:
    return [{key: item[key] for key in keys.split()} for item in items]


def band_rows(items: list[Payload]) -> list[Payload]:
    return [
        {
            "band": name,
            "min_days": low,
            "max_days": high,
            **totals([i for i in items if i["band"] == name]),
        }
        for name, low, high in BANDS
    ]


def cumulative_rows(in_force: list[Payload]) -> list[Payload]:
    return [
        {"within_days": limit, **totals([i for i in in_force if int(i["days_to_expiry"]) <= limit])}
        for limit in CUMULATIVE_DAYS
    ]


def kind_rows(live: list[Payload]) -> list[Payload]:
    return [
        {"kind": name, **totals([i for i in live if i["kind"] == name])} for name in CONTRACT_KINDS
    ]


def rollup(
    items: list[Payload],
    *,
    live: list[Payload],
    in_force: list[Payload],
    expiring: list[Payload],
    expired_active: list[Payload],
    expired_suspended: list[Payload],
    warn_uncovered: list[Payload],
    nearest: Payload | None,
    compliant: bool,
) -> Payload:
    return {
        "total": len(items),
        "live": len(live),
        "in_force": len(in_force),
        "not_yet_started": sum(1 for i in items if i["classification"] == "not_yet_started"),
        "expired_active": len(expired_active),
        "expired_suspended": len(expired_suspended),
        "stale_drafts": count_flag(items, "stale_draft"),
        "expiring_within_days": len(expiring),
        "uncovered_within_warn": len(warn_uncovered),
        "annualised_live_cents": total_cents(live, "annualised_fixed_fee_cents"),
        "annualised_expiring_cents": total_cents(expiring, "annualised_fixed_fee_cents"),
        "remaining_live_cents": total_cents(live, "remaining_fixed_fee_cents"),
        "unpriced_live": sum(1 for i in live if int(i["fixed_fee_cents"]) == 0),
        "nearest_expiry": (
            {
                "code": nearest["code"],
                "ends_on": nearest["ends_on"],
                "days_to_expiry": nearest["days_to_expiry"],
            }
            if nearest
            else None
        ),
        "compliant": compliant,
    }
