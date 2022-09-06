"""Lease money reporting: rent due/overdue and notice deadlines.

Reports read the payments ``rent_payments`` records and the leases
behind them, as-of a date, without mutating either. Overdue rent and
passed notice deadlines are the negative answers the CLI exits 1 on.
"""

from __future__ import annotations

from solvara import validity
from solvara.render import Payload
from solvara.rent_payments import list_payments
from solvara.store import Store
from solvara.timeutil import parse_day


def rent_report(store: Store, *, as_of: str, site_code: str | None = None) -> Payload:
    """Rent due, overdue and upcoming as-of a date, totalled by site."""
    rent_day = parse_day(as_of, "as_of")
    open_payments = [
        item
        for item in list_payments(store, as_of=as_of, site_code=site_code)
        if item["stored_status"] == "scheduled" and int(item["outstanding_cents"]) > 0
    ]
    by_site: dict[str, Payload] = {}
    for item in open_payments:
        bucket = by_site.setdefault(
            str(item["site"]),
            {
                "site": item["site"],
                "due_cents": 0,
                "overdue_cents": 0,
                "upcoming_cents": 0,
                "overdue_payments": 0,
            },
        )
        amount = int(item["outstanding_cents"])
        if parse_day(str(item["due_on"])) > rent_day:
            bucket["upcoming_cents"] = int(bucket["upcoming_cents"]) + amount
        else:
            bucket["due_cents"] = int(bucket["due_cents"]) + amount
            if item["status"] == "overdue":
                bucket["overdue_cents"] = int(bucket["overdue_cents"]) + amount
                bucket["overdue_payments"] = int(bucket["overdue_payments"]) + 1
    overdue_items = [item for item in open_payments if item["status"] == "overdue"]
    return {
        "as_of": rent_day.isoformat(),
        "site": site_code,
        "due_cents": sum(int(b["due_cents"]) for b in by_site.values()),
        "overdue_cents": sum(int(b["overdue_cents"]) for b in by_site.values()),
        "upcoming_cents": sum(int(b["upcoming_cents"]) for b in by_site.values()),
        "overdue_count": len(overdue_items),
        "by_site": [by_site[key] for key in sorted(by_site)],
        "overdue": overdue_items,
    }


def expiry_report(store: Store, *, as_of: str, within_days: int = 180) -> Payload:
    """Live leases whose notice deadline or end falls in the horizon.

    A lease appears when its notice deadline is inside the horizon
    (the decision point for renewal) or it has already run past its
    end while still recorded active or suspended.
    """
    validity.require_within_days(within_days)
    notice_day = parse_day(as_of, "as_of")
    horizon = notice_day.fromordinal(notice_day.toordinal() + within_days)
    items: list[Payload] = []
    rows = store.fetch_all(
        "SELECT land_leases.*, sites.code AS site_code FROM land_leases"
        " JOIN sites ON sites.id = land_leases.site_id"
        " WHERE land_leases.status IN ('active', 'suspended')"
        " ORDER BY land_leases.ends_on, land_leases.code"
    )
    for row in rows:
        end = parse_day(str(row["ends_on"]))
        deadline = validity.notice_deadline(end, int(row["notice_period_days"]))
        if deadline > horizon and end > horizon:
            continue
        items.append(
            {
                "lease": row["code"],
                "site": row["site_code"],
                "landlord": row["landlord"],
                "parcel_ref": row["parcel_ref"],
                "status": row["status"],
                "ends_on": row["ends_on"],
                "notice_deadline": deadline.isoformat(),
                "days_to_end": (end - notice_day).days,
                "notice_due": deadline <= notice_day < end,
                "lapsed": end <= notice_day,
                "renewal_option": bool(row["renewal_option"]),
                "current_annual_rent_cents": validity.escalated_annual_cents(
                    int(row["annual_rent_cents"]),
                    int(row["rent_escalation_bp"]),
                    validity.completed_years(
                        parse_day(str(row["starts_on"])), min(notice_day, end)
                    ),
                ),
            }
        )
    return {
        "as_of": notice_day.isoformat(),
        "within_days": within_days,
        "count": len(items),
        "notice_due_count": sum(1 for item in items if item["notice_due"]),
        "lapsed_count": sum(1 for item in items if item["lapsed"]),
        "leases": items,
    }
