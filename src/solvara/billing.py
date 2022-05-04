"""Billing period invoicing, payment and overdue reporting.

Invoicing a period sums the fixed contract fee and the net cents of
finalized settlements for the contract's site whose settlement period
lies fully inside the billing period. A finalized settlement that only
partially overlaps, or a draft settlement overlapping the period, makes
the invoice partial: it is still issued, flagged, and reported with
exit status 1 by the CLI unless the operator explicitly accepts the
partial basis. Payments accumulate exactly; overpayment is refused.
"""

from __future__ import annotations

from datetime import date

from solvara.contracts import contract_row, period_row, present_period
from solvara.entity import require_status_change
from solvara.errors import ConflictError
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import format_instant, now_utc, parse_day
from solvara.units import require_positive


def invoice_period(store: Store, actor: str, code: str, *, accept_partial: bool = False) -> Payload:
    with store.transaction():
        period = period_row(store, code)
        if period["status"] != "open":
            raise ConflictError(
                f"billing period {code} is {period['status']} and cannot be invoiced",
                code="already_in_status",
            )
        contract = contract_row(store, str(period["contract_code"]))
        if contract["status"] == "draft":
            raise ConflictError(
                f"contract {contract['code']} is still draft; activate it before invoicing",
                code="contract_draft",
            )
        start_instant = f"{period['period_start']}T00:00:00Z"
        end_instant = f"{period['period_end']}T00:00:00Z"
        overlapping = store.fetch_all(
            "SELECT code, status, period_start, period_end, net_cents FROM settlements"
            " WHERE site_id = ? AND status != 'void'"
            " AND period_start < ? AND ? < period_end ORDER BY period_start",
            (period["site_id"], end_instant, start_instant),
        )
        included = [
            row
            for row in overlapping
            if row["status"] == "finalized"
            and str(row["period_start"]) >= start_instant
            and str(row["period_end"]) <= end_instant
        ]
        partial = len(included) != len(overlapping) or (
            not included and int(period["fixed_fee_cents"]) == 0
        )
        if partial and not accept_partial:
            raise ConflictError(
                f"billing period {code} has partial settlement coverage"
                f" ({len(included)} of {len(overlapping)} overlapping settlements"
                " finalized and contained); pass --accept-partial to invoice anyway",
                code="partial_billing",
            )
        settlement_cents = sum(int(row["net_cents"]) for row in included)
        amount_cents = int(period["fixed_fee_cents"]) + settlement_cents
        now = format_instant(now_utc())
        # A zero or credit amount needs no payment; close it immediately
        # rather than leaving an unpayable invoice open.
        status = "paid" if amount_cents <= 0 else "invoiced"
        store.execute(
            "UPDATE billing_periods SET status = ?, settlement_cents = ?,"
            " amount_cents = ?, partial = ?, invoiced_at = ?, invoiced_by = ?,"
            " paid_at = ?, updated_at = ? WHERE id = ?",
            (
                status,
                settlement_cents,
                amount_cents,
                1 if partial else 0,
                now,
                actor,
                now if status == "paid" else None,
                now,
                period["id"],
            ),
        )
        store.audit(
            actor,
            "billing.invoice",
            "billing_period",
            str(period["code"]),
            f"amount_cents={amount_cents} partial={partial}",
        )
        result = present_period(period_row(store, code))
        result["settlements"] = [str(row["code"]) for row in included]
        return result


def pay_period(store: Store, actor: str, code: str, *, amount_cents: int) -> Payload:
    require_positive(amount_cents, "amount")
    with store.transaction():
        period = period_row(store, code)
        if period["status"] != "invoiced":
            raise ConflictError(
                f"billing period {code} is {period['status']} and cannot be paid",
                code="already_in_status",
            )
        due_cents = int(period["amount_cents"]) - int(period["paid_cents"])
        if amount_cents > due_cents:
            raise ConflictError(
                f"payment {amount_cents} cents exceeds outstanding {due_cents} cents"
                f" for billing period {code}",
                code="overpayment",
            )
        paid_cents = int(period["paid_cents"]) + amount_cents
        settled = paid_cents == int(period["amount_cents"])
        now = format_instant(now_utc())
        store.execute(
            "UPDATE billing_periods SET paid_cents = ?, status = ?, paid_at = ?,"
            " updated_at = ? WHERE id = ?",
            (
                paid_cents,
                "paid" if settled else "invoiced",
                now if settled else None,
                now,
                period["id"],
            ),
        )
        store.audit(
            actor,
            "billing.pay",
            "billing_period",
            str(period["code"]),
            f"amount_cents={amount_cents} settled={settled}",
        )
        result = present_period(period_row(store, code))
        result["outstanding_cents"] = int(period["amount_cents"]) - paid_cents
        return result


