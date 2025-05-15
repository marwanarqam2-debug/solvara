"""V2G aggregator pools: many vehicles bid as one participant.

A pool is the commercial wrapper an aggregator puts around a fleet:
one market (balancing, capacity, frequency response, wholesale
arbitrage or local flexibility), one operator, an aggregator fee
taken off the top of settlement revenue, a battery-degradation rate
charged back per exported kilowatt-hour, and a minimum active
membership below which the pool may not trade. Per-vehicle dispatch
stays in ``ev_v2g``; a pool never commits energy itself, it only
settles what its members delivered. Activation needs an opened
date and enough active members; closing is refused while a
settlement is still draft or confirmed, so money in flight never
outlives its pool.
"""

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import optional_day
from solvara.units import require_non_negative, require_positive

MARKETS = (
    "balancing",
    "capacity",
    "frequency_response",
    "wholesale_arbitrage",
    "local_flexibility",
)
POOL_STATUSES = ("draft", "active", "suspended", "closed")
POOL_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "closed"),
    "active": ("suspended", "closed"),
    "suspended": ("active", "closed"),
    "closed": (),
}

_SELECT = (
    "SELECT v2gagg_pools.*, sites.code AS site_code FROM v2gagg_pools"
    " JOIN sites ON sites.id = v2gagg_pools.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "market",
    "operator_name",
    "fee_bp",
    entity.bp_field("fee_percent", "fee_bp"),
    "degradation_micro_cents_per_kwh",
    entity.price_field("degradation_usd_per_kwh", "degradation_micro_cents_per_kwh"),
    "min_members",
    "status",
    "opened_on",
    "created_by",
    *entity.SPEC_TAIL,
)
pool_row = entity.row_lookup(_SELECT, "v2gagg_pools", "aggregator pool", "v2gagg_pool_not_found")


def member_counts(store: Store, pool_id: int) -> tuple[int, int, int]:
    """(active members, enrolled-or-active members, active export W)."""
    row = store.fetch_one(
        "SELECT"
        " SUM(CASE WHEN status = 'active' THEN 1 ELSE 0 END) AS active_n,"
        " SUM(CASE WHEN status IN ('enrolled','active') THEN 1 ELSE 0 END)"
        " AS open_n,"
        " SUM(CASE WHEN status = 'active' THEN export_limit_w ELSE 0 END)"
        " AS export_w"
        " FROM v2gagg_members WHERE pool_id = ?",
        (pool_id,),
    )
    if row is None or row["active_n"] is None:
        return 0, 0, 0
    return int(row["active_n"]), int(row["open_n"]), int(row["export_w"])


def present_pool(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    active, open_n, export_w = member_counts(store, int(row["id"]))
    presented["active_members"] = active
    presented["open_members"] = open_n
    presented["active_export_limit_w"] = export_w
    presented["active_export_limit_kw"] = entity.present(
        {"w": export_w}, (entity.kw_field("kw", "w"),)
    )["kw"]
    presented["meets_min_members"] = active >= int(row["min_members"])
    presented["member_shortfall"] = max(0, int(row["min_members"]) - active)
    return presented


get_pool = entity.derived_presenter(pool_row, present_pool)
list_pools = entity.presenting_lister(
    "list_pools",
    _SELECT,
    _SPEC,
    "v2gagg_pools.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "v2gagg_pools.status", validate.choice_filter(POOL_STATUSES, "status")),
        ("market", "v2gagg_pools.market", validate.choice_filter(MARKETS, "market")),
    ),
    get_pool,
)


def require_pool(store: Store, code: str, *, trading: bool = False) -> Row:
    """Pool row for a child record; optionally only a trading pool."""
    row = pool_row(store, code)
    if row["status"] == "closed":
        raise errors.ConflictError(f"aggregator pool {code} is closed", code="v2gagg_pool_closed")
    if trading and row["status"] != "active":
        raise errors.ConflictError(
            f"aggregator pool {code} is {row['status']}, not active",
            code="v2gagg_pool_not_active",
        )
    return row


def add_pool(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    market: str,
    operator_name: str,
    fee_bp: int,
    degradation_micro_cents_per_kwh: int,
    min_members: int,
    opened_on: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    market = validate.require_choice(market, MARKETS, "market")
    operator_name = validate.require_name(operator_name, "operator_name")
    if not 0 <= fee_bp <= 5000:
        raise errors.ValidationError(
            "aggregator fee must be between 0% and 50%",
            code="v2gagg_fee_out_of_range",
        )
    require_non_negative(degradation_micro_cents_per_kwh, "degradation_price")
    require_positive(min_members, "min_members")
    if min_members > 10_000:
        raise errors.ValidationError(
            "min_members must not exceed 10000",
            code="v2gagg_min_members_out_of_range",
        )
    opened = optional_day(opened_on, "opened_on")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="v2gagg_pools",
            label="aggregator pool",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "market": market,
                "operator_name": operator_name,
                "fee_bp": fee_bp,
                "degradation_micro_cents_per_kwh": (degradation_micro_cents_per_kwh),
                "min_members": min_members,
                "status": "draft",
                "opened_on": opened,
                "created_by": actor,
                "note": note,
            },
            audit_action="v2gaggpool.add",
            entity="v2gagg_pool",
            detail=f"{market} fee {fee_bp}bp min {min_members} members",
            present_row=lambda s, c: get_pool(s, c),
        )


def set_pool_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, POOL_STATUSES, "status")

    def guard(row: Row) -> None:
        if target == "active":
            if row["opened_on"] is None:
                raise errors.ConflictError(
                    f"aggregator pool {code} has no opened_on date",
                    code="v2gagg_pool_not_opened",
                )
            active, _, _ = member_counts(store, int(row["id"]))
            if active < int(row["min_members"]):
                raise errors.ConflictError(
                    f"aggregator pool {code} has {active} active members,"
                    f" below its minimum of {row['min_members']}",
                    code="v2gagg_pool_below_min_members",
                )
        if target == "closed":
            open_rows = store.fetch_one(
                "SELECT COUNT(*) AS n FROM v2gagg_settlements"
                " WHERE pool_id = ? AND status IN ('draft','confirmed')",
                (row["id"],),
            )
            if open_rows is not None and int(open_rows["n"]):
                raise errors.ConflictError(
                    f"aggregator pool {code} still has unsettled" " settlement periods",
                    code="v2gagg_pool_settlements_open",
                )

    entity.lifecycle_status(
        store,
        actor,
        table="v2gagg_pools",
        label="aggregator pool",
        lookup=pool_row,
        code=code,
        target=target,
        transitions=POOL_TRANSITIONS,
        audit_action="v2gaggpool.status",
        entity="v2gagg_pool",
        spec=_SPEC,
        guard=guard,
    )
    return get_pool(store, code)
