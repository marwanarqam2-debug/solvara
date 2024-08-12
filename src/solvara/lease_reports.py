"""Lease money reporting: rent, notice deadlines and obligations.

Reports read the payments ``rent_payments`` records and the leases
behind them, as-of a date, without mutating either. Overdue rent and
passed notice deadlines are the negative answers the CLI exits 1 on.
The obligations report joins the two narrower reports up: per lease
it prices rent escalation, the expiry/renewal window (including
whether a successor lease already covers the parcel), arrears and
any rent schedule that was never generated, then rolls the result
up by site and by landlord.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from solvara import entity, validate, validity
from solvara.leases import rent_schedule
from solvara.render import Payload
from solvara.rent_payments import list_payments
from solvara.store import Row, Store
from solvara.timeutil import add_months, parse_day
from solvara.units import half_up_div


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
    horizon = validity.horizon_day(notice_day, within_days)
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
        "notice_due_count": entity.count_flag(items, "notice_due"),
        "lapsed_count": entity.count_flag(items, "lapsed"),
        "leases": items,
    }


_LIVE_STATUSES = ("active", "suspended")
_REPORT_STATUSES = ("active", "suspended", "expired")
_SUCCESSOR_STATUSES = ("draft", "active", "suspended")
_ROLLUP_FIELDS = [
    "lease_count",
    "live_lease_count",
    "area_m2",
    "base_annual_rent_cents",
    "current_annual_rent_cents",
    "arrears_cents",
    "arrears_lease_count",
    "due_today_cents",
    "upcoming_cents",
    "paid_cents",
    "waived_cents",
    "expired_without_renewal_count",
    "notice_due_count",
    "renewal_needed_count",
    "expiring_within_count",
    "schedule_gap_due_cents",
    "breach_count",
]


def _successor(row: Row, candidates: list[Row]) -> Row | None:
    """Earliest lease already covering this parcel after ``row`` ends.

    A successor is a draft/active/suspended lease of the same parcel
    at the same site starting no earlier than this lease ends; the
    draft ``lease renew`` creates is exactly that shape. A terminated
    successor covers nothing, and a draft starting before the end is
    a competing lease, not renewal cover.
    """
    end = str(row["ends_on"])
    covering = [
        item
        for item in candidates
        if item["id"] != row["id"]
        and item["site_id"] == row["site_id"]
        and item["parcel_ref"] == row["parcel_ref"]
        and item["status"] in _SUCCESSOR_STATUSES
        and str(item["starts_on"]) >= end
    ]
    if not covering:
        return None
    return min(covering, key=lambda item: (str(item["starts_on"]), str(item["code"])))


def _payment_buckets(payments: list[Row], as_of: date) -> Payload:
    """Arrears/due-today/upcoming buckets for one lease's payments.

    Arrears follow the derived-overdue rule used everywhere else:
    scheduled, still outstanding, and due strictly before the as-of
    day. Rent due on the as-of day itself is due, not yet arrears.
    """
    zero = [
        "open_payments_count",
        "scheduled_total_cents",
        "paid_cents",
        "waived_cents",
        "arrears_cents",
        "arrears_payments",
        "arrears_partial_payments",
        "max_days_overdue",
        "due_today_cents",
        "due_today_payments",
        "upcoming_cents",
        "upcoming_payments",
    ]
    buckets: Payload = dict.fromkeys(zero, 0)
    buckets.update(
        payments_count=len(payments),
        oldest_arrears_due_on=None,
        earliest_open_due_on=None,
        first_upcoming_due_on=None,
    )
    for payment in payments:
        buckets["scheduled_total_cents"] += int(payment["amount_cents"])
        buckets["paid_cents"] += int(payment["paid_cents"])
        buckets["waived_cents"] += int(payment["waived_cents"])
        if payment["status"] != "scheduled":
            continue
        outstanding = (
            int(payment["amount_cents"]) - int(payment["paid_cents"]) - int(payment["waived_cents"])
        )
        if outstanding <= 0:
            continue
        due = parse_day(str(payment["due_on"]))
        buckets["open_payments_count"] += 1
        earliest = buckets["earliest_open_due_on"]
        if earliest is None or due.isoformat() < earliest:
            buckets["earliest_open_due_on"] = due.isoformat()
        if due < as_of:
            buckets["arrears_cents"] += outstanding
            buckets["arrears_payments"] += 1
            if int(payment["paid_cents"]) > 0:
                buckets["arrears_partial_payments"] += 1
            oldest = buckets["oldest_arrears_due_on"]
            if oldest is None or due.isoformat() < oldest:
                buckets["oldest_arrears_due_on"] = due.isoformat()
            buckets["max_days_overdue"] = max(int(buckets["max_days_overdue"]), (as_of - due).days)
        elif due == as_of:
            buckets["due_today_cents"] += outstanding
            buckets["due_today_payments"] += 1
        else:
            buckets["upcoming_cents"] += outstanding
            buckets["upcoming_payments"] += 1
            first = buckets["first_upcoming_due_on"]
            if first is None or due.isoformat() < first:
                buckets["first_upcoming_due_on"] = due.isoformat()
    return buckets


def _schedule_gap(row: Row, payments: list[Row], as_of: date) -> Payload:
    """Rent the lease schedule promises but nobody generated yet.

    Generated payments are matched to schedule periods by due date
    (the uniqueness the schedule generator itself uses), so a period
    is a gap only when no payment row exists for it at all. A gap
    already due is reported separately: it is money owed that the
    arrears buckets cannot see because no payment records it.
    """
    expected = rent_schedule(row)
    generated = {str(payment["due_on"]) for payment in payments}
    gap = [item for item in expected if str(item["due_on"]) not in generated]
    gap_due = [item for item in gap if parse_day(str(item["due_on"])) <= as_of]
    return {
        "expected_period_count": len(expected),
        "expected_total_cents": sum(int(item["amount_cents"]) for item in expected),
        "generated_period_count": len(expected) - len(gap),
        "schedule_gap_count": len(gap),
        "schedule_gap_cents": sum(int(item["amount_cents"]) for item in gap),
        "schedule_gap_due_count": len(gap_due),
        "schedule_gap_due_cents": sum(int(item["amount_cents"]) for item in gap_due),
    }


def _obligation(
    row: Row,
    candidates: list[Row],
    payments: list[Row],
    as_of: date,
    horizon: date,
) -> Payload:
    start = parse_day(str(row["starts_on"]))
    end = parse_day(str(row["ends_on"]))
    deadline = validity.notice_deadline(end, int(row["notice_period_days"]))
    successor = _successor(row, candidates)
    base = int(row["annual_rent_cents"])
    escalation_bp = int(row["rent_escalation_bp"])
    years = validity.completed_years(start, min(as_of, end))
    current = validity.escalated_annual_cents(base, escalation_bp, years)
    final = validity.escalated_annual_cents(
        base, escalation_bp, validity.completed_years(start, end)
    )
    next_escalation: date | None = None
    if escalation_bp > 0 and as_of < end:
        anniversary = add_months(start, 12 * (years + 1))
        if anniversary < end:
            next_escalation = anniversary
    next_annual = (
        validity.escalated_annual_cents(base, escalation_bp, years + 1)
        if next_escalation is not None
        else None
    )
    if row["status"] == "expired":
        phase = "expired"
    elif end <= as_of:
        phase = "lapsed"
    elif as_of < start:
        phase = "not_started"
    elif deadline <= as_of:
        phase = "notice_window"
    else:
        phase = "current"
    buckets = _payment_buckets(payments, as_of)
    expired_without = end <= as_of and successor is None
    notice_due = phase == "notice_window"
    reasons = []
    if expired_without:
        reasons.append("expired_without_renewal")
    if int(buckets["arrears_cents"]) > 0:
        reasons.append("arrears")
    item: Payload = {
        "lease": row["code"],
        "site": row["site_code"],
        "landlord": row["landlord"],
        "parcel_ref": row["parcel_ref"],
        "status": row["status"],
        "phase": phase,
        "starts_on": row["starts_on"],
        "ends_on": row["ends_on"],
        "area_m2": int(row["area_m2"]),
        "payment_frequency": row["payment_frequency"],
        "notice_period_days": int(row["notice_period_days"]),
        "notice_deadline": deadline.isoformat(),
        "days_to_notice_deadline": (deadline - as_of).days,
        "days_to_end": (end - as_of).days,
        "notice_due": notice_due,
        "notice_deadline_within_horizon": as_of <= deadline <= horizon,
        "expires_within_horizon": as_of <= end <= horizon,
        "renewal_option": bool(row["renewal_option"]),
        "renewal_covered": successor is not None,
        "successor_lease": successor["code"] if successor else None,
        "successor_status": successor["status"] if successor else None,
        "successor_starts_on": successor["starts_on"] if successor else None,
        "successor_gap_days": (
            (parse_day(str(successor["starts_on"])) - end).days if successor else None
        ),
        "renewal_needed": successor is None and phase in ("notice_window", "lapsed", "expired"),
        "expired_without_renewal": expired_without,
        "base_annual_rent_cents": base,
        "rent_escalation_bp": escalation_bp,
        "escalation_years_elapsed": years,
        "current_annual_rent_cents": current,
        "escalation_uplift_cents": current - base,
        "final_annual_rent_cents": final,
        "final_escalation_uplift_cents": final - base,
        "next_escalation_on": next_escalation.isoformat() if next_escalation else None,
        "days_to_next_escalation": ((next_escalation - as_of).days if next_escalation else None),
        "next_annual_rent_cents": next_annual,
        "next_escalation_increase_cents": (
            next_annual - current if next_annual is not None else None
        ),
        "rent_cents_per_m2_milli": half_up_div(current * 1000, int(row["area_m2"])),
        "breach": bool(reasons),
        "breach_reasons": reasons,
    }
    item.update(buckets)
    item.update(_schedule_gap(row, payments, as_of))
    return item


def _rollup(items: list[Payload], key: str, peer: str) -> list[Payload]:
    """Per-site or per-landlord totals over the reported leases.

    Annual-rent and area totals count live (active/suspended) leases
    only: an expired lease's capped rent is history, not a current
    obligation, while its arrears still count in full.
    """
    groups: dict[str, Payload] = {}
    peers: dict[str, set[str]] = defaultdict(set)
    for item in items:
        name = str(item[key])
        peers[name].add(str(item[peer]))
        bucket = groups.setdefault(name, {key: name, **dict.fromkeys(_ROLLUP_FIELDS, 0)})
        bucket["lease_count"] += 1
        if item["status"] in _LIVE_STATUSES:
            bucket["live_lease_count"] += 1
            bucket["area_m2"] += int(item["area_m2"])
            bucket["base_annual_rent_cents"] += int(item["base_annual_rent_cents"])
            bucket["current_annual_rent_cents"] += int(item["current_annual_rent_cents"])
        bucket["arrears_cents"] += int(item["arrears_cents"])
        bucket["arrears_lease_count"] += int(int(item["arrears_cents"]) > 0)
        bucket["due_today_cents"] += int(item["due_today_cents"])
        bucket["upcoming_cents"] += int(item["upcoming_cents"])
        bucket["paid_cents"] += int(item["paid_cents"])
        bucket["waived_cents"] += int(item["waived_cents"])
        bucket["expired_without_renewal_count"] += int(bool(item["expired_without_renewal"]))
        bucket["notice_due_count"] += int(bool(item["notice_due"]))
        bucket["renewal_needed_count"] += int(bool(item["renewal_needed"]))
        bucket["expiring_within_count"] += int(bool(item["expires_within_horizon"]))
        bucket["schedule_gap_due_cents"] += int(item["schedule_gap_due_cents"])
        bucket["breach_count"] += int(bool(item["breach"]))
    return [{**groups[name], f"{peer}_count": len(peers[name])} for name in sorted(groups)]


def obligations_report(
    store: Store,
    *,
    as_of: str,
    site_code: str | None = None,
    landlord: str | None = None,
    within_days: int = 365,
) -> Payload:
    """Unified land-lease obligations as-of a date, read-only.

    Every active, suspended or expired lease (drafts are not yet
    obligations and terminated leases are closed) is priced for
    escalation, placed in its expiry/renewal window, checked for a
    successor lease covering the parcel, and bucketed for arrears,
    rent due on the day and upcoming rent; ungenerated schedule
    periods are surfaced beside the arrears they would hide. Two
    batched queries fetch every lease and every payment, however
    many leases report. A lease breaches when it has expired (or
    lapsed still active) with no successor, or when rent is in
    arrears; the CLI exits 1 when any lease breaches. Notice-window
    leases without a successor need a renewal decision but do not
    breach until they actually expire.
    """
    validity.require_within_days(within_days)
    day = parse_day(as_of, "as_of")
    site_filter = validate.optional_code(site_code, "site")
    landlord_filter = validate.name_filter("landlord", max_len=120)(landlord)
    horizon = validity.horizon_day(day, within_days)
    leases = store.fetch_all(
        "SELECT land_leases.*, sites.code AS site_code FROM land_leases"
        " JOIN sites ON sites.id = land_leases.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " ORDER BY land_leases.ends_on, land_leases.code",
        (site_filter, site_filter),
    )
    payments = store.fetch_all(
        "SELECT lease_payments.* FROM lease_payments"
        " JOIN land_leases ON land_leases.id = lease_payments.lease_id"
        " JOIN sites ON sites.id = land_leases.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " AND (? IS NULL OR land_leases.landlord = ?)"
        " ORDER BY lease_payments.due_on, lease_payments.code",
        (site_filter, site_filter, landlord_filter, landlord_filter),
    )
    by_lease: dict[int, list[Row]] = defaultdict(list)
    for payment in payments:
        by_lease[int(payment["lease_id"])].append(payment)
    items = [
        _obligation(row, leases, by_lease[int(row["id"])], day, horizon)
        for row in leases
        if row["status"] in _REPORT_STATUSES
        and (landlord_filter is None or row["landlord"] == landlord_filter)
    ]

    def severity(item: Payload) -> tuple[int, str, str]:
        if item["expired_without_renewal"]:
            rank = 0
        elif int(item["arrears_cents"]) > 0:
            rank = 1
        elif item["renewal_needed"]:
            rank = 2
        else:
            rank = 3
        return (rank, str(item["ends_on"]), str(item["lease"]))

    items.sort(key=severity)
    live = [item for item in items if item["status"] in _LIVE_STATUSES]
    escalations = [item for item in live if item["next_escalation_on"] is not None]
    next_escalation = (
        min(escalations, key=lambda item: (str(item["next_escalation_on"]), str(item["lease"])))
        if escalations
        else None
    )
    deadlines = [
        str(item["notice_deadline"])
        for item in live
        if not item["renewal_covered"] and str(item["notice_deadline"]) >= day.isoformat()
    ]
    expiries = [str(item["ends_on"]) for item in live if str(item["ends_on"]) >= day.isoformat()]
    phases: dict[str, int] = defaultdict(int)
    statuses: dict[str, int] = defaultdict(int)
    for item in items:
        phases[str(item["phase"])] += 1
        statuses[str(item["status"])] += 1
    return {
        "as_of": day.isoformat(),
        "site": site_filter,
        "landlord": landlord_filter,
        "within_days": within_days,
        "horizon_on": horizon.isoformat(),
        "lease_count": len(items),
        "live_lease_count": len(live),
        "phase_counts": dict(sorted(phases.items())),
        "status_counts": dict(sorted(statuses.items())),
        "area_m2": sum(int(item["area_m2"]) for item in live),
        "base_annual_rent_cents": sum(int(item["base_annual_rent_cents"]) for item in live),
        "current_annual_rent_cents": sum(int(item["current_annual_rent_cents"]) for item in live),
        "arrears_cents": sum(int(item["arrears_cents"]) for item in items),
        "arrears_lease_count": sum(int(int(item["arrears_cents"]) > 0) for item in items),
        "arrears_payments": sum(int(item["arrears_payments"]) for item in items),
        "due_today_cents": sum(int(item["due_today_cents"]) for item in items),
        "upcoming_cents": sum(int(item["upcoming_cents"]) for item in items),
        "paid_cents": sum(int(item["paid_cents"]) for item in items),
        "waived_cents": sum(int(item["waived_cents"]) for item in items),
        "expired_without_renewal_count": entity.count_flag(items, "expired_without_renewal"),
        "notice_due_count": entity.count_flag(items, "notice_due"),
        "renewal_needed_count": entity.count_flag(items, "renewal_needed"),
        "renewal_covered_count": entity.count_flag(items, "renewal_covered"),
        "expiring_within_count": entity.count_flag(items, "expires_within_horizon"),
        "schedule_gap_due_count": sum(int(item["schedule_gap_due_count"]) for item in items),
        "schedule_gap_due_cents": sum(int(item["schedule_gap_due_cents"]) for item in items),
        "breach_count": entity.count_flag(items, "breach"),
        "breach": any(bool(item["breach"]) for item in items),
        "earliest_notice_deadline": min(deadlines) if deadlines else None,
        "earliest_expiry_on": min(expiries) if expiries else None,
        "next_escalation": (
            {
                "lease": next_escalation["lease"],
                "on": next_escalation["next_escalation_on"],
                "increase_cents": next_escalation["next_escalation_increase_cents"],
                "next_annual_rent_cents": next_escalation["next_annual_rent_cents"],
            }
            if next_escalation
            else None
        ),
        "by_site": _rollup(items, "site", "landlord"),
        "by_landlord": _rollup(items, "landlord", "site"),
        "leases": items,
    }
