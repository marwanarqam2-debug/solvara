"""Peer-to-peer trading communities.

A community is the market boundary: it sits at a site, fixes the
pricing model every match in it clears at (midpoint, seller or
buyer price), the floor and ceiling no order price may leave, the
platform fee taken from settlement value, and the member cap.
Activation stamps the opening day; retirement is refused while
members, open orders, unpaid settlements or open disputes remain,
so a community can never vanish under live obligations. Member,
meter, order, trade and settlement registers live in the sibling
p2p modules; every total presented here is derived from them.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today
from solvara.units import require_positive

PRICING_MODELS = ("midpoint", "seller", "buyer")
COMMUNITY_STATUSES = ("draft", "active", "suspended", "retired")
COMMUNITY_TRANSITIONS = entity.DRAFT_ACTIVE_LIFECYCLE
MAX_FEE_BP = 2000

_COMMUNITY_SELECT = (
    "SELECT p2p_communities.*, sites.code AS site_code,"
    " sites.status AS site_status FROM p2p_communities"
    " JOIN sites ON sites.id = p2p_communities.site_id"
)
_COMMUNITY_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "pricing_model",
    "floor_price_micro",
    entity.price_field("floor_price_usd_per_kwh", "floor_price_micro"),
    "ceiling_price_micro",
    entity.price_field("ceiling_price_usd_per_kwh", "ceiling_price_micro"),
    "platform_fee_bp",
    entity.bp_field("platform_fee_percent", "platform_fee_bp"),
    "max_members",
    "status",
    "opened_on",
    "created_by",
    *entity.SPEC_TAIL,
)
community_row = entity.row_lookup(_COMMUNITY_SELECT, "p2p_communities", "trading community")
require_live_community = entity.status_guard(
    community_row,
    "trading community",
    forbidden={"retired": ("community_retired", "is retired")},
)
require_active_community = entity.status_guard(
    community_row,
    "trading community",
    forbidden={"retired": ("community_retired", "is retired")},
    required=("active", "community_not_active", "; this needs an active community"),
)


def present_community(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _COMMUNITY_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM p2p_members WHERE community_id = ?"
            "   AND status != 'left') AS members,"
            " (SELECT COUNT(*) FROM p2p_members WHERE community_id = ?"
            "   AND status = 'active') AS active_members,"
            " (SELECT COUNT(*) FROM p2p_orders JOIN p2p_members"
            "   ON p2p_members.id = p2p_orders.member_id"
            "   WHERE p2p_members.community_id = ?"
            "   AND p2p_orders.status = 'open') AS open_orders,"
            " (SELECT COUNT(*) FROM p2p_trades WHERE community_id = ?"
            "   AND status != 'cancelled') AS trades,"
            " (SELECT COALESCE(SUM(quantity_wh), 0) FROM p2p_trades"
            "   WHERE community_id = ? AND status != 'cancelled')"
            "   AS traded_wh,"
            " (SELECT COALESCE(SUM(p2p_settlements.amount_cents), 0)"
            "   FROM p2p_settlements JOIN p2p_trades"
            "   ON p2p_trades.id = p2p_settlements.trade_id"
            "   WHERE p2p_trades.community_id = ?"
            "   AND p2p_settlements.status = 'issued') AS unpaid_cents,"
            " (SELECT COUNT(*) FROM p2p_disputes JOIN p2p_trades"
            "   ON p2p_trades.id = p2p_disputes.trade_id"
            "   WHERE p2p_trades.community_id = ?"
            "   AND p2p_disputes.status IN ('open','investigating'))"
            "   AS open_disputes",
            (row["id"],) * 7,
        )
    )
    presented.update(
        entity.int_totals(
            totals,
            "members",
            "active_members",
            "open_orders",
            "trades",
            "traded_wh",
            "unpaid_cents",
            "open_disputes",
        )
    )
    presented["member_headroom"] = int(row["max_members"]) - int(totals["members"])
    return presented


get_community = entity.derived_presenter(community_row, present_community)
list_communities = entity.presenting_lister(
    "list_communities",
    _COMMUNITY_SELECT,
    _COMMUNITY_SPEC,
    "p2p_communities.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "p2p_communities.status",
            validate.choice_filter(COMMUNITY_STATUSES, "status"),
        ),
        (
            "pricing_model",
            "p2p_communities.pricing_model",
            validate.choice_filter(PRICING_MODELS, "pricing_model"),
        ),
    ),
    get_community,
)


def add_community(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    pricing_model: str,
    floor_price_micro: int,
    ceiling_price_micro: int,
    platform_fee_bp: int,
    max_members: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    pricing_model = validate.require_choice(pricing_model, PRICING_MODELS, "pricing_model")
    require_positive(floor_price_micro, "floor_price")
    require_positive(ceiling_price_micro, "ceiling_price")
    if ceiling_price_micro < floor_price_micro:
        raise errors.ValidationError(
            "ceiling_price is below floor_price", code="price_band_inverted"
        )
    if not 0 <= platform_fee_bp <= MAX_FEE_BP:
        raise errors.ValidationError(
            "platform_fee must be between 0% and 20%", code="fee_out_of_range"
        )
    require_positive(max_members, "max_members")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="p2p_communities",
            label="trading community",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "pricing_model": pricing_model,
                "floor_price_micro": floor_price_micro,
                "ceiling_price_micro": ceiling_price_micro,
                "platform_fee_bp": platform_fee_bp,
                "max_members": max_members,
                "status": "draft",
                "opened_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="p2pcommunity.add",
            entity="p2p_community",
            detail=f"{name} at {site_code}",
            present_row=lambda s, c: get_community(s, c),
        )


def _community_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and row["site_status"] == "decommissioned":
            raise errors.ConflictError(
                f"site {row['site_code']} is decommissioned", code="site_closed"
            )
        if target != "retired":
            return
        for sql, label, error in (
            (
                "SELECT code FROM p2p_members WHERE community_id = ?"
                " AND status != 'left' ORDER BY code LIMIT 1",
                "member who has not left",
                "community_members_live",
            ),
            (
                "SELECT p2p_orders.code FROM p2p_orders JOIN p2p_members"
                " ON p2p_members.id = p2p_orders.member_id"
                " WHERE p2p_members.community_id = ?"
                " AND p2p_orders.status IN ('draft','open')"
                " ORDER BY p2p_orders.code LIMIT 1",
                "live order",
                "community_orders_live",
            ),
            (
                "SELECT p2p_settlements.code FROM p2p_settlements"
                " JOIN p2p_trades ON p2p_trades.id = p2p_settlements.trade_id"
                " WHERE p2p_trades.community_id = ?"
                " AND p2p_settlements.status IN ('draft','issued')"
                " ORDER BY p2p_settlements.code LIMIT 1",
                "unpaid settlement",
                "community_settlements_unpaid",
            ),
            (
                "SELECT p2p_disputes.code FROM p2p_disputes"
                " JOIN p2p_trades ON p2p_trades.id = p2p_disputes.trade_id"
                " WHERE p2p_trades.community_id = ?"
                " AND p2p_disputes.status IN ('open','investigating')"
                " ORDER BY p2p_disputes.code LIMIT 1",
                "open dispute",
                "community_disputes_open",
            ),
        ):
            found = store.fetch_one(sql, (row["id"],))
            if found is not None:
                raise errors.ConflictError(
                    f"trading community {code} still has {label} {found['code']}",
                    code=error,
                )

    return guard


def set_community_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, COMMUNITY_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = community_row(store, code)
        entity.check_transition(
            "trading community", code, str(row["status"]), target, COMMUNITY_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "active" and row["opened_on"] is None:
            extra = {"opened_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="p2p_communities",
            label="trading community",
            row=row,
            target=target,
            transitions=COMMUNITY_TRANSITIONS,
            audit_action="p2pcommunity.status",
            entity="p2p_community",
            guard=lambda: _community_guard(store, code, target)(row),
            extra=extra,
        )
        return get_community(store, code)
