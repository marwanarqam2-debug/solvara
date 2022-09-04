"""Claims against insurance policies.

A claim is drafted, submitted inside the policy window, and decided
by a second person. Approval states a gross amount no larger than
the amount claimed; the policy deductible is then applied to it, and
the resulting net payable — what the insurer actually pays — must
fit inside the cover limit remaining after earlier approved and
settled claims. Ageing reporting buckets open claims so submitted
claims do not sit undecided past ninety days unnoticed.
"""

from __future__ import annotations

from solvara import entity, validate, validity
from solvara.errors import ConflictError, ValidationError
from solvara.insurance import net_committed_cents, policy_row
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc, parse_day
from solvara.units import format_cents, require_positive

CLAIM_STATUSES = ("draft", "submitted", "approved", "rejected", "settled", "withdrawn")

_SELECT = (
    "SELECT insurance_claims.*, insurance_policies.code AS policy_code,"
    " insurance_policies.kind AS policy_kind,"
    " insurance_policies.insurer AS insurer"
    " FROM insurance_claims"
    " JOIN insurance_policies ON insurance_policies.id = insurance_claims.policy_id"
)
_SPEC: entity.Spec = (
    "code",
    ("policy", "policy_code"),
    ("policy_kind", "policy_kind"),
    "insurer",
    "incident_ref",
    "title",
    "status",
    "claimed_cents",
    ("claimed_usd", lambda r: format_cents(int(r["claimed_cents"]))),
    "approved_cents",
    "deductible_cents",
    "net_payable_cents",
    (
        "net_payable_usd",
        lambda r: format_cents(int(r["net_payable_cents"]))
        if r["net_payable_cents"] is not None
        else None,
    ),
    "created_by",
    "submitted_by",
    "submitted_on",
    "decided_by",
    "decided_on",
    "decision_note",
    "settled_on",
)
claim_row = entity.row_lookup(_SELECT, "insurance_claims", "insurance claim")


def add_claim(
    store: Store,
    actor: str,
    *,
    code: str,
    policy_code: str,
    title: str,
    claimed_cents: int,
    incident_ref: str = "",
) -> Payload:
    code = validate.require_code(code)
    title = validate.require_name(title, "title")
    require_positive(claimed_cents, "claimed")
    incident_ref = validate.optional_text(incident_ref, "incident_ref", max_len=80)
    stamp = format_instant(now_utc())
    with store.transaction():
        policy = policy_row(store, policy_code)
        if policy["status"] != "active":
            raise ConflictError(
                f"policy {policy_code} is {policy['status']}; no new claims",
                code="policy_closed",
            )
        entity.require_unique_code(store, "insurance_claims", code, "insurance claim")
        store.execute(
            "INSERT INTO insurance_claims(code, policy_id, incident_ref, title,"
            " status, claimed_cents, created_by, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, 'draft', ?, ?, ?, ?)",
            (code, policy["id"], incident_ref, title, claimed_cents, actor, stamp, stamp),
        )
        store.audit(actor, "insclaim.add", "insurance_claim", code, f"on {policy_code}")
        return entity.present(claim_row(store, code), _SPEC)


def _remaining_cents(store: Store, policy_id: int, limit_cents: int) -> int:
    return limit_cents - net_committed_cents(store, policy_id)


