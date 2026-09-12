"""Community solar subscriptions, waitlists, churn and transfer.

Split from ``cs_subscriptions`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``cs_subscriptions``, which
import surface.
"""

from __future__ import annotations  # noqa: I001

from solvara import community_solar as cs
from solvara import entity, errors, validate
from solvara.cs_waitlist import (
    WAITLIST_STATUSES as WAITLIST_STATUSES,
    WAITLIST_TRANSITIONS as WAITLIST_TRANSITIONS,
    accept_waitlist as accept_waitlist,
    add_waitlist as add_waitlist,
    get_waitlist as get_waitlist,
    list_waitlist as list_waitlist,
    present_waitlist as present_waitlist,
    set_waitlist_status as set_waitlist_status,
    waitlist_row as waitlist_row,
)
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import ratio_bp

SUBSCRIPTION_STATUSES = ("pending", "active", "suspended", "churned", "transferred", "cancelled")
SUBSCRIPTION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "pending": ("active", "cancelled"),
    "active": ("suspended", "churned"),
    "suspended": ("active", "churned"),
    "churned": (),
    "transferred": (),
    "cancelled": (),
}
_SUB_SELECT = (
    "SELECT cs_subscriptions.*, cs_gardens.code AS garden_code,"
    " cs_gardens.capacity_w AS garden_capacity_w,"
    " cs_subscribers.code AS subscriber_code, cs_subscribers.kind AS subscriber_kind"
    " FROM cs_subscriptions"
    " JOIN cs_gardens ON cs_gardens.id = cs_subscriptions.garden_id"
    " JOIN cs_subscribers ON cs_subscribers.id = cs_subscriptions.subscriber_id"
)
_SUB_SPEC: entity.Spec = (
    "code",
    ("garden", "garden_code"),
    ("subscriber", "subscriber_code"),
    "subscriber_kind",
    "shares",
    "share_unit_w",
    entity.bool_field("is_low_income"),
    "fee_cents_per_share_month",
    "credit_rate_micro_cents_per_kwh",
    entity.price_field("credit_rate_usd_per_kwh", "credit_rate_micro_cents_per_kwh"),
    "status",
    "starts_on",
    "ends_on",
    "activated_by",
    "activated_on",
    "ended_on",
    "end_reason",
    "transferred_from_code",
    "created_by",
    *entity.SPEC_TAIL,
)
subscription_row = entity.row_lookup(_SUB_SELECT, "cs_subscriptions", "subscription")


def present_subscription(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SUB_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS periods,"
            " COALESCE(SUM(allocated_wh), 0) AS allocated_wh,"
            " COALESCE(SUM(net_cents), 0) AS net_cents,"
            " COALESCE(SUM(applied_cents), 0) AS applied_cents"
            " FROM cs_bill_credits WHERE subscription_id = ? AND status != 'void'",
            (row["id"],),
        )
    )
    allocated_w = int(row["shares"]) * int(row["share_unit_w"])
    presented["allocated_w"] = allocated_w
    presented["allocated_kw"] = f"{allocated_w // 1000}.{allocated_w % 1000:03d}"
    presented["share_bp"] = ratio_bp(allocated_w, int(row["garden_capacity_w"]))
    presented["credit_periods"] = int(totals["periods"])
    presented["allocated_wh"] = int(totals["allocated_wh"])
    presented["net_credit_cents"] = int(totals["net_cents"])
    presented["applied_credit_cents"] = int(totals["applied_cents"])
    return presented


get_subscription = entity.derived_presenter(subscription_row, present_subscription)
list_subscriptions = entity.presenting_lister(
    "list_subscriptions",
    _SUB_SELECT,
    _SUB_SPEC,
    "cs_subscriptions.code",
    (
        ("garden_code", "cs_gardens.code", validate.optional_code),
        ("subscriber_code", "cs_subscribers.code", validate.optional_code),
        (
            "status",
            "cs_subscriptions.status",
            validate.choice_filter(SUBSCRIPTION_STATUSES, "status"),
        ),
    ),
    get_subscription,
)


def _require_verified_subscriber(store: Store, code: str) -> Row:
    subscriber = cs.subscriber_row(store, code)
    if subscriber["status"] != "verified":
        raise errors.ConflictError(
            f"subscriber {code} is {subscriber['status']}; enrolment needs a verified subscriber",
            code="subscriber_not_verified",
        )
    if subscriber["kind"] == "low_income" and not subscriber["income_verified"]:
        raise errors.ConflictError(
            f"low-income subscriber {code} has no verified income on record",
            code="income_not_verified",
        )
    return subscriber


def _check_share_cap(garden: Row, shares: int) -> None:
    if shares * 10_000 > cs.total_shares(garden) * int(garden["max_subscriber_bp"]):
        raise errors.ConflictError(
            f"{shares} shares exceed the per-subscriber cap of"
            f" {garden['max_subscriber_bp']} bp of {cs.total_shares(garden)} shares"
            f" in garden {garden['code']}",
            code="share_cap_exceeded",
        )


def _check_availability(
    store: Store, garden: Row, shares: int, *, low_income: bool, exclude_id: int = 0
) -> None:
    if exclude_id:
        unreserved = cs.total_shares(garden) - cs.reserved_shares(
            store, int(garden["id"]), exclude_id=exclude_id
        )
        if low_income:
            available = unreserved
        else:
            general = cs.total_shares(garden) - cs.carveout_shares(garden)
            general_free = general - cs.reserved_shares(
                store, int(garden["id"]), low_income=False, exclude_id=exclude_id
            )
            available = min(unreserved, general_free)
    else:
        available = cs.available_shares(store, garden, low_income=low_income)
    if shares > available:
        pool = "garden" if low_income else "non-carve-out pool"
        raise errors.ConflictError(
            f"{shares} shares requested but only {available} available in the {pool}"
            f" of garden {garden['code']}",
            code="insufficient_shares",
        )


def _check_no_live(store: Store, garden: Row, subscriber: Row) -> None:
    live = store.fetch_one(
        "SELECT code FROM cs_subscriptions WHERE garden_id = ? AND subscriber_id = ?"
        " AND status IN ('pending','active','suspended') ORDER BY code LIMIT 1",
        (garden["id"], subscriber["id"]),
    )
    if live is not None:
        raise errors.ConflictError(
            f"subscriber {subscriber['code']} already holds live subscription {live['code']}"
            f" in garden {garden['code']}",
            code="subscription_duplicate",
        )
