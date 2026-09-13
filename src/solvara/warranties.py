"""Asset warranties and claims against them.

A warranty is cover with dates and a money limit; a claim is a
request against that cover that must be submitted while the warranty
runs, decided by a second person, and settled within the remaining
limit. Remaining cover is computed from approved and settled claims,
so the limit is a real budget rather than a note on the contract.
Expiring-cover reporting surfaces warranties ending soon with their
unused limit, which is when claims should be filed, not after.
"""

from __future__ import annotations  # noqa: I001


from solvara import entity, validate
from solvara.entity_lifecycle import transition_binder
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import now_stamp, parse_day
from solvara.units import require_positive

from solvara.warranties_records import (
    WARRANTY_KINDS as WARRANTY_KINDS,
    CLAIM_STATUSES as CLAIM_STATUSES,
    _WARRANTY_SELECT as _WARRANTY_SELECT,
    _WARRANTY_SPEC as _WARRANTY_SPEC,
    warranty_row as warranty_row,
    add_warranty as add_warranty,
    void_warranty as void_warranty,
    _committed_cents as _committed_cents,
    _present_warranty as _present_warranty,
    get_warranty as get_warranty,
    list_warranties as list_warranties,
    expiring_warranties as expiring_warranties,
)


_CLAIM_SELECT = (
    "SELECT warranty_claims.*, warranties.code AS warranty_code,"
    " assets.code AS asset_code, faults.code AS fault_code"
    " FROM warranty_claims"
    " JOIN warranties ON warranties.id = warranty_claims.warranty_id"
    " JOIN assets ON assets.id = warranties.asset_id"
    " LEFT JOIN faults ON faults.id = warranty_claims.fault_id"
)
_CLAIM_SPEC: entity.Spec = (
    "code",
    ("warranty", "warranty_code"),
    ("asset", "asset_code"),
    ("fault", "fault_code"),
    "title",
    "status",
    "claimed_cents",
    entity.cents_field("claimed_usd", "claimed_cents"),
    "approved_cents",
    "submitted_by",
    "decided_by",
    "decision_note",
)
claim_row = entity.row_lookup(_CLAIM_SELECT, "warranty_claims", "warranty claim")
_move = transition_binder(
    claim_row,
    spec=_CLAIM_SPEC,
    table="warranty_claims",
    label="claim",
    entity="warranty_claim",
)


def add_claim(
    store: Store,
    actor: str,
    *,
    code: str,
    warranty_code: str,
    title: str,
    claimed_cents: int,
    fault_code: str | None = None,
) -> Payload:
    code = validate.require_code(code)
    title = validate.require_name(title, "title")
    require_positive(claimed_cents, "claimed")
    stamp = now_stamp()
    with store.transaction():
        warranty = warranty_row(store, warranty_code)
        if warranty["status"] != "active":
            raise ConflictError(f"warranty {warranty_code} is void", code="warranty_void")
        fault_id = entity.optional_fault_id(store, fault_code)
        entity.require_unique_code(store, "warranty_claims", code, "warranty claim")
        store.execute(
            "INSERT INTO warranty_claims(code, warranty_id, fault_id, title, status,"
            " claimed_cents, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, 'draft', ?, ?, ?)",
            (code, warranty["id"], fault_id, title, claimed_cents, stamp, stamp),
        )
        store.audit(actor, "claim.add", "warranty_claim", code, f"on {warranty_code}")
        return entity.present(claim_row(store, code), _CLAIM_SPEC)


