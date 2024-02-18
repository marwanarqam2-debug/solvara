"""Community solar bill credits: application to utility bills.

Split from ``cs_billing`` (generation periods and allocation) at the
credit seam: a credit is pending until its period settles, then
applies to the subscriber's bill in part or in full, never beyond
the remaining net credit and never before the period ends. A
pending credit may be voided second-person before settlement.
Re-exported from ``cs_billing``.
"""

from __future__ import annotations

from solvara import cs_billing, entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_stamp, now_utc, parse_day
from solvara.units import require_positive

CREDIT_STATUSES = ("pending", "settled", "partially_applied", "applied", "void")


_CREDIT_SELECT = (
    "SELECT cs_bill_credits.*, cs_periods.code AS period_code,"
    " cs_periods.period_start AS period_start, cs_periods.period_end AS period_end,"
    " cs_periods.garden_id AS garden_id, cs_gardens.code AS garden_code,"
    " cs_subscriptions.code AS subscription_code,"
    " cs_subscribers.code AS subscriber_code FROM cs_bill_credits"
    " JOIN cs_periods ON cs_periods.id = cs_bill_credits.period_id"
    " JOIN cs_gardens ON cs_gardens.id = cs_periods.garden_id"
    " JOIN cs_subscriptions ON cs_subscriptions.id = cs_bill_credits.subscription_id"
    " JOIN cs_subscribers ON cs_subscribers.id = cs_subscriptions.subscriber_id"
)
_CREDIT_SPEC: entity.Spec = (
    ("period", "period_code"),
    ("subscription", "subscription_code"),
    ("garden", "garden_code"),
    ("subscriber", "subscriber_code"),
    "period_start",
    "period_end",
    "shares",
    "allocated_wh",
    entity.kwh_field("allocated_kwh", "allocated_wh"),
    "credit_cents",
    entity.cents_field("credit_usd", "credit_cents"),
    "fee_cents",
    entity.cents_field("fee_usd", "fee_cents"),
    "net_cents",
    entity.cents_field("net_usd", "net_cents"),
    "applied_cents",
    "status",
    "applied_on",
    "created_at",
)


def present_credit(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _CREDIT_SPEC)
    presented["remaining_cents"] = max(int(row["net_cents"]) - int(row["applied_cents"]), 0)
    presented["amount_due_cents"] = (
        max(int(row["applied_cents"]) - int(row["net_cents"]), 0)
        if int(row["net_cents"]) < 0
        else 0
    )
    return presented


def credit_row(store: Store, period_code: str, subscription_code: str) -> Row:
    row = store.fetch_one(
        f"{_CREDIT_SELECT} WHERE cs_periods.code = ? AND cs_subscriptions.code = ?",
        (
            validate.require_code(period_code, "period"),
            validate.require_code(subscription_code, "subscription"),
        ),
    )
    return entity.require_row(
        row, "bill credit", f"{period_code}/{subscription_code}", "bill_credit_not_found"
    )


def get_credit(store: Store, period_code: str, subscription_code: str) -> Payload:
    return present_credit(store, credit_row(store, period_code, subscription_code))


list_credits = entity.lister(
    "list_credits",
    _CREDIT_SELECT,
    _CREDIT_SPEC,
    "cs_periods.period_start, cs_subscriptions.code",
    (
        ("garden_code", "cs_gardens.code", validate.optional_code),
        ("subscriber_code", "cs_subscribers.code", validate.optional_code),
        ("period_code", "cs_periods.code", validate.optional_code),
        ("subscription_code", "cs_subscriptions.code", validate.optional_code),
        ("status", "cs_bill_credits.status", validate.choice_filter(CREDIT_STATUSES, "status")),
    ),
)


def apply_credit(
    store: Store,
    actor: str,
    period_code: str,
    subscription_code: str,
    *,
    amount_cents: int,
    on: str | None = None,
) -> Payload:
    """Apply settled net credit to a utility bill, in part or in full."""
    require_positive(amount_cents, "amount")
    day = parse_day(on, "on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = credit_row(store, period_code, subscription_code)
        if row["status"] not in ("settled", "partially_applied"):
            raise errors.ConflictError(
                f"bill credit {period_code}/{subscription_code} is {row['status']};"
                " only settled credit applies to a bill",
                code="credit_not_settled",
            )
        if day < str(row["period_end"]):
            raise errors.ValidationError(
                f"applied_on {day} precedes period_end {row['period_end']}",
                code="applied_before_period_end",
            )
        remaining = int(row["net_cents"]) - int(row["applied_cents"])
        if amount_cents > remaining:
            raise errors.ConflictError(
                f"{amount_cents} cents exceeds remaining credit {remaining} cents"
                f" on {period_code}/{subscription_code}",
                code="credit_overapplied",
            )
        applied = int(row["applied_cents"]) + amount_cents
        status = "applied" if applied == int(row["net_cents"]) else "partially_applied"
        store.execute(
            "UPDATE cs_bill_credits SET applied_cents = ?, status = ?, applied_on = ?,"
            " updated_at = ? WHERE id = ?",
            (applied, status, day, now_stamp(), row["id"]),
        )
        store.audit(
            actor,
            "cscredit.apply",
            "cs_bill_credit",
            f"{period_code}/{subscription_code}",
            f"{amount_cents} cents applied",
        )
        return get_credit(store, period_code, subscription_code)


def void_credit(store: Store, actor: str, period_code: str, subscription_code: str) -> Payload:
    """Void a pending credit before settlement, second-person."""
    with store.transaction():
        row = credit_row(store, period_code, subscription_code)
        if row["status"] != "pending":
            raise errors.ConflictError(
                f"bill credit {period_code}/{subscription_code} is {row['status']};"
                " only pending credit voids",
                code="credit_not_pending",
            )
        period = cs_billing.period_row(store, period_code)
        entity.require_second_person(
            period["allocated_by"],
            actor,
            f"period {period_code} was allocated by {actor}; another hand must void its credit",
        )
        store.execute(
            "UPDATE cs_bill_credits SET status = 'void', updated_at = ? WHERE id = ?",
            (now_stamp(), row["id"]),
        )
        store.audit(
            actor,
            "cscredit.void",
            "cs_bill_credit",
            f"{period_code}/{subscription_code}",
            "pending credit voided",
        )
        return get_credit(store, period_code, subscription_code)
