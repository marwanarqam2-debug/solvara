"""Rent payments generated from land leases, and rent reporting.

Payments are created by ``leases.generate_payments`` from the lease
schedule; this module records money against them. Partial payments
accumulate until the period is settled, overpayment is refused
rather than carried forward silently, and a waived balance needs a
reason from someone other than whoever generated the schedule.
Overdue is a derived state as-of a date, never stored.
and notice-deadline reporting also lives here, beside the money.
"""

from __future__ import annotations

from datetime import date

from solvara import entity, validate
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