def submit_claim(store: Store, actor: str, code: str, *, on: str) -> Payload:
    """Submit inside the warranty window and within remaining cover."""
    day = parse_day(on, "on")
    with store.transaction():
        row = claim_row(store, code)
        if row["status"] != "draft":
            raise ConflictError(
                f"claim {code} is {row['status']}, not draft", code="bad_transition"
            )
        warranty = warranty_row(store, str(row["warranty_code"]))
        if not (parse_day(str(warranty["starts_on"])) <= day < parse_day(str(warranty["ends_on"]))):
            raise ConflictError(
                f"claim date {day} is outside warranty {warranty['code']}"
                f" cover {warranty['starts_on']}..{warranty['ends_on']}",
                code="outside_cover",
            )
        limit = warranty["claim_limit_cents"]
        if limit is not None:
            remaining = int(limit) - _committed_cents(store, int(warranty["id"]))
            if int(row["claimed_cents"]) > remaining:
                raise ConflictError(
                    f"claimed {row['claimed_cents']} cents exceeds remaining"
                    f" cover {remaining} cents",
                    code="exceeds_cover",
                )
        store.execute(
            "UPDATE warranty_claims SET status = 'submitted', submitted_by = ?,"
            " updated_at = ? WHERE id = ?",
            (actor, now_stamp(), row["id"]),
        )
        store.audit(actor, "claim.submit", "warranty_claim", str(row["code"]))
        return entity.present(claim_row(store, code), _CLAIM_SPEC)


def decide_claim(
    store: Store,
    actor: str,
    code: str,
    *,
    approve: bool,
    approved_cents: int | None = None,
    note: str = "",
) -> Payload:
    note = validate.optional_text(note, "note")
    with store.transaction():
        row = claim_row(store, code)
        if row["status"] != "submitted":
            raise ConflictError(
                f"claim {code} is {row['status']}, not submitted",
                code="bad_transition",
            )
        entity.require_second_person(
            row["submitted_by"], actor, "the submitter cannot decide their own claim"
        )
        granted: int | None = None
        if approve:
            granted = int(row["claimed_cents"]) if approved_cents is None else approved_cents
            if granted < 0 or granted > int(row["claimed_cents"]):
                raise ValidationError(
                    "approved amount must be between zero and the claimed amount",
                    code="bad_amount",
                )
            warranty = warranty_row(store, str(row["warranty_code"]))
            limit = warranty["claim_limit_cents"]
            if limit is not None:
                remaining = int(limit) - _committed_cents(store, int(warranty["id"]))
                if granted > remaining:
                    raise ConflictError(
                        f"approved {granted} cents exceeds remaining cover" f" {remaining} cents",
                        code="exceeds_cover",
                    )
        store.execute(
            "UPDATE warranty_claims SET status = ?, approved_cents = ?,"
            " decided_by = ?, decision_note = ?, updated_at = ? WHERE id = ?",
            (
                "approved" if approve else "rejected",
                granted,
                actor,
                note,
                now_stamp(),
                row["id"],
            ),
        )
        store.audit(
            actor,
            "claim.decide",
            "warranty_claim",
            str(row["code"]),
            "approved" if approve else "rejected",
        )
        return entity.present(claim_row(store, code), _CLAIM_SPEC)


def _move_claim(
    store: Store, actor: str, code: str, target: str, allowed: tuple[str, ...]
) -> Payload:
    return _move(
        store,
        actor,
        code,
        allowed_from=allowed,
        target=target,
        audit_action=f"claim.{target}",
    )


def settle_claim(store: Store, actor: str, code: str) -> Payload:
    return _move_claim(store, actor, code, "settled", ("approved",))


def withdraw_claim(store: Store, actor: str, code: str) -> Payload:
    return _move_claim(store, actor, code, "withdrawn", ("draft", "submitted"))


get_claim = entity.presenter(claim_row, _CLAIM_SPEC)


list_claims = entity.lister(
    "list_claims",
    _CLAIM_SELECT,
    _CLAIM_SPEC,
    "warranty_claims.created_at, warranty_claims.code",
    (
        ("warranty_code", "warranties.code", validate.optional_code),
        ("asset_code", "assets.code", validate.optional_code),
        (
            "status",
            "warranty_claims.status",
            validate.choice_filter(CLAIM_STATUSES, "status"),
        ),
    ),
)
