"""Aggregator settlement periods: where the market money lands.

One settlement covers one pool for one period: exported and
imported energy, energy revenue, availability payments and any
imbalance penalty the pool incurred for delivering short. The
aggregator fee comes off gross revenue, the penalty comes off what
remains, and the net distributable amount is what member
allocations may split -- never more. Periods for a pool may not
overlap, confirmation is second-person and cannot predate the
period end, and a settlement can only be marked paid once its
allocations cover the net amount exactly and every one of them is
paid, so a period never closes with money unaccounted for.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import v2gagg_pools as pools
from solvara.entity_decisions import second_person_dated_status
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import half_up_div, ratio_bp, require_non_negative

SETTLEMENT_STATUSES = ("draft", "confirmed", "paid", "void")
SETTLEMENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("confirmed", "void"),
    "confirmed": ("paid", "void"),
    "paid": (),
    "void": (),
}

_SELECT = (
    "SELECT v2gagg_settlements.*, v2gagg_pools.code AS pool_code,"
    " v2gagg_pools.fee_bp AS fee_bp"
    " FROM v2gagg_settlements"
    " JOIN v2gagg_pools ON v2gagg_pools.id = v2gagg_settlements.pool_id"
)
_SPEC: entity.Spec = (
    "code",
    ("pool", "pool_code"),
    "starts_on",
    "ends_on",
    "exported_wh",
    entity.kwh_field("exported_kwh", "exported_wh"),
    "imported_wh",
    entity.kwh_field("imported_kwh", "imported_wh"),
    "energy_revenue_cents",
    entity.cents_field("energy_revenue_usd", "energy_revenue_cents"),
    "availability_cents",
    entity.cents_field("availability_usd", "availability_cents"),
    "imbalance_penalty_cents",
    entity.cents_field("imbalance_penalty_usd", "imbalance_penalty_cents"),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
settlement_row = entity.row_lookup(
    _SELECT,
    "v2gagg_settlements",
    "aggregator settlement",
    "v2gagg_settlement_not_found",
)


def money_split(row: Row) -> tuple[int, int, int]:
    """(gross, aggregator fee, net distributable) in cents."""
    gross = int(row["energy_revenue_cents"]) + int(row["availability_cents"])
    fee = half_up_div(gross * int(row["fee_bp"]), 10_000)
    net = gross - fee - int(row["imbalance_penalty_cents"])
    return gross, fee, net


def allocated_cents(store: Store, settlement_id: int) -> tuple[int, int, int]:
    """(net allocated, allocation count, unpaid count), void excluded."""
    row = store.fetch_one(
        "SELECT"
        " COALESCE(SUM(gross_share_cents - degradation_cents), 0) AS net,"
        " COUNT(*) AS n,"
        " SUM(CASE WHEN status <> 'paid' THEN 1 ELSE 0 END) AS unpaid"
        " FROM v2gagg_allocations"
        " WHERE settlement_id = ? AND status <> 'void'",
        (settlement_id,),
    )
    if row is None:
        return 0, 0, 0
    return int(row["net"]), int(row["n"]), int(row["unpaid"] or 0)


def present_settlement(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    gross, fee, net = money_split(row)
    allocated, count, unpaid = allocated_cents(store, int(row["id"]))
    exported = int(row["exported_wh"])
    presented["gross_cents"] = gross
    presented["fee_bp"] = int(row["fee_bp"])
    presented["fee_cents"] = fee
    presented["net_distributable_cents"] = net
    presented["allocated_cents"] = allocated
    presented["unallocated_cents"] = net - allocated
    presented["allocation_count"] = count
    presented["unpaid_allocations"] = unpaid
    presented["allocation_coverage_bp"] = ratio_bp(allocated, net) if net else None
    presented["net_exported_wh"] = exported - int(row["imported_wh"])
    presented["revenue_milli_cents_per_kwh"] = (
        half_up_div(int(row["energy_revenue_cents"]) * 1_000_000, exported) if exported else None
    )
    return presented


get_settlement = entity.derived_presenter(settlement_row, present_settlement)
list_settlements = entity.presenting_lister(
    "list_settlements",
    _SELECT,
    _SPEC,
    "v2gagg_settlements.starts_on, v2gagg_settlements.code",
    (
        ("pool_code", "v2gagg_pools.code", validate.optional_code),
        (
            "status",
            "v2gagg_settlements.status",
            validate.choice_filter(SETTLEMENT_STATUSES, "status"),
        ),
    ),
    get_settlement,
)


def require_settlement(store: Store, code: str, *, confirmed: bool = False) -> Row:
    """Settlement row for an allocation; optionally only confirmed."""
    row = settlement_row(store, code)
    if confirmed and row["status"] != "confirmed":
        raise errors.ConflictError(
            f"aggregator settlement {code} is {row['status']}, not confirmed",
            code="v2gagg_settlement_not_confirmed",
        )
    return row


def add_settlement(
    store: Store,
    actor: str,
    *,
    code: str,
    pool_code: str,
    starts_on: str,
    ends_on: str,
    exported_wh: int,
    imported_wh: int,
    energy_revenue_cents: int,
    availability_cents: int,
    imbalance_penalty_cents: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    starts = parse_day(starts_on, "starts_on")
    ends = parse_day(ends_on, "ends_on")
    if ends <= starts:
        raise errors.ValidationError(
            "ends_on must be after starts_on", code="v2gagg_period_invalid"
        )
    for value, field in (
        (exported_wh, "exported"),
        (imported_wh, "imported"),
        (energy_revenue_cents, "energy_revenue"),
        (availability_cents, "availability"),
        (imbalance_penalty_cents, "imbalance_penalty"),
    ):
        require_non_negative(value, field)
    if exported_wh == 0 and energy_revenue_cents > 0:
        raise errors.ValidationError(
            "energy revenue with no exported energy",
            code="v2gagg_revenue_without_export",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        pool = pools.require_pool(store, pool_code, trading=True)
        gross = energy_revenue_cents + availability_cents
        fee = half_up_div(gross * int(pool["fee_bp"]), 10_000)
        if imbalance_penalty_cents > gross - fee:
            raise errors.ValidationError(
                "imbalance penalty exceeds revenue after the aggregator fee",
                code="v2gagg_penalty_exceeds_revenue",
            )
        overlap = store.fetch_one(
            "SELECT code FROM v2gagg_settlements"
            " WHERE pool_id = ? AND status <> 'void'"
            " AND starts_on < ? AND ends_on > ?",
            (pool["id"], ends.isoformat(), starts.isoformat()),
        )
        if overlap is not None:
            raise errors.ConflictError(
                f"settlement period overlaps {overlap['code']} for" f" pool {pool_code}",
                code="v2gagg_settlement_overlap",
            )
        return entity.create_row(
            store,
            actor,
            table="v2gagg_settlements",
            label="aggregator settlement",
            values={
                "code": code,
                "pool_id": pool["id"],
                "starts_on": starts.isoformat(),
                "ends_on": ends.isoformat(),
                "exported_wh": exported_wh,
                "imported_wh": imported_wh,
                "energy_revenue_cents": energy_revenue_cents,
                "availability_cents": availability_cents,
                "imbalance_penalty_cents": imbalance_penalty_cents,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="v2gaggsettle.add",
            entity="v2gagg_settlement",
            detail=f"{pool_code} {starts}..{ends} gross {gross}c",
            present_row=lambda s, c: get_settlement(s, c),
        )


_SETTLEMENT_DECISION = entity.DatedDecision(
    anchor_column="ends_on",
    audit_action="v2gaggsettle.status",
    before_code="v2gagg_confirmed_before_period_end",
    by_column="confirmed_by",
    date_label="confirmed_on",
    decisive="confirmed",
    entity="v2gagg_settlement",
    label="aggregator settlement",
    message="aggregator settlement {code} was recorded by {actor};"
    " a second person must confirm it",
    on_column="confirmed_on",
    table="v2gagg_settlements",
    transitions=SETTLEMENT_TRANSITIONS,
)


def set_settlement_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, SETTLEMENT_STATUSES, "status")
    if target in ("paid", "void"):
        row = settlement_row(store, code)
        allocated, count, unpaid = allocated_cents(store, int(row["id"]))
        _, _, net = money_split(row)
        if target == "void" and count:
            raise errors.ConflictError(
                f"aggregator settlement {code} already has allocations;" " void them first",
                code="v2gagg_settlement_allocations_open",
            )
        if target == "paid" and (allocated != net or unpaid):
            raise errors.ConflictError(
                f"aggregator settlement {code} cannot be paid:"
                f" {allocated} of {net} cents allocated,"
                f" {unpaid} allocations unpaid",
                code="v2gagg_settlement_not_fully_allocated",
            )
    return second_person_dated_status(
        store,
        actor,
        lookup=settlement_row,
        get_one=get_settlement,
        code=code,
        target=target,
        on=on,
        decision=_SETTLEMENT_DECISION,
    )
