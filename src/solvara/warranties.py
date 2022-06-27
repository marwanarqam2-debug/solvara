"""Asset warranties and claims against them.

A warranty is cover with dates and a money limit; a claim is a
request against that cover that must be submitted while the warranty
runs, decided by a second person, and settled within the remaining
limit. Remaining cover is computed from approved and settled claims,
so the limit is a real budget rather than a note on the contract.
Expiring-cover reporting surfaces warranties ending soon with their
unused limit, which is when claims should be filed, not after.
"""

from __future__ import annotations

from datetime import date, timedelta

from solvara import assets, entity, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc, parse_day
from solvara.units import format_cents, require_positive

WARRANTY_KINDS = ("parts", "labour", "full", "performance")
CLAIM_STATUSES = ("draft", "submitted", "approved", "rejected", "settled", "withdrawn")

_WARRANTY_SELECT = (
    "SELECT warranties.*, assets.code AS asset_code, sites.code AS site_code"
    " FROM warranties JOIN assets ON assets.id = warranties.asset_id"
    " JOIN sites ON sites.id = assets.site_id"
)
_WARRANTY_SPEC: entity.Spec = (
    "code",
    ("asset", "asset_code"),
    ("site", "site_code"),
    "provider",
    "kind",
    "starts_on",
    "ends_on",
    "claim_limit_cents",
    "status",
)
warranty_row = entity.row_lookup(_WARRANTY_SELECT, "warranties", "warranty")


def add_warranty(
    store: Store,
    actor: str,
    *,
    code: str,
    asset_code: str,
    provider: str,
    kind: str,
    starts_on: str,
    ends_on: str,
    claim_limit_cents: int | None = None,
) -> Payload:
    code = validate.require_code(code)
    provider = validate.require_name(provider, "provider", max_len=120)
    kind = validate.require_choice(kind, WARRANTY_KINDS, "kind")
    start = parse_day(starts_on, "starts_on")
    end = parse_day(ends_on, "ends_on")
    if end <= start:
        raise ValidationError("ends_on must be after starts_on", code="bad_period")
    if claim_limit_cents is not None:
        require_positive(claim_limit_cents, "claim_limit")
    stamp = format_instant(now_utc())
    with store.transaction():
        asset = assets.get_asset_row(store, asset_code)
        entity.require_unique_code(store, "warranties", code, "warranty")
        store.execute(
            "INSERT INTO warranties(code, asset_id, provider, kind, starts_on,"
            " ends_on, claim_limit_cents, status, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)",
            (
                code,
                asset["id"],
                provider,
                kind,
                start.isoformat(),
                end.isoformat(),
                claim_limit_cents,
                stamp,
                stamp,
            ),
        )
        store.audit(actor, "warranty.add", "warranty", code, f"on {asset_code}")
        return entity.present(warranty_row(store, code), _WARRANTY_SPEC)


def void_warranty(store: Store, actor: str, code: str) -> Payload:
    with store.transaction():
        row = warranty_row(store, code)
        entity.require_status_change("warranty", code, str(row["status"]), "void")
        store.execute(
            "UPDATE warranties SET status = 'void', updated_at = ? WHERE id = ?",
            (format_instant(now_utc()), row["id"]),
        )
        store.audit(actor, "warranty.void", "warranty", str(row["code"]))
        return entity.present(warranty_row(store, code), _WARRANTY_SPEC)


def _committed_cents(store: Store, warranty_id: int) -> int:
    row = store.fetch_one(
        "SELECT COALESCE(SUM(approved_cents), 0) AS cents FROM warranty_claims"
        " WHERE warranty_id = ? AND status IN ('approved', 'settled')",
        (warranty_id,),
    )
    return int(row["cents"] or 0) if row else 0


def _present_warranty(store: Store, row: Row, as_of: date) -> Payload:
    result = entity.present(row, _WARRANTY_SPEC)
    committed = _committed_cents(store, int(row["id"]))
    limit = row["claim_limit_cents"]
    result["committed_cents"] = committed
    result["remaining_cents"] = int(limit) - committed if limit is not None else None
    result["in_force"] = row["status"] == "active" and parse_day(
        str(row["starts_on"])
    ) <= as_of < parse_day(str(row["ends_on"]))
    result["days_remaining"] = max(0, (parse_day(str(row["ends_on"])) - as_of).days)
    return result


def get_warranty(store: Store, code: str, *, as_of: str) -> Payload:
    return _present_warranty(store, warranty_row(store, code), parse_day(as_of, "as_of"))


def list_warranties(
    store: Store,
    *,
    as_of: str,
    asset_code: str | None = None,
    site_code: str | None = None,
) -> list[Payload]:
    day = parse_day(as_of, "as_of")
    asset_filter = validate.require_code(asset_code, "asset") if asset_code else None
    site_filter = validate.require_code(site_code, "site") if site_code else None
    rows = store.fetch_all(
        f"{_WARRANTY_SELECT} WHERE (? IS NULL OR assets.code = ?)"
        " AND (? IS NULL OR sites.code = ?) ORDER BY warranties.ends_on",
        (asset_filter, asset_filter, site_filter, site_filter),
    )
    return [_present_warranty(store, row, day) for row in rows]


def expiring_warranties(store: Store, *, as_of: str, within_days: int = 90) -> Payload:
    """Active cover ending in the window, unused limit stated."""
    if within_days < 0:
        raise ValidationError("within_days must not be negative", code="negative_value")
    day = parse_day(as_of, "as_of")
    limit_day = day + timedelta(days=within_days)
    items = [
        presented
        for presented in list_warranties(store, as_of=as_of)
        if presented["status"] == "active"
        and day <= parse_day(str(presented["ends_on"])) <= limit_day
    ]
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "count": len(items),
        "warranties": items,
    }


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
    ("claimed_usd", lambda r: format_cents(int(r["claimed_cents"]))),
    "approved_cents",
    "submitted_by",
    "decided_by",
    "decision_note",
)
claim_row = entity.row_lookup(_CLAIM_SELECT, "warranty_claims", "warranty claim")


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
    stamp = format_instant(now_utc())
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
            (actor, format_instant(now_utc()), row["id"]),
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
        if row["submitted_by"] == actor:
            raise ConflictError(
                "the submitter cannot decide their own claim",
                code="segregation_of_duties",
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
                format_instant(now_utc()),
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


def _claim_transition(
    store: Store, actor: str, code: str, *, allowed_from: tuple[str, ...], target: str
) -> Payload:
    with store.transaction():
        row = claim_row(store, code)
        if str(row["status"]) not in allowed_from:
            raise ConflictError(
                f"claim {code} is {row['status']} and cannot move to {target}",
                code="bad_transition",
            )
        store.execute(
            "UPDATE warranty_claims SET status = ?, updated_at = ? WHERE id = ?",
            (target, format_instant(now_utc()), row["id"]),
        )
        store.audit(actor, f"claim.{target}", "warranty_claim", str(row["code"]))
        return entity.present(claim_row(store, code), _CLAIM_SPEC)


def settle_claim(store: Store, actor: str, code: str) -> Payload:
    return _claim_transition(store, actor, code, allowed_from=("approved",), target="settled")


def withdraw_claim(store: Store, actor: str, code: str) -> Payload:
    return _claim_transition(
        store, actor, code, allowed_from=("draft", "submitted"), target="withdrawn"
    )


def get_claim(store: Store, code: str) -> Payload:
    return entity.present(claim_row(store, code), _CLAIM_SPEC)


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
