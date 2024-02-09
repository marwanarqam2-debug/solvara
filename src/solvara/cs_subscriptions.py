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

from __future__ import annotations

from solvara import community_solar as cs
from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import ratio_bp, require_positive

SUBSCRIPTION_STATUSES = ("pending", "active", "suspended", "churned", "transferred", "cancelled")
SUBSCRIPTION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "pending": ("active", "cancelled"),
    "active": ("suspended", "churned"),
    "suspended": ("active", "churned"),
    "churned": (),
    "transferred": (),
    "cancelled": (),
}
WAITLIST_STATUSES = ("waiting", "offered", "accepted", "declined", "expired", "withdrawn")
WAITLIST_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "waiting": ("offered", "withdrawn"),
    "offered": ("accepted", "declined", "expired", "withdrawn"),
    "accepted": (),
    "declined": (),
    "expired": (),
    "withdrawn": (),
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

_WAIT_SELECT = (
    "SELECT cs_waitlist.*, cs_gardens.code AS garden_code,"
    " cs_subscribers.code AS subscriber_code, cs_subscribers.kind AS subscriber_kind"
    " FROM cs_waitlist"
    " JOIN cs_gardens ON cs_gardens.id = cs_waitlist.garden_id"
    " JOIN cs_subscribers ON cs_subscribers.id = cs_waitlist.subscriber_id"
)
_WAIT_SPEC: entity.Spec = (
    "code",
    ("garden", "garden_code"),
    ("subscriber", "subscriber_code"),
    "subscriber_kind",
    "requested_shares",
    "joined_on",
    "status",
    "offered_on",
    "offer_expires_on",
    "decided_on",
    "subscription_code",
    "created_by",
    *entity.SPEC_TAIL,
)
waitlist_row = entity.row_lookup(_WAIT_SELECT, "cs_waitlist", "waitlist entry")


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
    day = parse_day(on, "on").isoformat() if on else now_utc().date().isoformat()
    reason = validate.optional_text(reason, "reason")
    with store.transaction():
        row = subscription_row(store, code)
        entity.check_transition(
            "subscription", code, str(row["status"]), target, SUBSCRIPTION_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "active" and row["status"] == "pending":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"subscription {code} was enrolled by {actor}; a second person must activate it",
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
    day = parse_day(on, "on").isoformat() if on else now_utc().date().isoformat()
    reason = validate.optional_text(reason, "reason") or f"transferred to {to_subscriber_code}"
    with store.transaction():
        row = subscription_row(store, code)
        if row["status"] != "active":
            raise errors.ConflictError(
                f"subscription {code} is {row['status']}; only an active subscription transfers",
                code="subscription_not_active",
            )
        entity.require_second_person(
            row["created_by"],
            actor,
            f"subscription {code} was enrolled by {actor}; a second person must transfer it",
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


def present_waitlist(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _WAIT_SPEC)
    presented["is_low_income"] = row["subscriber_kind"] == "low_income"
    return presented


get_waitlist = entity.derived_presenter(waitlist_row, present_waitlist)
list_waitlist = entity.presenting_lister(
    "list_waitlist",
    _WAIT_SELECT,
    _WAIT_SPEC,
    "CASE WHEN cs_subscribers.kind = 'low_income' THEN 0 ELSE 1 END,"
    " cs_waitlist.joined_on, cs_waitlist.code",
    (
        ("garden_code", "cs_gardens.code", validate.optional_code),
        ("subscriber_code", "cs_subscribers.code", validate.optional_code),
        ("status", "cs_waitlist.status", validate.choice_filter(WAITLIST_STATUSES, "status")),
    ),
    get_waitlist,
)


def add_waitlist(
    store: Store,
    actor: str,
    *,
    code: str,
    garden_code: str,
    subscriber_code: str,
    requested_shares: int,
    joined_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    require_positive(requested_shares, "requested_shares")
    joined = parse_day(joined_on, "joined_on")
    note = validate.optional_text(note, "note")
    with store.transaction():
        garden = cs.require_open_garden(store, garden_code)
        subscriber = _require_verified_subscriber(store, subscriber_code)
        _check_share_cap(garden, requested_shares)
        _check_no_live(store, garden, subscriber)
        live = store.fetch_one(
            "SELECT code FROM cs_waitlist WHERE garden_id = ? AND subscriber_id = ?"
            " AND status IN ('waiting','offered') ORDER BY code LIMIT 1",
            (garden["id"], subscriber["id"]),
        )
        if live is not None:
            raise errors.ConflictError(
                f"subscriber {subscriber_code} already waits as {live['code']}"
                f" in garden {garden_code}",
                code="waitlist_duplicate",
            )
        return entity.create_row(
            store,
            actor,
            table="cs_waitlist",
            label="waitlist entry",
            values={
                "code": code,
                "garden_id": garden["id"],
                "subscriber_id": subscriber["id"],
                "requested_shares": requested_shares,
                "joined_on": joined.isoformat(),
                "status": "waiting",
                "offered_on": None,
                "offer_expires_on": None,
                "decided_on": None,
                "subscription_code": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="cswaitlist.add",
            entity="cs_waitlist",
            detail=f"{requested_shares} shares in {garden_code} for {subscriber_code}",
            present_row=lambda s, c: get_waitlist(s, c),
        )


def _offered_shares(store: Store, garden_id: int, exclude_id: int) -> int:
    row = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(requested_shares), 0) AS shares FROM cs_waitlist"
            " WHERE garden_id = ? AND status = 'offered' AND id != ?",
            (garden_id, exclude_id),
        )
    )
    return int(row["shares"])


def _priority(row: Row) -> tuple[int, str, str]:
    return (
        0 if row["subscriber_kind"] == "low_income" else 1,
        str(row["joined_on"]),
        str(row["code"]),
    )


def set_waitlist_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    offer_expires_on: str | None = None,
) -> Payload:
    """waiting -> offered (queue order) / withdrawn; offered -> declined/expired."""
    target = validate.require_choice(status, WAITLIST_STATUSES, "status")
    if target == "accepted":
        raise errors.ValidationError(
            "accept an offer with the accept command so a subscription is created",
            code="use_accept_command",
        )
    day = parse_day(on, "on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = waitlist_row(store, code)
        entity.check_transition(
            "waitlist entry", code, str(row["status"]), target, WAITLIST_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "offered":
            if not offer_expires_on:
                raise errors.ValidationError(
                    "an offer needs an expiry date (--offer-expires-on)",
                    code="offer_expiry_required",
                )
            expires = parse_day(offer_expires_on, "offer_expires_on").isoformat()
            if expires <= day:
                raise errors.ValidationError(
                    "offer_expires_on must be after the offer date", code="bad_period"
                )
            if day < str(row["joined_on"]):
                raise errors.ValidationError(
                    f"offered_on {day} precedes joined_on {row['joined_on']}",
                    code="offered_before_joined",
                )
            garden = cs.require_open_garden(store, str(row["garden_code"]))
            offered = _offered_shares(store, int(garden["id"]), int(row["id"]))
            mine = (
                cs.available_shares(
                    store, garden, low_income=row["subscriber_kind"] == "low_income"
                )
                - offered
            )
            if int(row["requested_shares"]) > mine:
                raise errors.ConflictError(
                    f"only {max(mine, 0)} shares can be offered in garden"
                    f" {row['garden_code']}; entry {code} requests {row['requested_shares']}",
                    code="insufficient_shares",
                )
            waiting = store.fetch_all(
                f"{_WAIT_SELECT} WHERE cs_waitlist.garden_id = ?"
                " AND cs_waitlist.status = 'waiting' AND cs_waitlist.id != ?",
                (garden["id"], row["id"]),
            )
            for earlier in sorted(waiting, key=_priority):
                if _priority(earlier) >= _priority(row):
                    continue
                theirs = (
                    cs.available_shares(
                        store, garden, low_income=earlier["subscriber_kind"] == "low_income"
                    )
                    - offered
                )
                if int(earlier["requested_shares"]) <= theirs:
                    raise errors.ConflictError(
                        f"waitlist entry {earlier['code']} is ahead of {code} and fits"
                        " the available shares",
                        code="waitlist_queue",
                    )
            extra = {"offered_on": day, "offer_expires_on": expires}
        if target in ("declined", "expired", "withdrawn"):
            if day < str(row["joined_on"]):
                raise errors.ValidationError(
                    f"decided_on {day} precedes joined_on {row['joined_on']}",
                    code="decided_before_joined",
                )
            extra = {"decided_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="cs_waitlist",
            label="waitlist entry",
            row=row,
            target=target,
            transitions=WAITLIST_TRANSITIONS,
            audit_action="cswaitlist.status",
            entity="cs_waitlist",
            extra=extra,
        )
        return get_waitlist(store, code)


def accept_waitlist(
    store: Store,
    actor: str,
    code: str,
    *,
    subscription_code: str,
    starts_on: str,
    on: str | None = None,
) -> Payload:
    """Accept an unexpired offer, creating the pending subscription."""
    day = parse_day(on, "on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = waitlist_row(store, code)
        if row["status"] != "offered":
            raise errors.ConflictError(
                f"waitlist entry {code} is {row['status']}; only an offered entry accepts",
                code="waitlist_not_offered",
            )
        if day > str(row["offer_expires_on"]):
            raise errors.ConflictError(
                f"offer {code} expired on {row['offer_expires_on']}", code="offer_expired"
            )
        subscription = add_subscription(
            store,
            actor,
            code=subscription_code,
            garden_code=str(row["garden_code"]),
            subscriber_code=str(row["subscriber_code"]),
            shares=int(row["requested_shares"]),
            starts_on=starts_on,
        )
        entity.apply_status_change(
            store,
            actor,
            table="cs_waitlist",
            label="waitlist entry",
            row=row,
            target="accepted",
            transitions=WAITLIST_TRANSITIONS,
            audit_action="cswaitlist.accept",
            entity="cs_waitlist",
            extra={"decided_on": day, "subscription_code": subscription_code},
        )
        return subscription
