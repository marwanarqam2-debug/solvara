"""Rent payments generated from land leases, and rent reporting.

Payments are created by ``leases.generate_payments`` from the lease
schedule; this module records money against them. Partial payments
accumulate until the period is settled, overpayment is refused
rather than carried forward silently, and a waived balance needs a
reason from someone other than whoever generated the schedule.
Overdue is a derived state as-of a date, never stored. Lease expiry
and notice-deadline reporting also lives here, beside the money.
"""

from __future__ import annotations

from datetime import date

from solvara import entity, validate, validity
from solvara.errors import ConflictError, ValidationError
from solvara.leases import lease_row, payment_row, rent_schedule
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc, parse_day
from solvara.units import format_cents, require_positive


def _present_payment(row: Row, as_of: date) -> Payload:
    outstanding = (
        int(row["amount_cents"]) - int(row["paid_cents"]) - int(row["waived_cents"])
        if row["status"] == "scheduled"
        else 0
    )
    derived = str(row["status"])
    if derived == "scheduled" and outstanding > 0 and parse_day(str(row["due_on"])) < as_of:
        derived = "overdue"
    return {
        "code": row["code"],
        "lease": row["lease_code"],
        "site": row["site_code"],
        "landlord": row["landlord"],
        "period_start": row["period_start"],
        "period_end": row["period_end"],
        "due_on": row["due_on"],
        "amount_cents": row["amount_cents"],
        "amount_usd": format_cents(int(row["amount_cents"])),
        "paid_cents": row["paid_cents"],
        "waived_cents": row["waived_cents"],
        "outstanding_cents": outstanding,
        "status": derived,
        "stored_status": row["status"],
        "paid_on": row["paid_on"],
        "reference": row["reference"],
        "waive_reason": row["waive_reason"],
        "generated_by": row["generated_by"],
        "days_overdue": max(0, (as_of - parse_day(str(row["due_on"]))).days)
        if derived == "overdue"
        else 0,
    }


def generate_payments(
    store: Store, actor: str, lease_code: str, *, prefix: str | None = None
) -> Payload:
    """Create missing rent payments for an active lease; idempotent."""
    code_prefix = validate.require_code(prefix, "prefix") if prefix else None
    stamp = format_instant(now_utc())
    with store.transaction():
        lease = lease_row(store, lease_code)
        if lease["status"] not in ("active", "suspended"):
            raise ConflictError(
                f"lease {lease_code} is {lease['status']}; rent is generated"
                " only for active or suspended leases",
                code="lease_not_active",
            )
        created: list[str] = []
        existing = 0
        for item in rent_schedule(lease):
            found = store.fetch_one(
                "SELECT code FROM lease_payments WHERE lease_id = ? AND due_on = ?",
                (lease["id"], item["due_on"]),
            )
            if found is not None:
                existing += 1
                continue
            payment_code = (
                f"{code_prefix or lease['code']}-{str(item['due_on'])[2:].replace('-', '')}"
            )
            if len(payment_code) > 32:
                raise ValidationError(
                    f"generated payment code {payment_code} exceeds 32"
                    " characters; supply a shorter --prefix",
                    code="bad_code",
                )
            entity.require_unique_code(store, "lease_payments", payment_code, "lease payment")
            amount = int(item["amount_cents"])
            store.execute(
                "INSERT INTO lease_payments(code, lease_id, period_start,"
                " period_end, due_on, amount_cents, status, paid_on,"
                " generated_by, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    payment_code,
                    lease["id"],
                    item["period_start"],
                    item["period_end"],
                    item["due_on"],
                    amount,
                    "paid" if amount == 0 else "scheduled",
                    item["due_on"] if amount == 0 else None,
                    actor,
                    stamp,
                    stamp,
                ),
            )
            created.append(payment_code)
        if created:
            store.audit(
                actor,
                "lease.schedule",
                "land_lease",
                str(lease["code"]),
                f"{len(created)} rent payments",
            )
        return {
            "lease": lease["code"],
            "created": created,
            "created_count": len(created),
            "existing_count": existing,
            "payments": list_payments(
                store, as_of=str(lease["starts_on"]), lease_code=str(lease["code"])
            ),
        }


def list_payments(
    store: Store,
    *,
    as_of: str,
    lease_code: str | None = None,
    site_code: str | None = None,
    status: str | None = None,
) -> list[Payload]:
    day = parse_day(as_of, "as_of")
    lease_filter = validate.optional_code(lease_code, "lease")
    site_filter = validate.optional_code(site_code, "site")
    status_filter = validate.optional_choice(
        status, ("scheduled", "paid", "waived", "overdue"), "status"
    )
    stored = None if status_filter in (None, "overdue") else status_filter
    rows = store.fetch_all(
        "SELECT lease_payments.*, land_leases.code AS lease_code,"
        " land_leases.landlord AS landlord, sites.code AS site_code"
        " FROM lease_payments"
        " JOIN land_leases ON land_leases.id = lease_payments.lease_id"
        " JOIN sites ON sites.id = land_leases.site_id"
        " WHERE (? IS NULL OR land_leases.code = ?)"
        " AND (? IS NULL OR sites.code = ?)"
        " AND (? IS NULL OR lease_payments.status = ?)"
        " ORDER BY lease_payments.due_on, lease_payments.code",
        (lease_filter, lease_filter, site_filter, site_filter, stored, stored),
    )
    presented = [_present_payment(row, day) for row in rows]
    if status_filter == "overdue":
        presented = [item for item in presented if item["status"] == "overdue"]
    elif status_filter == "scheduled":
        presented = [item for item in presented if item["status"] == "scheduled"]
    return presented


