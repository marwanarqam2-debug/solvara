"""Settlement and disputes for matched peer-to-peer trades.

A settlement prices a delivered trade exactly: delivered
watt-hours at the clearing price, half-up to cents, with the
platform fee taken from that amount and the seller net derived —
never stored twice. Issuing and paying are second-person steps,
an open dispute blocks both, and only one live settlement may
exist per trade. A dispute claims at most the trade's value,
investigates, and resolves second-person with a resolution no
greater than the claim; rejection resolves at zero.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.p2p_trades import require_trade_for_settlement, trade_row
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day, today_iso
from solvara.units import energy_value_cents, half_up_div, require_non_negative, require_positive

SETTLEMENT_STATUSES = ("draft", "issued", "paid", "void")
SETTLEMENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("issued", "void"),
    "issued": ("paid", "void"),
    "paid": (),
    "void": (),
}
DISPUTE_KINDS = ("shortfall", "price", "metering", "other")
DISPUTE_STATUSES = ("open", "investigating", "resolved", "rejected")
DISPUTE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("investigating", "resolved", "rejected"),
    "investigating": ("resolved", "rejected"),
    "resolved": (),
    "rejected": (),
}
OPEN_DISPUTE_STATUSES = ("open", "investigating")

_SETTLEMENT_SELECT = (
    "SELECT p2p_settlements.*, p2p_trades.code AS trade_code,"
    " p2p_trades.status AS trade_status,"
    " p2p_communities.code AS community_code,"
    " sellers.code AS seller_code, buyers.code AS buyer_code"
    " FROM p2p_settlements"
    " JOIN p2p_trades ON p2p_trades.id = p2p_settlements.trade_id"
    " JOIN p2p_communities ON p2p_communities.id = p2p_trades.community_id"
    " JOIN p2p_orders offers ON offers.id = p2p_trades.offer_id"
    " JOIN p2p_orders bids ON bids.id = p2p_trades.bid_id"
    " JOIN p2p_members sellers ON sellers.id = offers.member_id"
    " JOIN p2p_members buyers ON buyers.id = bids.member_id"
)
_SETTLEMENT_SPEC: entity.Spec = (
    "code",
    ("trade", "trade_code"),
    ("community", "community_code"),
    ("seller", "seller_code"),
    ("buyer", "buyer_code"),
    "due_on",
    "amount_cents",
    entity.cents_field("amount_usd", "amount_cents"),
    "fee_cents",
    entity.cents_field("fee_usd", "fee_cents"),
    "status",
    "issued_by",
    "issued_on",
    "paid_by",
    "paid_on",
    "created_by",
    *entity.SPEC_TAIL,
)
settlement_row = entity.row_lookup(_SETTLEMENT_SELECT, "p2p_settlements", "settlement")


def present_settlement(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SETTLEMENT_SPEC)
    presented["net_cents"] = int(row["amount_cents"]) - int(row["fee_cents"])
    presented["overdue"] = row["status"] == "issued" and str(row["due_on"]) < today_iso()
    return presented


get_settlement = entity.derived_presenter(settlement_row, present_settlement)
list_settlements = entity.presenting_lister(
    "list_settlements",
    _SETTLEMENT_SELECT,
    _SETTLEMENT_SPEC,
    "p2p_settlements.due_on, p2p_settlements.code",
    (
        ("trade_code", "p2p_trades.code", validate.optional_code),
        ("community_code", "p2p_communities.code", validate.optional_code),
        ("buyer_code", "buyers.code", validate.optional_code),
        ("seller_code", "sellers.code", validate.optional_code),
        (
            "status",
            "p2p_settlements.status",
            validate.choice_filter(SETTLEMENT_STATUSES, "status"),
        ),
    ),
    get_settlement,
)


def open_dispute(store: Store, trade_id: object) -> Row | None:
    return store.fetch_one(
        "SELECT code FROM p2p_disputes WHERE trade_id = ?"
        " AND status IN ('open','investigating') ORDER BY code LIMIT 1",
        (trade_id,),
    )


def add_settlement(
    store: Store,
    actor: str,
    *,
    code: str,
    trade_code: str,
    due_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    due = parse_day(due_on, "due_on").isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        trade = require_trade_for_settlement(store, trade_code)
        if due < str(trade["delivered_on"]):
            raise errors.ValidationError(
                f"due day {due} precedes delivery on {trade['delivered_on']}",
                code="due_before_delivery",
            )
        live = store.fetch_one(
            "SELECT code FROM p2p_settlements WHERE trade_id = ?"
            " AND status != 'void' ORDER BY code LIMIT 1",
            (trade["id"],),
        )
        if live is not None:
            raise errors.ConflictError(
                f"trade {trade_code} already has live settlement {live['code']}",
                code="settlement_exists",
            )
        community = entity.require_written(
            store.fetch_one(
                "SELECT platform_fee_bp FROM p2p_communities WHERE id = ?",
                (trade["community_id"],),
            )
        )
        amount = energy_value_cents(int(trade["delivered_wh"]), int(trade["price_micro"]))
        fee = half_up_div(amount * int(community["platform_fee_bp"]), 10_000)
        return entity.create_row(
            store,
            actor,
            table="p2p_settlements",
            label="settlement",
            values={
                "code": code,
                "trade_id": trade["id"],
                "due_on": due,
                "amount_cents": amount,
                "fee_cents": fee,
                "status": "draft",
                "issued_by": None,
                "issued_on": None,
                "paid_by": None,
                "paid_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="p2psettlement.add",
            entity="p2p_settlement",
            detail=f"trade {trade_code}",
            present_row=lambda s, c: get_settlement(s, c),
        )


def set_settlement_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, SETTLEMENT_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = settlement_row(store, code)
        entity.check_transition(
            "settlement", code, str(row["status"]), target, SETTLEMENT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target in ("issued", "paid"):
            dispute = open_dispute(store, row["trade_id"])
            if dispute is not None:
                raise errors.ConflictError(
                    f"settlement {code} is blocked by open dispute {dispute['code']}",
                    code="dispute_open",
                )
        if target == "issued":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"settlement {code} was created by {actor};"
                " a second person must issue it",
            )
            if int(row["amount_cents"]) <= 0:
                raise errors.ConflictError(
                    f"settlement {code} has no positive amount to issue",
                    code="settlement_amount_zero",
                )
            extra = {"issued_by": actor, "issued_on": day}
        if target == "paid":
            entity.require_second_person(
                row["issued_by"],
                actor,
                f"settlement {code} was issued by {actor}; a second person must pay it",
            )
            if day < str(row["issued_on"]):
                raise errors.ValidationError(
                    f"paid day {day} precedes issued day {row['issued_on']}",
                    code="paid_before_issued",
                )
            extra = {"paid_by": actor, "paid_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="p2p_settlements",
            label="settlement",
            row=row,
            target=target,
            transitions=SETTLEMENT_TRANSITIONS,
            audit_action="p2psettlement.status",
            entity="p2p_settlement",
            extra=extra,
        )
        return get_settlement(store, code)


_DISPUTE_SELECT = (
    "SELECT p2p_disputes.*, p2p_trades.code AS trade_code,"
    " p2p_trades.status AS trade_status,"
    " p2p_communities.code AS community_code,"
    " sellers.code AS seller_code, buyers.code AS buyer_code"
    " FROM p2p_disputes"
    " JOIN p2p_trades ON p2p_trades.id = p2p_disputes.trade_id"
    " JOIN p2p_communities ON p2p_communities.id = p2p_trades.community_id"
    " JOIN p2p_orders offers ON offers.id = p2p_trades.offer_id"
    " JOIN p2p_orders bids ON bids.id = p2p_trades.bid_id"
    " JOIN p2p_members sellers ON sellers.id = offers.member_id"
    " JOIN p2p_members buyers ON buyers.id = bids.member_id"
)
_DISPUTE_SPEC: entity.Spec = (
    "code",
    ("trade", "trade_code"),
    ("community", "community_code"),
    ("seller", "seller_code"),
    ("buyer", "buyer_code"),
    "kind",
    "claimed_cents",
    entity.cents_field("claimed_usd", "claimed_cents"),
    "status",
    "raised_by",
    "resolved_by",
    "resolved_on",
    "resolution_cents",
    *entity.SPEC_TAIL,
)
dispute_row = entity.row_lookup(_DISPUTE_SELECT, "p2p_disputes", "dispute")
get_dispute = entity.presenter(dispute_row, _DISPUTE_SPEC)
list_disputes = entity.lister(
    "list_disputes",
    _DISPUTE_SELECT,
    _DISPUTE_SPEC,
    "p2p_disputes.code",
    (
        ("trade_code", "p2p_trades.code", validate.optional_code),
        ("community_code", "p2p_communities.code", validate.optional_code),
        ("status", "p2p_disputes.status", validate.choice_filter(DISPUTE_STATUSES, "status")),
        ("kind", "p2p_disputes.kind", validate.choice_filter(DISPUTE_KINDS, "kind")),
    ),
)


def add_dispute(
    store: Store,
    actor: str,
    *,
    code: str,
    trade_code: str,
    kind: str,
    claimed_cents: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, DISPUTE_KINDS, "kind")
    require_positive(claimed_cents, "claimed")
    note = validate.optional_text(note, "note")
    with store.transaction():
        trade = trade_row(store, trade_code)
        if trade["status"] == "cancelled":
            raise errors.ConflictError(
                f"trade {trade_code} is cancelled", code="trade_cancelled"
            )
        basis_wh = (
            int(trade["delivered_wh"])
            if trade["delivered_wh"] is not None
            else int(trade["quantity_wh"])
        )
        value = energy_value_cents(basis_wh, int(trade["price_micro"]))
        if claimed_cents > value:
            raise errors.ValidationError(
                f"claim exceeds the trade value of {value} cents",
                code="claim_exceeds_trade_value",
            )
        return entity.create_row(
            store,
            actor,
            table="p2p_disputes",
            label="dispute",
            values={
                "code": code,
                "trade_id": trade["id"],
                "kind": kind,
                "claimed_cents": claimed_cents,
                "status": "open",
                "raised_by": actor,
                "resolved_by": None,
                "resolved_on": None,
                "resolution_cents": None,
                "note": note,
            },
            audit_action="p2pdispute.add",
            entity="p2p_dispute",
            detail=f"{kind} on trade {trade_code}",
            lookup=dispute_row,
            spec=_DISPUTE_SPEC,
        )


def set_dispute_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    resolution_cents: int | None = None,
) -> Payload:
    target = validate.require_choice(status, DISPUTE_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = dispute_row(store, code)
        entity.check_transition("dispute", code, str(row["status"]), target, DISPUTE_TRANSITIONS)
        extra: dict[str, object] = {}
        if target in ("resolved", "rejected"):
            entity.require_second_person(
                row["raised_by"],
                actor,
                f"dispute {code} was raised by {actor}; a second person must decide it",
            )
            if target == "resolved":
                if resolution_cents is None:
                    raise errors.ValidationError(
                        "resolution amount is required to resolve a dispute",
                        code="resolution_required",
                    )
                require_non_negative(resolution_cents, "resolution")
                if resolution_cents > int(row["claimed_cents"]):
                    raise errors.ValidationError(
                        "resolution exceeds the claimed amount",
                        code="resolution_exceeds_claim",
                    )
            else:
                if resolution_cents not in (None, 0):
                    raise errors.ValidationError(
                        "a rejected dispute resolves at zero",
                        code="resolution_on_rejection",
                    )
                resolution_cents = 0
            extra = {
                "resolved_by": actor,
                "resolved_on": day,
                "resolution_cents": resolution_cents,
            }
        elif resolution_cents is not None:
            raise errors.ValidationError(
                "resolution amount applies only when deciding a dispute",
                code="resolution_not_applicable",
            )
        entity.apply_status_change(
            store,
            actor,
            table="p2p_disputes",
            label="dispute",
            row=row,
            target=target,
            transitions=DISPUTE_TRANSITIONS,
            audit_action="p2pdispute.status",
            entity="p2p_dispute",
            extra=extra,
        )
        return get_dispute(store, code)
