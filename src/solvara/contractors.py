"""Contractors and their assignment to work orders.

A contractor is an external firm (OEM, EPC, O&M provider, specialist
or general) with day/hourly rates, an insurance expiry and an operator
rating. Only active contractors may be assigned work or incur actual
costs (see ``costing.py``); suspension pauses new work without erasing
history, termination is final and refused while assignments are open.
Assignments link a contractor to a work order without altering the
shipped work-order table, and one contractor cannot hold overlapping
active assignments on the same work order.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta

from solvara import entity, sqlident, validate, validity
from solvara.entity_lifecycle import (
    ACTIVE_SUSPENDED_LIFECYCLE,
    ACTIVE_SUSPENDED_STATUSES,
)
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_stamp, parse_day
from solvara.units import optional_bp, require_non_negative

CONTRACTOR_KINDS = ("oem", "epc", "om_provider", "specialist", "general")
CONTRACTOR_STATUSES = ACTIVE_SUSPENDED_STATUSES
CONTRACTOR_TRANSITIONS = ACTIVE_SUSPENDED_LIFECYCLE
ASSIGNMENT_ROLES = ("lead", "support", "specialist", "supervisor")
ASSIGNMENT_STATUSES = ("active", "completed", "cancelled")
_UPDATABLE = frozenset(
    {
        "contact_email",
        "day_rate_cents",
        "hourly_rate_cents",
        "insurance_expiry_on",
        "rating_bp",
        "updated_at",
    }
)

_SELECT = "SELECT contractors.* FROM contractors"
_SPEC: entity.Spec = (
    "code",
    "name",
    "kind",
    "contact_email",
    "status",
    "day_rate_cents",
    entity.cents_field("day_rate_usd", "day_rate_cents"),
    "hourly_rate_cents",
    entity.cents_field("hourly_rate_usd", "hourly_rate_cents"),
    "insurance_expiry_on",
    "rating_bp",
)
contractor_row = entity.row_lookup(_SELECT, "contractors", "contractor")


def _email(text: str | None) -> str:
    """Loose contact-email check: one @, dotted domain, no spaces."""
    cleaned = validate.optional_text(text, "contact_email", max_len=160)
    if not cleaned:
        return ""
    local, at, domain = cleaned.partition("@")
    if not at or not local or "." not in domain or " " in cleaned or "@" in domain:
        raise ValidationError(f"contact_email is not an email address: {text!r}", code="bad_email")
    return cleaned


def _rating(rating_bp: int | None) -> int | None:
    return optional_bp(rating_bp, "rating", code="bad_rating")


def add_contractor(
    store: Store,
    actor: str,
    *,
    code: str,
    kind: str,
    name: str,
    contact_email: str | None = None,
    day_rate_cents: int = 0,
    hourly_rate_cents: int = 0,
    insurance_expiry_on: str | None = None,
    rating_bp: int | None = None,
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name, "name", max_len=120)
    kind = validate.require_choice(kind, CONTRACTOR_KINDS, "kind")
    email = _email(contact_email)
    require_non_negative(day_rate_cents, "day_rate")
    require_non_negative(hourly_rate_cents, "hourly_rate")
    expiry = parse_day(insurance_expiry_on, "insurance_expiry_on") if insurance_expiry_on else None
    rating = _rating(rating_bp)
    with store.transaction():
        return entity.create_row(
            store,
            actor,
            table="contractors",
            label="contractor",
            values={
                "code": code,
                "name": name,
                "kind": kind,
                "contact_email": email,
                "status": "active",
                "day_rate_cents": day_rate_cents,
                "hourly_rate_cents": hourly_rate_cents,
                "insurance_expiry_on": expiry.isoformat() if expiry else None,
                "rating_bp": rating,
            },
            audit_action="contractor.add",
            entity="contractor",
            detail=kind,
            present_row=lambda s, c: _present(s, contractor_row(s, c)),
        )


def _present(store: Store, row: Row) -> Payload:
    result = entity.present(row, _SPEC)
    counts = store.fetch_one(
        "SELECT (SELECT COUNT(*) FROM work_assignments"
        " WHERE contractor_id = ? AND status = 'active') AS open_assignments,"
        " (SELECT COALESCE(SUM(amount_cents), 0) FROM cost_entries"
        " WHERE contractor_id = ? AND status = 'approved') AS approved_cents",
        (row["id"], row["id"]),
    )
    result["open_assignments"] = int(counts["open_assignments"]) if counts else 0
    result["approved_cents"] = int(counts["approved_cents"]) if counts else 0
    return result


def get_contractor(store: Store, code: str) -> Payload:
    return _present(store, contractor_row(store, code))


def list_contractors(
    store: Store, *, kind: str | None = None, status: str | None = None
) -> list[Payload]:
    rows = entity.list_filtered(
        store,
        _SELECT,
        ("code",),  # codes only; full presentation enriches per row below
        "contractors.code",
        (
            ("contractors.kind", validate.optional_choice(kind, CONTRACTOR_KINDS, "kind")),
            ("contractors.status", validate.optional_choice(status, CONTRACTOR_STATUSES, "status")),
        ),
    )
    return [get_contractor(store, str(row["code"])) for row in rows]


def _set_contractor_status_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target != "terminated":
            return
        open_row = store.fetch_one(
            "SELECT code FROM work_assignments WHERE contractor_id = ?"
            " AND status = 'active' LIMIT 1",
            (row["id"],),
        )
        if open_row is not None:
            raise ConflictError(
                f"contractor {code} has open assignment {open_row['code']}"
                " and cannot be terminated",
                code="open_assignments",
            )

    return guard


set_contractor_status = entity.status_setter(
    CONTRACTOR_STATUSES,
    table="contractors",
    label="contractor",
    lookup=contractor_row,
    transitions=CONTRACTOR_TRANSITIONS,
    audit_action="contractor.status",
    entity="contractor",
    present_row=lambda s, c, before: _present(s, contractor_row(s, c)),
    guard_factory=_set_contractor_status_guard,
)


def update_contractor(
    store: Store,
    actor: str,
    code: str,
    *,
    contact_email: str | None = None,
    day_rate_cents: int | None = None,
    hourly_rate_cents: int | None = None,
    insurance_expiry_on: str | None = None,
    rating_bp: int | None = None,
    clear_insurance: bool = False,
    clear_rating: bool = False,
) -> Payload:
    """Amend rates/contact/insurance/rating; terminated rows are frozen."""
    changes: dict[str, object] = {}
    if contact_email is not None:
        changes["contact_email"] = _email(contact_email)
    for field, value in (
        ("day_rate_cents", day_rate_cents),
        ("hourly_rate_cents", hourly_rate_cents),
    ):
        if value is not None:
            changes[field] = require_non_negative(value, field.removesuffix("_cents"))
    if insurance_expiry_on is not None:
        changes["insurance_expiry_on"] = parse_day(
            insurance_expiry_on, "insurance_expiry_on"
        ).isoformat()
    if rating_bp is not None:
        changes["rating_bp"] = _rating(rating_bp)
    if clear_insurance:
        changes["insurance_expiry_on"] = None
    if clear_rating:
        changes["rating_bp"] = None
    if not changes:
        raise ValidationError("nothing to update: supply at least one field", code="no_changes")
    with store.transaction():
        row = contractor_row(store, code)
        if row["status"] == "terminated":
            raise ConflictError(f"contractor {code} is terminated", code="contractor_terminated")
        store.execute(
            sqlident.update_by_id_sql(
                "contractors", [*changes, "updated_at"], allowed_columns=_UPDATABLE
            ),
            (*changes.values(), now_stamp(), row["id"]),
        )
        store.audit(actor, "contractor.update", "contractor", code, ",".join(sorted(changes)))
        return _present(store, contractor_row(store, code))


def expiring_insurance(store: Store, *, as_of: str, within_days: int = 90) -> Payload:
    """Live contractors whose insurance expires soon or already has."""
    validity.require_within_days(within_days)
    day = parse_day(as_of, "as_of")
    horizon = day + timedelta(days=within_days)
    rows = store.fetch_all(
        f"{_SELECT} WHERE status != 'terminated' AND insurance_expiry_on IS NOT NULL"
        " AND insurance_expiry_on <= ? ORDER BY insurance_expiry_on, code",
        (horizon.isoformat(),),
    )
    items: list[Payload] = []
    for row in rows:
        expiry = parse_day(str(row["insurance_expiry_on"]))
        item = _present(store, row)
        item["days_remaining"] = (expiry - day).days
        item["expired"] = expiry < day
        items.append(item)
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "count": len(items),
        "expired_count": sum(1 for item in items if item["expired"]),
        "contractors": items,
    }