def void_period(store: Store, actor: str, code: str) -> Payload:
    with store.transaction():
        period = period_row(store, code)
        require_status_change("billing period", code, str(period["status"]), "void")
        if period["status"] != "open":
            raise ConflictError(
                f"billing period {code} is {period['status']} and cannot be voided",
                code="already_in_status",
            )
        store.execute(
            "UPDATE billing_periods SET status = 'void', updated_at = ? WHERE id = ?",
            (format_instant(now_utc()), period["id"]),
        )
        store.audit(actor, "billing.void", "billing_period", str(period["code"]))
        return present_period(period_row(store, code))


def _invoiced_periods(store: Store, as_of: date) -> list[Payload]:
    """Invoiced periods with outstanding/days-overdue, oldest due first."""
    rows = store.fetch_all(
        "SELECT billing_periods.*, contracts.code AS contract_code,"
        " contracts.counterparty, sites.code AS site_code FROM billing_periods"
        " JOIN contracts ON contracts.id = billing_periods.contract_id"
        " JOIN sites ON sites.id = contracts.site_id"
        " WHERE billing_periods.status = 'invoiced'"
        " ORDER BY billing_periods.due_on, billing_periods.code",
    )
    periods: list[Payload] = []
    for row in rows:
        presented = present_period(row)
        presented["site"] = row["site_code"]
        presented["counterparty"] = row["counterparty"]
        presented["outstanding_cents"] = int(row["amount_cents"]) - int(row["paid_cents"])
        presented["days_overdue"] = max(0, (as_of - parse_day(str(row["due_on"]))).days)
        periods.append(presented)
    return periods


def overdue_periods(store: Store, *, as_of: date) -> Payload:
    """Invoiced periods past due at ``as_of``, oldest due first."""
    periods = [p for p in _invoiced_periods(store, as_of) if int(p["days_overdue"]) > 0]
    return {
        "as_of": as_of.isoformat(),
        "count": len(periods),
        "outstanding_cents": sum(int(p["outstanding_cents"]) for p in periods),
        "periods": periods,
    }


AGING_BUCKETS = ("current", "1_30", "31_60", "61_90", "over_90")


def _aging_bucket(days_overdue: int) -> str:
    if days_overdue == 0:
        return "current"
    if days_overdue <= 30:
        return "1_30"
    if days_overdue <= 60:
        return "31_60"
    if days_overdue <= 90:
        return "61_90"
    return "over_90"


def aging_report(store: Store, *, as_of: date) -> Payload:
    """Receivables aging: outstanding invoiced money by age bucket.

    Buckets are by days past due at ``as_of``; ``current`` is not yet
    due. Counterparty totals show who owes the money, oldest first.
    """
    periods = _invoiced_periods(store, as_of)
    buckets: dict[str, dict[str, int]] = {
        name: {"periods": 0, "outstanding_cents": 0} for name in AGING_BUCKETS
    }
    by_counterparty: dict[str, dict[str, int]] = {}
    for period in periods:
        bucket = buckets[_aging_bucket(int(period["days_overdue"]))]
        bucket["periods"] += 1
        bucket["outstanding_cents"] += int(period["outstanding_cents"])
        entry = by_counterparty.setdefault(
            str(period["counterparty"]),
            {"periods": 0, "outstanding_cents": 0, "max_days_overdue": 0},
        )
        entry["periods"] += 1
        entry["outstanding_cents"] += int(period["outstanding_cents"])
        entry["max_days_overdue"] = max(entry["max_days_overdue"], int(period["days_overdue"]))
    overdue = [p for p in periods if int(p["days_overdue"]) > 0]
    return {
        "as_of": as_of.isoformat(),
        "periods": len(periods),
        "outstanding_cents": sum(int(p["outstanding_cents"]) for p in periods),
        "overdue_cents": sum(int(p["outstanding_cents"]) for p in overdue),
        "buckets": [{"bucket": name, **buckets[name]} for name in AGING_BUCKETS],
        "by_counterparty": [
            {"counterparty": name, **values}
            for name, values in sorted(
                by_counterparty.items(), key=lambda item: -item[1]["max_days_overdue"]
            )
        ],
    }