def submit_claim(store: Store, actor: str, code: str, *, on: str) -> Payload:
    """Submit inside the policy window with net exposure inside the limit."""
    day = parse_day(on, "on")
    with store.transaction():
        row = claim_row(store, code)
        if row["status"] != "draft":
            raise ConflictError(
                f"insurance claim {code} is {row['status']}, not draft",
                code="bad_transition",
            )
        policy = policy_row(store, str(row["policy_code"]))
        if policy["status"] != "active":
            raise ConflictError(
                f"policy {policy['code']} is {policy['status']}", code="policy_closed"
            )
        if not validity.in_window(
            parse_day(str(policy["starts_on"])), parse_day(str(policy["ends_on"])), day
        ):
            raise ConflictError(
                f"claim date {day} is outside policy {policy['code']} cover"
                f" {policy['starts_on']}..{policy['ends_on']}",
                code="outside_cover",
            )
        exposure = max(0, int(row["claimed_cents"]) - int(policy["deductible_cents"]))
        remaining = _remaining_cents(store, int(policy["id"]), int(policy["cover_limit_cents"]))
        if exposure > remaining:
            raise ConflictError(
                f"net exposure {exposure} cents exceeds remaining cover"
                f" {remaining} cents on {policy['code']}",
                code="exceeds_cover_limit",
            )
        store.execute(
            "UPDATE insurance_claims SET status = 'submitted', submitted_by = ?,"
            " submitted_on = ?, updated_at = ? WHERE id = ?",
            (actor, day.isoformat(), format_instant(now_utc()), row["id"]),
        )
        store.audit(actor, "insclaim.submit", "insurance_claim", code, f"on {day}")
        return entity.present(claim_row(store, code), _SPEC)


def _approval_terms(
    store: Store,
    row: Row,
    approved_cents: int | None,
) -> tuple[int, int, int]:
    """Gross approval, deductible applied and net payable for a claim.

    The gross amount defaults to the amount claimed and may not exceed
    it; the net payable after the policy deductible must fit inside
    the cover limit remaining after earlier approved/settled claims.
    """
    claimed = int(row["claimed_cents"])
    granted = claimed if approved_cents is None else approved_cents
    if not 0 <= granted <= claimed:
        raise ValidationError(
            "approved amount must be between zero and the claimed amount",
            code="bad_amount",
        )
    policy = policy_row(store, str(row["policy_code"]))
    deductible_applied = min(int(policy["deductible_cents"]), granted)
    net_payable = granted - deductible_applied
    remaining = _remaining_cents(store, int(policy["id"]), int(policy["cover_limit_cents"]))
    if net_payable > remaining:
        raise ConflictError(
            f"net payable {net_payable} cents exceeds remaining cover"
            f" {remaining} cents on {policy['code']}",
            code="exceeds_cover_limit",
        )
    return granted, deductible_applied, net_payable


def decide_claim(
    store: Store,
    actor: str,
    code: str,
    *,
    approve: bool,
    on: str,
    approved_cents: int | None = None,
    note: str = "",
) -> Payload:
    """Approve (gross, deductible applied) or reject a submitted claim."""
    day = parse_day(on, "on")
    note = validate.optional_text(note, "note")
    with store.transaction():
        row = claim_row(store, code)
        if row["status"] != "submitted":
            raise ConflictError(
                f"insurance claim {code} is {row['status']}, not submitted",
                code="bad_transition",
            )
        if row["submitted_by"] == actor:
            raise ConflictError(
                "the submitter cannot decide their own insurance claim",
                code="segregation_of_duties",
            )
        if day < parse_day(str(row["submitted_on"])):
            raise ValidationError(
                "decision date cannot precede the submission date", code="bad_date_order"
            )
        terms: tuple[int | None, int | None, int | None] = (
            _approval_terms(store, row, approved_cents) if approve else (None, None, None)
        )
        store.execute(
            "UPDATE insurance_claims SET decided_by = ?, decided_on = ?,"
            " decision_note = ?, status = ?, approved_cents = ?,"
            " deductible_cents = ?, net_payable_cents = ?, updated_at = ?"
            " WHERE id = ?",
            (
                actor,
                day.isoformat(),
                note,
                "approved" if approve else "rejected",
                *terms,
                format_instant(now_utc()),
                row["id"],
            ),
        )
        detail = f"approved net {terms[2]} cents" if approve else "rejected"
        store.audit(actor, "insclaim.decide", "insurance_claim", code, detail)
        return entity.present(claim_row(store, code), _SPEC)


