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

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, validate
from solvara.p2p_trades import trade_row
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_or_today
from solvara.units import energy_value_cents, require_non_negative, require_positive

from solvara.p2p_settlement_records import (
    SETTLEMENT_STATUSES as SETTLEMENT_STATUSES,
    SETTLEMENT_TRANSITIONS as SETTLEMENT_TRANSITIONS,
    DISPUTE_KINDS as DISPUTE_KINDS,
    DISPUTE_STATUSES as DISPUTE_STATUSES,
    DISPUTE_TRANSITIONS as DISPUTE_TRANSITIONS,
    OPEN_DISPUTE_STATUSES as OPEN_DISPUTE_STATUSES,
    _SETTLEMENT_SELECT as _SETTLEMENT_SELECT,
    _SETTLEMENT_SPEC as _SETTLEMENT_SPEC,
    settlement_row as settlement_row,
    present_settlement as present_settlement,
    get_settlement as get_settlement,
    list_settlements as list_settlements,
    open_dispute as open_dispute,
    add_settlement as add_settlement,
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
                f"settlement {code} was created by {actor};" " a second person must issue it",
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
            raise errors.ConflictError(f"trade {trade_code} is cancelled", code="trade_cancelled")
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
