"""Community solar waitlist: queue, offers and acceptance.

Split from ``cs_subscriptions`` at the waitlist seam. The queue is
served low-income first, then by joining date: an offer may not jump
an earlier entry that would fit the shares actually available to its
class, and shares already offered to others are held back from the
available pool. Accepting an unexpired offer creates the pending
subscription in the same transaction. Re-exported from
``cs_subscriptions``.
"""

from __future__ import annotations

from solvara import community_solar as cs
from solvara import cs_subscriptions, entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import require_positive

WAITLIST_STATUSES = ("waiting", "offered", "accepted", "declined", "expired", "withdrawn")
WAITLIST_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "waiting": ("offered", "withdrawn"),
    "offered": ("accepted", "declined", "expired", "withdrawn"),
    "accepted": (),
    "declined": (),
    "expired": (),
    "withdrawn": (),
}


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
        subscriber = cs_subscriptions._require_verified_subscriber(store, subscriber_code)
        cs_subscriptions._check_share_cap(garden, requested_shares)
        cs_subscriptions._check_no_live(store, garden, subscriber)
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
        subscription = cs_subscriptions.add_subscription(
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