def _close_claim(
    store: Store,
    actor: str,
    code: str,
    *,
    target: str,
    allowed_from: tuple[str, ...],
    settled_on: str | None = None,
) -> Payload:
    """Settle or withdraw a claim, recording the settlement date if any."""
    with store.transaction():
        row = claim_row(store, code)
        entity.require_status_change("insurance claim", code, str(row["status"]), target)
        if row["status"] not in allowed_from:
            raise ConflictError(
                f"insurance claim {code} is {row['status']}, not" f" {' or '.join(allowed_from)}",
                code="bad_transition",
            )
        if (
            settled_on is not None
            and row["decided_on"]
            and parse_day(settled_on, "on") < parse_day(str(row["decided_on"]))
        ):
            raise ValidationError(
                "settlement date cannot precede the decision date",
                code="bad_date_order",
            )
        store.execute(
            "UPDATE insurance_claims SET status = ?, settled_on = ?,"
            " updated_at = ? WHERE id = ?",
            (target, settled_on, format_instant(now_utc()), row["id"]),
        )
        store.audit(actor, f"insclaim.{target}", "insurance_claim", code)
        return entity.present(claim_row(store, code), _SPEC)


def settle_claim(store: Store, actor: str, code: str, *, on: str | None = None) -> Payload:
    settled_on = parse_day(on, "on").isoformat() if on else None
    return _close_claim(
        store,
        actor,
        code,
        target="settled",
        allowed_from=("approved",),
        settled_on=settled_on,
    )


def withdraw_claim(store: Store, actor: str, code: str) -> Payload:
    return _close_claim(store, actor, code, target="withdrawn", allowed_from=("draft", "submitted"))


def get_claim(store: Store, code: str) -> Payload:
    return entity.present(claim_row(store, code), _SPEC)


list_claims = entity.lister(
    "list_claims",
    _SELECT,
    _SPEC,
    "insurance_claims.submitted_on IS NULL, insurance_claims.submitted_on,"
    " insurance_claims.code",
    (
        ("policy_code", "insurance_policies.code", validate.optional_code),
        ("status", "insurance_claims.status", validate.choice_filter(CLAIM_STATUSES, "status")),
    ),
)


def ageing_report(store: Store, *, as_of: str) -> Payload:
    """Open claims bucketed by age; stale submissions flagged.

    Submitted claims age from submission (awaiting a decision),
    approved claims from decision (awaiting settlement). Drafts are
    counted separately; they are not yet the insurer's problem.
    """
    day = parse_day(as_of, "as_of")
    rows = store.fetch_all(
        f"{_SELECT} WHERE insurance_claims.status IN ('draft', 'submitted', 'approved')"
        " ORDER BY insurance_claims.code"
    )
    buckets: dict[str, Payload] = {
        label: {"bucket": label, "claims": 0, "claimed_cents": 0, "net_payable_cents": 0}
        for label in validity.AGE_BUCKETS
    }
    items: list[Payload] = []
    drafts = 0
    for row in rows:
        if row["status"] == "draft":
            drafts += 1
            continue
        since = parse_day(
            str(row["submitted_on"] if row["status"] == "submitted" else row["decided_on"])
        )
        age = (day - since).days
        if age < 0:
            raise ValidationError(
                f"as_of {day} precedes claim {row['code']} activity on {since}",
                code="bad_date_order",
            )
        bucket = buckets[validity.age_bucket(age)]
        bucket["claims"] = int(bucket["claims"]) + 1
        bucket["claimed_cents"] = int(bucket["claimed_cents"]) + int(row["claimed_cents"])
        bucket["net_payable_cents"] = int(bucket["net_payable_cents"]) + int(
            row["net_payable_cents"] or 0
        )
        items.append(
            {
                **entity.present(row, _SPEC),
                "age_days": age,
                "bucket": validity.age_bucket(age),
                "stale": row["status"] == "submitted" and age > 90,
            }
        )
    items.sort(key=lambda item: (-int(item["age_days"]), str(item["code"])))
    return {
        "as_of": day.isoformat(),
        "open_claims": len(items),
        "draft_claims": drafts,
        "stale_count": sum(1 for item in items if item["stale"]),
        "buckets": [buckets[label] for label in validity.AGE_BUCKETS],
        "claims": items,
    }
