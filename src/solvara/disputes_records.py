"""Settlement disputes and billing adjustments.

Split from ``disputes`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``disputes``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, sqlident, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.settlements import get_settlement
from solvara.store import Store
from solvara.timeutil import now_stamp
from solvara.units import require_positive

DISPUTE_STATUSES = ("open", "under_review", "accepted", "rejected", "resolved")
ADJUSTMENT_KINDS = ("credit", "debit")
ADJUSTMENT_STATUSES = ("draft", "approved", "applied", "rejected")

_DISPUTE_SELECT = (
    "SELECT settlement_disputes.*, settlements.code AS settlement_code,"
    " settlements.net_cents AS settlement_net_cents FROM settlement_disputes"
    " JOIN settlements ON settlements.id = settlement_disputes.settlement_id"
)
_DISPUTE_SPEC: entity.Spec = (
    "code",
    ("settlement", "settlement_code"),
    "status",
    "reason",
    "disputed_cents",
    entity.cents_field("disputed_usd", "disputed_cents"),
    "raised_by",
    "reviewed_by",
    "resolution",
    "adjustment_cents",
)
dispute_row = entity.row_lookup(_DISPUTE_SELECT, "settlement_disputes", "settlement dispute")


def raise_dispute(
    store: Store,
    actor: str,
    *,
    code: str,
    settlement_code: str,
    reason: str,
    disputed_cents: int,
) -> Payload:
    """Contest part of a finalized settlement; drafts are just edited."""
    code = validate.require_code(code)
    reason = validate.optional_text(reason, "reason")
    if not reason:
        raise ValidationError("a dispute requires a reason", code="note_required")
    require_positive(disputed_cents, "disputed")
    stamp = now_stamp()
    with store.transaction():
        settlement = get_settlement(store, settlement_code)
        if settlement["status"] != "finalized":
            raise ConflictError(
                f"settlement {settlement_code} is {settlement['status']};"
                " only finalized settlements can be disputed",
                code="settlement_not_finalized",
            )
        if disputed_cents > abs(int(settlement["net_cents"])):
            raise ValidationError(
                f"disputed {disputed_cents} cents exceeds settlement net"
                f" {settlement['net_cents']} cents",
                code="dispute_exceeds_settlement",
            )
        open_dispute = store.fetch_one(
            "SELECT code FROM settlement_disputes WHERE settlement_id ="
            " (SELECT id FROM settlements WHERE code = ?)"
            " AND status IN ('open', 'under_review') LIMIT 1",
            (settlement_code,),
        )
        if open_dispute is not None:
            raise ConflictError(
                f"settlement {settlement_code} already has open dispute" f" {open_dispute['code']}",
                code="dispute_already_open",
            )
        entity.require_unique_code(store, "settlement_disputes", code, "settlement dispute")
        settlement_id = store.fetch_one(
            "SELECT id FROM settlements WHERE code = ?", (settlement_code,)
        )
        store.execute(
            "INSERT INTO settlement_disputes(code, settlement_id, status, reason,"
            " disputed_cents, raised_by, created_at, updated_at)"
            " VALUES (?, ?, 'open', ?, ?, ?, ?, ?)",
            (
                code,
                int(settlement_id["id"]) if settlement_id else 0,
                reason,
                disputed_cents,
                actor,
                stamp,
                stamp,
            ),
        )
        store.audit(actor, "dispute.raise", "settlement_dispute", code, f"on {settlement_code}")
        return entity.present(dispute_row(store, code), _DISPUTE_SPEC)


def _dispute_transition(
    store: Store,
    actor: str,
    code: str,
    *,
    allowed_from: tuple[str, ...],
    target: str,
    updates: dict[str, object],
    detail: str = "",
) -> Payload:
    allowed = {"reviewed_by", "resolution", "adjustment_cents"}
    if not set(updates) <= allowed:
        raise ValidationError("unknown dispute update column", code="unknown_column")
    with store.transaction():
        row = dispute_row(store, code)
        current = str(row["status"])
        if current == target:
            raise ConflictError(f"dispute {code} is already {target}", code="already_in_status")
        if current not in allowed_from:
            raise ConflictError(
                f"dispute {code} cannot move from {current} to {target}",
                code="bad_transition",
            )
        store.execute(
            sqlident.update_by_id_sql(
                "settlement_disputes",
                ["status", *updates, "updated_at"],
                allowed_columns=("status", *allowed, "updated_at"),
            ),
            (target, *updates.values(), now_stamp(), row["id"]),
        )
        store.audit(actor, f"dispute.{target}", "settlement_dispute", str(row["code"]), detail)
        return entity.present(dispute_row(store, code), _DISPUTE_SPEC)


def review_dispute(store: Store, actor: str, code: str) -> Payload:
    row = dispute_row(store, code)
    entity.require_second_person(
        row["raised_by"], actor, "the person who raised a dispute cannot review it"
    )
    return _dispute_transition(
        store,
        actor,
        code,
        allowed_from=("open",),
        target="under_review",
        updates={"reviewed_by": actor},
    )


def decide_dispute(
    store: Store, actor: str, code: str, *, accept: bool, resolution: str
) -> Payload:
    resolution = validate.optional_text(resolution, "resolution")
    if not resolution:
        raise ValidationError("a dispute decision requires a resolution", code="note_required")
    return _dispute_transition(
        store,
        actor,
        code,
        allowed_from=("under_review",),
        target="accepted" if accept else "rejected",
        updates={"resolution": resolution},
        detail=resolution,
    )


def resolve_dispute(store: Store, actor: str, code: str, *, adjustment_cents: int) -> Payload:
    """Close an accepted dispute with the adjustment actually granted.

    The granted amount may differ from the disputed amount — that
    difference is the negotiation outcome, recorded, not hidden.
    A rejected dispute resolves with no adjustment.
    """
    if adjustment_cents < 0:
        raise ValidationError("adjustment must not be negative", code="negative_value")
    row = dispute_row(store, code)
    if adjustment_cents > int(row["disputed_cents"]):
        raise ValidationError(
            "adjustment exceeds the disputed amount", code="adjustment_exceeds_dispute"
        )
    if row["status"] == "rejected" and adjustment_cents != 0:
        raise ConflictError("a rejected dispute cannot grant an adjustment", code="bad_transition")
    return _dispute_transition(
        store,
        actor,
        code,
        allowed_from=("accepted", "rejected"),
        target="resolved",
        updates={"adjustment_cents": adjustment_cents},
        detail=f"adjustment_cents={adjustment_cents}",
    )
