"""Settlement disputes and billing adjustments.

A finalized settlement is money already agreed, so disputing it does
not edit it: a dispute records the contested amount and reason, moves
open -> under_review -> accepted/rejected -> resolved, and an
accepted dispute is settled through a billing adjustment — a credit
or debit note against a billing period, drafted by one person,
approved by another, then applied to the period amount with the
ledger entry kept. Adjustments can also be raised directly for
billing errors that never became a dispute. Applying an adjustment
that brings the amount at or below what was already paid closes the
period as paid; the original invoice amount remains reconstructable
from the adjustment ledger.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.contracts import period_row
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.settlements import get_settlement
from solvara.store import Store
from solvara.timeutil import format_instant, now_utc
from solvara.units import format_cents, require_positive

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
    ("disputed_usd", lambda r: format_cents(int(r["disputed_cents"]))),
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
    stamp = format_instant(now_utc())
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
        assignments = "".join(f", {column} = ?" for column in updates)
        store.execute(
            f"UPDATE settlement_disputes SET status = ?{assignments}, updated_at = ?"  # noqa: S608
            " WHERE id = ?",
            (target, *updates.values(), format_instant(now_utc()), row["id"]),
        )
        store.audit(actor, f"dispute.{target}", "settlement_dispute", str(row["code"]), detail)
        return entity.present(dispute_row(store, code), _DISPUTE_SPEC)


def review_dispute(store: Store, actor: str, code: str) -> Payload:
    row = dispute_row(store, code)
    if row["raised_by"] == actor:
        raise ConflictError(
            "the person who raised a dispute cannot review it",
            code="segregation_of_duties",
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


def get_dispute(store: Store, code: str) -> Payload:
    return entity.present(dispute_row(store, code), _DISPUTE_SPEC)


list_disputes = entity.lister(
    "list_disputes",
    _DISPUTE_SELECT,
    _DISPUTE_SPEC,
    "settlement_disputes.created_at, settlement_disputes.code",
    (
        ("settlement_code", "settlements.code", validate.optional_code),
        (
            "status",
            "settlement_disputes.status",
            validate.choice_filter(DISPUTE_STATUSES, "status"),
        ),
    ),
)

_ADJUSTMENT_SELECT = (
    "SELECT billing_adjustments.*, billing_periods.code AS period_code,"
    " settlement_disputes.code AS dispute_code FROM billing_adjustments"
    " JOIN billing_periods ON billing_periods.id = billing_adjustments.billing_period_id"
    " LEFT JOIN settlement_disputes"
    " ON settlement_disputes.id = billing_adjustments.dispute_id"
)
_ADJUSTMENT_SPEC: entity.Spec = (
    "code",
    ("billing_period", "period_code"),
    ("dispute", "dispute_code"),
    "kind",
    "amount_cents",
    ("amount_usd", lambda r: format_cents(int(r["amount_cents"]))),
    "reason",
    "status",
    "created_by",
    "approved_by",
    "applied_at",
)
adjustment_row = entity.row_lookup(_ADJUSTMENT_SELECT, "billing_adjustments", "billing adjustment")


def add_adjustment(
    store: Store,
    actor: str,
    *,
    code: str,
    billing_period_code: str,
    kind: str,
    amount_cents: int,
    reason: str,
    dispute_code: str | None = None,
) -> Payload:
    """Draft a credit/debit note against an invoiced billing period."""
    code = validate.require_code(code)
    kind = validate.require_choice(kind, ADJUSTMENT_KINDS, "kind")
    require_positive(amount_cents, "amount")
    reason = validate.optional_text(reason, "reason")
    if not reason:
        raise ValidationError("an adjustment requires a reason", code="note_required")
    stamp = format_instant(now_utc())
    with store.transaction():
        period = period_row(store, billing_period_code)
        if period["status"] not in ("invoiced", "paid"):
            raise ConflictError(
                f"billing period {billing_period_code} is {period['status']};"
                " adjustments apply to invoiced periods",
                code="period_not_invoiced",
            )
        dispute_id: int | None = None
        if dispute_code is not None:
            dispute = dispute_row(store, dispute_code)
            if dispute["status"] not in ("accepted", "resolved"):
                raise ConflictError(
                    f"dispute {dispute_code} is {dispute['status']};"
                    " adjustments follow an accepted dispute",
                    code="dispute_not_accepted",
                )
            dispute_id = int(dispute["id"])
        entity.require_unique_code(store, "billing_adjustments", code, "billing adjustment")
        store.execute(
            "INSERT INTO billing_adjustments(code, billing_period_id, dispute_id,"
            " kind, amount_cents, reason, status, created_by, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, 'draft', ?, ?, ?)",
            (
                code,
                period["id"],
                dispute_id,
                kind,
                amount_cents,
                reason,
                actor,
                stamp,
                stamp,
            ),
        )
        store.audit(actor, "adjustment.add", "billing_adjustment", code, f"{kind} {amount_cents}")
        return entity.present(adjustment_row(store, code), _ADJUSTMENT_SPEC)


def approve_adjustment(store: Store, actor: str, code: str) -> Payload:
    with store.transaction():
        row = adjustment_row(store, code)
        if row["created_by"] == actor:
            raise ConflictError(
                "the creator cannot approve their own adjustment",
                code="segregation_of_duties",
            )
        entity.require_status_change("billing adjustment", code, str(row["status"]), "approved")
        if row["status"] != "draft":
            raise ConflictError(
                f"adjustment {code} is {row['status']}, not draft", code="bad_transition"
            )
        store.execute(
            "UPDATE billing_adjustments SET status = 'approved', approved_by = ?,"
            " updated_at = ? WHERE id = ?",
            (actor, format_instant(now_utc()), row["id"]),
        )
        store.audit(actor, "adjustment.approve", "billing_adjustment", str(row["code"]))
        return entity.present(adjustment_row(store, code), _ADJUSTMENT_SPEC)


def reject_adjustment(store: Store, actor: str, code: str) -> Payload:
    with store.transaction():
        row = adjustment_row(store, code)
        entity.require_status_change("billing adjustment", code, str(row["status"]), "rejected")
        if row["status"] not in ("draft", "approved"):
            raise ConflictError(
                f"adjustment {code} is {row['status']} and cannot be rejected",
                code="bad_transition",
            )
        store.execute(
            "UPDATE billing_adjustments SET status = 'rejected', updated_at = ?" " WHERE id = ?",
            (format_instant(now_utc()), row["id"]),
        )
        store.audit(actor, "adjustment.reject", "billing_adjustment", str(row["code"]))
        return entity.present(adjustment_row(store, code), _ADJUSTMENT_SPEC)


def apply_adjustment(store: Store, actor: str, code: str) -> Payload:
    """Apply an approved adjustment to the period amount.

    Credit reduces what is owed, debit increases it. If the new
    amount is at or below what was already paid, the period closes
    as paid in the same transaction.
    """
    with store.transaction():
        row = adjustment_row(store, code)
        if row["status"] != "approved":
            raise ConflictError(
                f"adjustment {code} is {row['status']}; only approved"
                " adjustments can be applied",
                code="bad_transition",
            )
        period = period_row(store, str(row["period_code"]))
        delta = int(row["amount_cents"]) if row["kind"] == "debit" else -int(row["amount_cents"])
        new_amount = int(period["amount_cents"] or 0) + delta
        settled = new_amount <= int(period["paid_cents"])
        # A debit that lifts the amount above what was paid reopens a
        # paid period; a credit that settles it closes it.
        new_status = "paid" if settled else "invoiced"
        now = format_instant(now_utc())
        store.execute(
            "UPDATE billing_periods SET amount_cents = ?, status = ?,"
            " paid_at = COALESCE(paid_at, ?), updated_at = ? WHERE id = ?",
            (
                new_amount,
                new_status,
                now if settled else None,
                now,
                period["id"],
            ),
        )
        store.execute(
            "UPDATE billing_adjustments SET status = 'applied', applied_at = ?,"
            " updated_at = ? WHERE id = ?",
            (now, now, row["id"]),
        )
        store.audit(
            actor,
            "adjustment.apply",
            "billing_adjustment",
            str(row["code"]),
            f"period {row['period_code']} amount_cents={new_amount}",
        )
        result = entity.present(adjustment_row(store, code), _ADJUSTMENT_SPEC)
        result["period_amount_cents"] = new_amount
        result["period_status"] = new_status
        result["outstanding_cents"] = max(0, new_amount - int(period["paid_cents"]))
        return result


def get_adjustment(store: Store, code: str) -> Payload:
    return entity.present(adjustment_row(store, code), _ADJUSTMENT_SPEC)


list_adjustments = entity.lister(
    "list_adjustments",
    _ADJUSTMENT_SELECT,
    _ADJUSTMENT_SPEC,
    "billing_adjustments.created_at, billing_adjustments.code",
    (
        ("billing_period_code", "billing_periods.code", validate.optional_code),
        (
            "status",
            "billing_adjustments.status",
            validate.choice_filter(ADJUSTMENT_STATUSES, "status"),
        ),
    ),
)


def dispute_summary(store: Store) -> Payload:
    """Open dispute exposure: count and cents still contested."""
    rows = store.fetch_all(
        "SELECT status, COUNT(*) AS n, SUM(disputed_cents) AS cents"
        " FROM settlement_disputes GROUP BY status ORDER BY status"
    )
    by_status = {
        str(row["status"]): {"disputes": int(row["n"]), "disputed_cents": int(row["cents"] or 0)}
        for row in rows
    }
    open_cents = sum(
        by_status.get(status, {}).get("disputed_cents", 0) for status in ("open", "under_review")
    )
    return {
        "by_status": by_status,
        "open_disputed_cents": open_cents,
        "open_disputed_usd": format_cents(open_cents),
    }