def get_payment(store: Store, code: str, *, as_of: str) -> Payload:
    return _present_payment(payment_row(store, code), parse_day(as_of, "as_of"))


def pay_payment(
    store: Store,
    actor: str,
    code: str,
    *,
    amount_cents: int,
    on: str,
    reference: str = "",
) -> Payload:
    """Record money against a scheduled rent payment; partials add up."""
    require_positive(amount_cents, "amount")
    paid_on = parse_day(on, "on")
    reference = validate.optional_text(reference, "reference", max_len=120)
    with store.transaction():
        row = payment_row(store, code)
        if row["status"] != "scheduled":
            raise ConflictError(
                f"rent payment {code} is {row['status']} and takes no money",
                code="payment_closed",
            )
        outstanding = int(row["amount_cents"]) - int(row["paid_cents"])
        if amount_cents > outstanding:
            raise ConflictError(
                f"payment of {amount_cents} cents exceeds the {outstanding}"
                f" cents outstanding on {code}",
                code="overpayment",
            )
        settled = amount_cents == outstanding
        references = [part for part in (str(row["reference"]), reference) if part]
        store.execute(
            "UPDATE lease_payments SET paid_cents = paid_cents + ?,"
            " status = ?, paid_on = ?, reference = ?, updated_at = ? WHERE id = ?",
            (
                amount_cents,
                "paid" if settled else "scheduled",
                paid_on.isoformat(),
                "; ".join(references),
                format_instant(now_utc()),
                row["id"],
            ),
        )
        store.audit(
            actor,
            "lease.pay",
            "lease_payment",
            code,
            f"{amount_cents} cents on {paid_on}" + (f" ref {reference}" if reference else ""),
        )
        return _present_payment(payment_row(store, code), paid_on)


def waive_payment(store: Store, actor: str, code: str, *, reason: str) -> Payload:
    """Forgive the outstanding balance; a second person, with a reason."""
    reason = validate.require_name(reason, "reason", max_len=500)
    with store.transaction():
        row = payment_row(store, code)
        if row["status"] != "scheduled":
            raise ConflictError(
                f"rent payment {code} is {row['status']} and cannot be waived",
                code="payment_closed",
            )
        if actor == row["generated_by"]:
            raise ConflictError(
                "whoever generated the rent schedule cannot waive its payments",
                code="segregation_of_duties",
            )
        forgiven = int(row["amount_cents"]) - int(row["paid_cents"])
        store.execute(
            "UPDATE lease_payments SET status = 'waived', waived_cents = ?,"
            " waive_reason = ?, updated_at = ? WHERE id = ?",
            (forgiven, reason, format_instant(now_utc()), row["id"]),
        )
        store.audit(actor, "lease.waive", "lease_payment", code, f"{forgiven} cents: {reason}")
        return _present_payment(payment_row(store, code), parse_day(str(row["due_on"])))


def rent_report(store: Store, *, as_of: str, site_code: str | None = None) -> Payload:
    """Rent due, overdue and upcoming as-of a date, totalled by site."""
    day = parse_day(as_of, "as_of")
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
        if parse_day(str(item["due_on"])) > day:
            bucket["upcoming_cents"] = int(bucket["upcoming_cents"]) + amount
        else:
            bucket["due_cents"] = int(bucket["due_cents"]) + amount
            if item["status"] == "overdue":
                bucket["overdue_cents"] = int(bucket["overdue_cents"]) + amount
                bucket["overdue_payments"] = int(bucket["overdue_payments"]) + 1
    overdue_items = [item for item in open_payments if item["status"] == "overdue"]
    return {
        "as_of": day.isoformat(),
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
    day = parse_day(as_of, "as_of")
    horizon = day.fromordinal(day.toordinal() + within_days)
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
                "days_to_end": (end - day).days,
                "notice_due": deadline <= day < end,
                "lapsed": end <= day,
                "renewal_option": bool(row["renewal_option"]),
                "current_annual_rent_cents": validity.escalated_annual_cents(
                    int(row["annual_rent_cents"]),
                    int(row["rent_escalation_bp"]),
                    validity.completed_years(parse_day(str(row["starts_on"])), min(day, end)),
                ),
            }
        )
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "count": len(items),
        "notice_due_count": sum(1 for item in items if item["notice_due"]),
        "lapsed_count": sum(1 for item in items if item["lapsed"]),
        "leases": items,
    }
