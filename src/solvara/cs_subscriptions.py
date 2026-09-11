"""Community solar subscriptions, waitlists, churn and transfer.

A subscription reserves whole shares from the moment it is pending,
so capacity and the low-income carve-out are never promised twice:
non-low-income reservations may not enter the carve-out pool, and no
subscriber may hold more than the garden concentration cap. Terms
(share unit, fee, credit rate) are snapshotted at enrolment.
Activation is second-person and rechecks that the garden is open,
the subscriber is verified and low-income income is verified.

Churn frees the shares with a dated reason; transfer moves an active
subscription to another verified subscriber in one transaction, the
old row ending ``transferred`` as the new one starts active on the
same terms. The waitlist is served low-income first, then by joining
date: an offer may not jump an earlier entry that would fit the
shares actually available to its class.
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
from solvara.store import Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import require_positive

from solvara.cs_subscriptions_records import (
    SUBSCRIPTION_STATUSES as SUBSCRIPTION_STATUSES,
    SUBSCRIPTION_TRANSITIONS as SUBSCRIPTION_TRANSITIONS,
    _SUB_SELECT as _SUB_SELECT,
    _SUB_SPEC as _SUB_SPEC,
    subscription_row as subscription_row,
    present_subscription as present_subscription,
    get_subscription as get_subscription,
    list_subscriptions as list_subscriptions,
    _require_verified_subscriber as _require_verified_subscriber,
    _check_share_cap as _check_share_cap,
    _check_availability as _check_availability,
    _check_no_live as _check_no_live,
)


def add_subscription(
    store: Store,
    actor: str,
    *,
    code: str,
    garden_code: str,
    subscriber_code: str,
    shares: int,
    starts_on: str,
    ends_on: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    require_positive(shares, "shares")
    start = parse_day(starts_on, "starts_on")
    end = parse_day(ends_on, "ends_on") if ends_on else None
    if end is not None and end <= start:
        raise errors.ValidationError("ends_on must be after starts_on", code="bad_period")
    note = validate.optional_text(note, "note")
    with store.transaction():
        garden = cs.require_open_garden(store, garden_code)
        subscriber = _require_verified_subscriber(store, subscriber_code)
        _check_share_cap(garden, shares)
        _check_no_live(store, garden, subscriber)
        _check_availability(store, garden, shares, low_income=subscriber["kind"] == "low_income")
        return entity.create_row(
            store,
            actor,
            table="cs_subscriptions",
            label="subscription",
            values={
                "code": code,
                "garden_id": garden["id"],
                "subscriber_id": subscriber["id"],
                "shares": shares,
                "share_unit_w": garden["share_unit_w"],
                "fee_cents_per_share_month": garden["fee_cents_per_share_month"],
                "credit_rate_micro_cents_per_kwh": garden["credit_rate_micro_cents_per_kwh"],
                "is_low_income": int(subscriber["kind"] == "low_income"),
                "status": "pending",
                "starts_on": start.isoformat(),
                "ends_on": end.isoformat() if end else None,
                "activated_by": None,
                "activated_on": None,
                "ended_on": None,
                "end_reason": "",
                "transferred_from_code": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="cssubscription.add",
            entity="cs_subscription",
            detail=f"{shares} shares in {garden_code} for {subscriber_code}",
            present_row=lambda s, c: get_subscription(s, c),
        )


def set_subscription_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    reason: str = "",
) -> Payload:
    """pending -> active (second person) / cancelled; churn is dated."""
    target = validate.require_choice(status, SUBSCRIPTION_STATUSES, "status")
    day = day_or_today(on, "on")
    reason = validate.optional_text(reason, "reason")
    with store.transaction():
        row = subscription_row(store, code)
        entity.check_transition(
            "subscription", code, str(row["status"]), target, SUBSCRIPTION_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "active" and row["status"] == "pending":
            entity.second_person(
                row, "created_by", actor, "subscription", code, "enrolled", "activate it"
            )
            cs.require_open_garden(store, str(row["garden_code"]))
            _require_verified_subscriber(store, str(row["subscriber_code"]))
            if day < str(row["starts_on"]):
                raise errors.ValidationError(
                    f"activated_on {day} precedes starts_on {row['starts_on']}",
                    code="activated_before_start",
                )
            extra = {"activated_by": actor, "activated_on": day}
        if target in ("churned", "cancelled"):
            if not reason:
                raise errors.ValidationError(
                    f"a reason is required to move a subscription to {target}",
                    code="reason_required",
                )
            if day < str(row["starts_on"]):
                raise errors.ValidationError(
                    f"ended_on {day} precedes starts_on {row['starts_on']}",
                    code="ended_before_start",
                )
            if target == "churned" and row["ends_on"] and day > str(row["ends_on"]):
                raise errors.ConflictError(
                    f"subscription {code} term ended {row['ends_on']}; churn on {day}"
                    " is after the term",
                    code="churn_after_term",
                )
            extra = {"ended_on": day, "end_reason": reason}
        entity.apply_status_change(
            store,
            actor,
            table="cs_subscriptions",
            label="subscription",
            row=row,
            target=target,
            transitions=SUBSCRIPTION_TRANSITIONS,
            audit_action="cssubscription.status",
            entity="cs_subscription",
            extra=extra,
            audit_detail=reason or None,
        )
        return get_subscription(store, code)


def transfer_subscription(
    store: Store,
    actor: str,
    code: str,
    *,
    new_code: str,
    to_subscriber_code: str,
    on: str | None = None,
    reason: str = "",
) -> Payload:
    """Move an active subscription to another verified subscriber."""
    new_code = validate.require_code(new_code, "new_code")
    day = day_or_today(on, "on")
    reason = validate.optional_text(reason, "reason") or f"transferred to {to_subscriber_code}"
    with store.transaction():
        row = subscription_row(store, code)
        if row["status"] != "active":
            raise errors.ConflictError(
                f"subscription {code} is {row['status']}; only an active subscription transfers",
                code="subscription_not_active",
            )
        entity.second_person(
            row, "created_by", actor, "subscription", code, "enrolled", "transfer it"
        )
        if day < str(row["starts_on"]) or (row["ends_on"] and day >= str(row["ends_on"])):
            raise errors.ValidationError(
                f"transfer on {day} is outside the subscription term", code="transfer_outside_term"
            )
        garden = cs.require_open_garden(store, str(row["garden_code"]))
        recipient = _require_verified_subscriber(store, to_subscriber_code)
        _check_no_live(store, garden, recipient)
        _check_availability(
            store,
            garden,
            int(row["shares"]),
            low_income=recipient["kind"] == "low_income",
            exclude_id=int(row["id"]),
        )
        entity.apply_status_change(
            store,
            actor,
            table="cs_subscriptions",
            label="subscription",
            row=row,
            target="transferred",
            transitions={**SUBSCRIPTION_TRANSITIONS, "active": ("transferred",)},
            audit_action="cssubscription.transfer_out",
            entity="cs_subscription",
            extra={"ended_on": day, "end_reason": reason},
            audit_detail=reason,
        )
        return entity.create_row(
            store,
            actor,
            table="cs_subscriptions",
            label="subscription",
            values={
                "code": new_code,
                "garden_id": row["garden_id"],
                "subscriber_id": recipient["id"],
                "shares": row["shares"],
                "share_unit_w": row["share_unit_w"],
                "fee_cents_per_share_month": row["fee_cents_per_share_month"],
                "credit_rate_micro_cents_per_kwh": row["credit_rate_micro_cents_per_kwh"],
                "is_low_income": int(recipient["kind"] == "low_income"),
                "status": "active",
                "starts_on": day,
                "ends_on": row["ends_on"],
                "activated_by": actor,
                "activated_on": day,
                "ended_on": None,
                "end_reason": "",
                "transferred_from_code": code,
                "created_by": actor,
                "note": "",
            },
            audit_action="cssubscription.transfer_in",
            entity="cs_subscription",
            detail=f"{row['shares']} shares in {row['garden_code']} from {code}",
            present_row=lambda s, c: get_subscription(s, c),
        )


# Waitlist register, split into cs_waitlist.py; re-exported so callers
# keep the single ``cs_subscriptions`` import surface they already use.

__all__ = [
    "WAITLIST_STATUSES",
    "WAITLIST_TRANSITIONS",
    "accept_waitlist",
    "add_waitlist",
    "get_waitlist",
    "list_waitlist",
    "present_waitlist",
    "set_waitlist_status",
    "waitlist_row",
]
