"""Trading-community members and their meters.

A member joins one community under a role — producer, consumer or
prosumer — that bounds which side of the book they may post, and a
credit limit their open bids plus unpaid settlements may not
exceed. Meters hang off the member with a direction and a watt
capacity; at most one active meter may cover a direction
(bidirectional covers both), and an order may not promise more
watt-hours than the covering meter could carry in its window.
Leaving is refused while orders, unpaid settlements or disputes
are live, so obligations never outlive the member.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, validate
from solvara.p2p_communities import require_active_community, require_live_community
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today
from solvara.units import require_non_negative, require_positive

MEMBER_KINDS = ("household", "business", "community")
MEMBER_ROLES = ("prosumer", "consumer", "producer")
MEMBER_STATUSES = ("invited", "active", "suspended", "left")
MEMBER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "invited": ("active", "left"),
    "active": ("suspended", "left"),
    "suspended": ("active", "left"),
    "left": (),
}
METER_DIRECTIONS = ("import", "export", "bidirectional")
METER_STATUSES = ("planned", "active", "maintenance", "retired")
METER_TRANSITIONS = entity.PLANNED_ACTIVE_LIFECYCLE

_MEMBER_SELECT = (
    "SELECT p2p_members.*, p2p_communities.code AS community_code,"
    " p2p_communities.status AS community_status FROM p2p_members"
    " JOIN p2p_communities ON p2p_communities.id = p2p_members.community_id"
)
_MEMBER_SPEC: entity.Spec = (
    "code",
    ("community", "community_code"),
    "name",
    "kind",
    "role",
    "credit_limit_cents",
    entity.cents_field("credit_limit_usd", "credit_limit_cents"),
    "status",
    "joined_on",
    "created_by",
    *entity.SPEC_TAIL,
)
member_row = entity.row_lookup(_MEMBER_SELECT, "p2p_members", "community member")
require_active_member = entity.status_guard(
    member_row,
    "community member",
    forbidden={"left": ("member_left", "has left")},
    required=("active", "member_not_active", "; this needs an active member"),
)


def present_member(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _MEMBER_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM p2p_member_meters WHERE member_id = ?"
            "   AND status = 'active') AS active_meters,"
            " (SELECT COUNT(*) FROM p2p_orders WHERE member_id = ?"
            "   AND status = 'open') AS open_orders,"
            " (SELECT COALESCE(SUM(p2p_trades.quantity_wh), 0)"
            "   FROM p2p_trades JOIN p2p_orders"
            "   ON p2p_orders.id = p2p_trades.offer_id"
            "   WHERE p2p_orders.member_id = ?"
            "   AND p2p_trades.status != 'cancelled') AS sold_wh,"
            " (SELECT COALESCE(SUM(p2p_trades.quantity_wh), 0)"
            "   FROM p2p_trades JOIN p2p_orders"
            "   ON p2p_orders.id = p2p_trades.bid_id"
            "   WHERE p2p_orders.member_id = ?"
            "   AND p2p_trades.status != 'cancelled') AS bought_wh,"
            " (SELECT COALESCE(SUM(p2p_settlements.amount_cents), 0)"
            "   FROM p2p_settlements JOIN p2p_trades"
            "   ON p2p_trades.id = p2p_settlements.trade_id"
            "   JOIN p2p_orders ON p2p_orders.id = p2p_trades.bid_id"
            "   WHERE p2p_orders.member_id = ?"
            "   AND p2p_settlements.status = 'issued') AS unpaid_cents",
            (row["id"],) * 5,
        )
    )
    presented.update(
        entity.int_totals(
            totals, "active_meters", "open_orders", "sold_wh", "bought_wh", "unpaid_cents"
        )
    )
    return presented


get_member = entity.derived_presenter(member_row, present_member)
list_members = entity.presenting_lister(
    "list_members",
    _MEMBER_SELECT,
    _MEMBER_SPEC,
    "p2p_members.code",
    (
        ("community_code", "p2p_communities.code", validate.optional_code),
        ("status", "p2p_members.status", validate.choice_filter(MEMBER_STATUSES, "status")),
        ("role", "p2p_members.role", validate.choice_filter(MEMBER_ROLES, "role")),
        ("kind", "p2p_members.kind", validate.choice_filter(MEMBER_KINDS, "kind")),
    ),
    get_member,
)


def add_member(
    store: Store,
    actor: str,
    *,
    code: str,
    community_code: str,
    name: str,
    kind: str,
    role: str,
    credit_limit_cents: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    kind = validate.require_choice(kind, MEMBER_KINDS, "kind")
    role = validate.require_choice(role, MEMBER_ROLES, "role")
    require_non_negative(credit_limit_cents, "credit_limit")
    if role == "producer" and credit_limit_cents:
        raise errors.ValidationError(
            "a producer-only member carries no buying credit limit",
            code="producer_credit_limit",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        community = require_live_community(store, community_code)
        live = entity.require_written(
            store.fetch_one(
                "SELECT COUNT(*) AS n FROM p2p_members"
                " WHERE community_id = ? AND status != 'left'",
                (community["id"],),
            )
        )
        if int(live["n"]) >= int(community["max_members"]):
            raise errors.ConflictError(
                f"trading community {community_code} is at its member cap"
                f" of {community['max_members']}",
                code="community_full",
            )
        duplicate = store.fetch_one(
            "SELECT code FROM p2p_members WHERE community_id = ?"
            " AND name = ? AND status != 'left'",
            (community["id"], name),
        )
        if duplicate is not None:
            raise errors.ConflictError(
                f"member name {name} already used in {community_code}"
                f" by {duplicate['code']}",
                code="duplicate_member_name",
            )
        return entity.create_row(
            store,
            actor,
            table="p2p_members",
            label="community member",
            values={
                "code": code,
                "community_id": community["id"],
                "name": name,
                "kind": kind,
                "role": role,
                "credit_limit_cents": credit_limit_cents,
                "status": "invited",
                "joined_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="p2pmember.add",
            entity="p2p_member",
            detail=f"{name} in {community_code}",
            present_row=lambda s, c: get_member(s, c),
        )


def _member_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active":
            require_active_community(store, str(row["community_code"]))
        if target != "left":
            return
        for sql, label, error in (
            (
                "SELECT code FROM p2p_orders WHERE member_id = ?"
                " AND status IN ('draft','open') ORDER BY code LIMIT 1",
                "live order",
                "member_orders_live",
            ),
            (
                "SELECT p2p_settlements.code FROM p2p_settlements"
                " JOIN p2p_trades ON p2p_trades.id = p2p_settlements.trade_id"
                " JOIN p2p_orders ON p2p_orders.id = p2p_trades.bid_id"
                " WHERE p2p_orders.member_id = ?"
                " AND p2p_settlements.status IN ('draft','issued')"
                " ORDER BY p2p_settlements.code LIMIT 1",
                "unpaid settlement",
                "member_settlements_unpaid",
            ),
            (
                "SELECT p2p_disputes.code FROM p2p_disputes"
                " JOIN p2p_trades ON p2p_trades.id = p2p_disputes.trade_id"
                " JOIN p2p_orders ON p2p_orders.id IN"
                "   (p2p_trades.offer_id, p2p_trades.bid_id)"
                " WHERE p2p_orders.member_id = ?"
                " AND p2p_disputes.status IN ('open','investigating')"
                " ORDER BY p2p_disputes.code LIMIT 1",
                "open dispute",
                "member_disputes_open",
            ),
        ):
            found = store.fetch_one(sql, (row["id"],))
            if found is not None:
                raise errors.ConflictError(
                    f"community member {code} still has {label} {found['code']}",
                    code=error,
                )

    return guard


def set_member_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, MEMBER_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = member_row(store, code)
        entity.check_transition(
            "community member", code, str(row["status"]), target, MEMBER_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "active" and row["joined_on"] is None:
            extra = {"joined_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="p2p_members",
            label="community member",
            row=row,
            target=target,
            transitions=MEMBER_TRANSITIONS,
            audit_action="p2pmember.status",
            entity="p2p_member",
            guard=lambda: _member_guard(store, code, target)(row),
            extra=extra,
        )
        return get_member(store, code)


_METER_SELECT = (
    "SELECT p2p_member_meters.*, p2p_members.code AS member_code,"
    " p2p_members.status AS member_status,"
    " p2p_communities.code AS community_code FROM p2p_member_meters"
    " JOIN p2p_members ON p2p_members.id = p2p_member_meters.member_id"
    " JOIN p2p_communities ON p2p_communities.id = p2p_members.community_id"
)
_METER_SPEC: entity.Spec = (
    "code",
    ("member", "member_code"),
    ("community", "community_code"),
    "name",
    "direction",
    "capacity_w",
    entity.kw_field("capacity_kw", "capacity_w"),
    "status",
    "installed_on",
    "created_by",
    *entity.SPEC_TAIL,
)
meter_row = entity.row_lookup(_METER_SELECT, "p2p_member_meters", "member meter")
get_meter = entity.presenter(meter_row, _METER_SPEC)
list_meters = entity.lister(
    "list_meters",
    _METER_SELECT,
    _METER_SPEC,
    "p2p_member_meters.code",
    (
        ("member_code", "p2p_members.code", validate.optional_code),
        ("community_code", "p2p_communities.code", validate.optional_code),
        ("status", "p2p_member_meters.status", validate.choice_filter(METER_STATUSES, "status")),
        (
            "direction",
            "p2p_member_meters.direction",
            validate.choice_filter(METER_DIRECTIONS, "direction"),
        ),
    ),
)


def covering_meter(store: Store, member_id: object, direction: str) -> Row | None:
    """Active meter covering ``direction`` (bidirectional covers both)."""
    return store.fetch_one(
        "SELECT * FROM p2p_member_meters WHERE member_id = ?"
        " AND status = 'active' AND direction IN (?, 'bidirectional')"
        " ORDER BY code LIMIT 1",
        (member_id, direction),
    )


def add_meter(
    store: Store,
    actor: str,
    *,
    code: str,
    member_code: str,
    name: str,
    direction: str,
    capacity_w: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    direction = validate.require_choice(direction, METER_DIRECTIONS, "direction")
    require_positive(capacity_w, "capacity")
    note = validate.optional_text(note, "note")
    with store.transaction():
        member = member_row(store, member_code)
        if member["status"] == "left":
            raise errors.ConflictError(
                f"community member {member_code} has left", code="member_left"
            )
        role = str(member["role"])
        if direction == "export" and role == "consumer":
            raise errors.ValidationError(
                "a consumer-only member cannot register an export meter",
                code="meter_role_mismatch",
            )
        if direction == "import" and role == "producer":
            raise errors.ValidationError(
                "a producer-only member cannot register an import meter",
                code="meter_role_mismatch",
            )
        return entity.create_row(
            store,
            actor,
            table="p2p_member_meters",
            label="member meter",
            values={
                "code": code,
                "member_id": member["id"],
                "name": name,
                "direction": direction,
                "capacity_w": capacity_w,
                "status": "planned",
                "installed_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="p2pmeter.add",
            entity="p2p_member_meter",
            detail=f"{name} for {member_code}",
            lookup=meter_row,
            spec=_METER_SPEC,
        )


def _meter_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active":
            if row["member_status"] != "active":
                raise errors.ConflictError(
                    f"community member {row['member_code']} is {row['member_status']};"
                    " meters activate only for active members",
                    code="member_not_active",
                )
            directions = (
                ("import", "export", "bidirectional")
                if row["direction"] == "bidirectional"
                else (str(row["direction"]), "bidirectional")
            )
            placeholders = ", ".join("?" for _ in directions)
            clash = store.fetch_one(
                "SELECT code FROM p2p_member_meters WHERE member_id = ?"  # noqa: S608
                f" AND status = 'active' AND direction IN ({placeholders})"
                " AND id != ? ORDER BY code LIMIT 1",
                (row["member_id"], *directions, row["id"]),
            )
            if clash is not None:
                raise errors.ConflictError(
                    f"member {row['member_code']} already has active meter"
                    f" {clash['code']} covering {row['direction']}",
                    code="meter_direction_covered",
                )
        if target in ("maintenance", "retired"):
            side = {"export": "sell", "import": "buy"}.get(str(row["direction"]))
            sides = (side,) if side else ("sell", "buy")
            placeholders = ", ".join("?" for _ in sides)
            found = store.fetch_one(
                "SELECT code FROM p2p_orders WHERE member_id = ?"  # noqa: S608
                f" AND status = 'open' AND side IN ({placeholders})"
                " ORDER BY code LIMIT 1",
                (row["member_id"], *sides),
            )
            if found is not None:
                raise errors.ConflictError(
                    f"member meter {code} still backs open order {found['code']}",
                    code="meter_orders_open",
                )

    return guard


def set_meter_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, METER_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = meter_row(store, code)
        entity.check_transition(
            "member meter", code, str(row["status"]), target, METER_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "active" and row["installed_on"] is None:
            extra = {"installed_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="p2p_member_meters",
            label="member meter",
            row=row,
            target=target,
            transitions=METER_TRANSITIONS,
            audit_action="p2pmeter.status",
            entity="p2p_member_meter",
            guard=lambda: _meter_guard(store, code, target)(row),
            extra=extra,
        )
        return get_meter(store, code)
