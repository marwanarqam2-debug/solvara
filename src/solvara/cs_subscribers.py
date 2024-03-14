"""Community solar subscribers: registration and verification.

Split from ``community_solar`` at the subscriber seam; re-exported
there so existing callers keep one import surface. A subscriber
registers pending and is verified second-person; a low-income
subscriber additionally needs verified income before a subscription
can activate, so carve-out shares cannot be claimed on an unchecked
assertion.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today

SUBSCRIBER_KINDS = ("residential", "commercial", "low_income", "nonprofit", "municipal")
SUBSCRIBER_STATUSES = ("pending", "verified", "suspended", "closed")
SUBSCRIBER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "pending": ("verified", "closed"),
    "verified": ("suspended", "closed"),
    "suspended": ("verified", "closed"),
    "closed": (),
}

_SUBSCRIBER_SELECT = "SELECT * FROM cs_subscribers"
_SUBSCRIBER_SPEC: entity.Spec = (
    "code",
    "name",
    "kind",
    "utility_account",
    "email",
    "service_address",
    entity.bool_field("income_verified"),
    "status",
    "verified_by",
    "verified_on",
    "created_by",
    *entity.SPEC_TAIL,
)
subscriber_row = entity.row_lookup(_SUBSCRIBER_SELECT, "cs_subscribers", "subscriber")


def present_subscriber(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SUBSCRIBER_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM cs_subscriptions WHERE subscriber_id = ?"
            "   AND status IN ('pending','active','suspended')) AS live,"
            " (SELECT COALESCE(SUM(shares), 0) FROM cs_subscriptions"
            "   WHERE subscriber_id = ? AND status = 'active') AS active_shares,"
            " (SELECT COUNT(*) FROM cs_waitlist WHERE subscriber_id = ?"
            "   AND status IN ('waiting','offered')) AS waitlisted,"
            " (SELECT COALESCE(SUM(applied_cents), 0) FROM cs_bill_credits"
            "   JOIN cs_subscriptions"
            "   ON cs_subscriptions.id = cs_bill_credits.subscription_id"
            "   WHERE cs_subscriptions.subscriber_id = ?) AS applied_cents",
            (row["id"],) * 4,
        )
    )
    presented["live_subscriptions"] = int(totals["live"])
    presented["active_shares"] = int(totals["active_shares"])
    presented["waitlisted"] = int(totals["waitlisted"])
    presented["applied_credit_cents"] = int(totals["applied_cents"])
    return presented


get_subscriber = entity.derived_presenter(subscriber_row, present_subscriber)
list_subscribers = entity.presenting_lister(
    "list_subscribers",
    _SUBSCRIBER_SELECT,
    _SUBSCRIBER_SPEC,
    "cs_subscribers.code",
    (
        ("status", "cs_subscribers.status", validate.choice_filter(SUBSCRIBER_STATUSES, "status")),
        ("kind", "cs_subscribers.kind", validate.choice_filter(SUBSCRIBER_KINDS, "kind")),
    ),
    get_subscriber,
)


def add_subscriber(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str,
    utility_account: str,
    email: str,
    service_address: str,
    income_verified: bool = False,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    kind = validate.require_choice(kind, SUBSCRIBER_KINDS, "kind")
    utility_account = validate.require_name(utility_account, "utility_account", max_len=40)
    email = validate.require_name(email, "email", max_len=160)
    local, _, domain = email.partition("@")
    if not local or "." not in domain or " " in email or email.count("@") != 1:
        raise errors.ValidationError(f"email is not usable: {email!r}", code="bad_email")
    service_address = validate.require_name(service_address, "service_address")
    if income_verified and kind != "low_income":
        raise errors.ValidationError(
            "only a low-income subscriber carries income verification",
            code="income_verification_kind",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        clash = store.fetch_one(
            "SELECT code FROM cs_subscribers WHERE utility_account = ?", (utility_account,)
        )
        if clash is not None:
            raise errors.ConflictError(
                f"utility account {utility_account} already belongs to subscriber {clash['code']}",
                code="utility_account_duplicate",
            )
        return entity.create_row(
            store,
            actor,
            table="cs_subscribers",
            label="subscriber",
            values={
                "code": code,
                "name": name,
                "kind": kind,
                "utility_account": utility_account,
                "email": email,
                "service_address": service_address,
                "income_verified": int(income_verified),
                "status": "pending",
                "verified_by": None,
                "verified_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="cssubscriber.add",
            entity="cs_subscriber",
            detail=f"{kind} subscriber {name}",
            present_row=lambda s, c: get_subscriber(s, c),
        )


def set_subscriber_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    income_verified: bool = False,
) -> Payload:
    """pending -> verified (second person) / suspended / closed."""
    target = validate.require_choice(status, SUBSCRIBER_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = subscriber_row(store, code)
        entity.check_transition(
            "subscriber", code, str(row["status"]), target, SUBSCRIBER_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row, "created_by", actor, "subscriber", code, "registered", "verify them"
            )
            if income_verified and row["kind"] != "low_income":
                raise errors.ValidationError(
                    "only a low-income subscriber carries income verification",
                    code="income_verification_kind",
                )
            extra = {"verified_by": actor, "verified_on": day}
            if income_verified:
                extra["income_verified"] = 1
        if target == "closed":
            live = store.fetch_one(
                "SELECT code FROM cs_subscriptions WHERE subscriber_id = ?"
                " AND status IN ('pending','active','suspended') ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if live is not None:
                raise errors.ConflictError(
                    f"subscriber {code} still has live subscription {live['code']}",
                    code="subscriber_subscriptions_live",
                )
        entity.apply_status_change(
            store,
            actor,
            table="cs_subscribers",
            label="subscriber",
            row=row,
            target=target,
            transitions=SUBSCRIBER_TRANSITIONS,
            audit_action="cssubscriber.status",
            entity="cs_subscriber",
            extra=extra,
        )
        return get_subscriber(store, code)
