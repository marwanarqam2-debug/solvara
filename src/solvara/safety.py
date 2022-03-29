"""Safety permits (lockout/tagout) and inspections.

A permit cannot be issued by its requester, only one permit may be
active per asset, and an asset with an active permit cannot return to
operating status through the asset lifecycle.
"""

from __future__ import annotations

from solvara.assets import get_asset_row
from solvara.entity import (
    Spec,
    asset_entity_row,
    lister,
    present,
    require_unique_code,
)
from solvara.errors import ConflictError, NotFoundError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc, parse_instant
from solvara.validate import (
    optional_code,
    optional_text,
    require_choice,
    require_code,
    require_name,
)

PERMIT_STATUSES = ("requested", "issued", "active", "released", "cancelled")
INSPECTION_RESULTS = ("pass", "conditional", "fail")

_PERMIT_SPEC: Spec = (
    ("code", "code"),
    ("work_order", "work_order_code"),
    ("asset", "asset_code"),
    ("status", "status"),
    ("requested_by", "requested_by"),
    ("issued_by", "issued_by"),
    ("lock_holder", "lock_holder"),
    ("issued_at", "issued_at"),
    ("expires_at", "expires_at"),
    ("released_at", "released_at"),
)


def _present_permit(row: Row) -> Payload:
    return present(row, _PERMIT_SPEC)


def _permitasset_entity_row(store: Store, code: str) -> Row:
    row = store.fetch_one(
        "SELECT permits.*, assets.code AS asset_code, work_orders.code AS work_order_code"
        " FROM permits JOIN assets ON assets.id = permits.asset_id"
        " JOIN work_orders ON work_orders.id = permits.work_order_id"
        " WHERE permits.code = ?",
        (require_code(code),),
    )
    if row is None:
        raise NotFoundError(f"permit not found: {code}", code="permit_not_found")
    return row


def request_permit(store: Store, actor: str, *, code: str, work_order_code: str) -> Payload:
    code = require_code(code)
    now = format_instant(now_utc())
    with store.transaction():
        work = asset_entity_row(store, "work_orders", work_order_code, "work_order")
        if work["status"] in ("completed", "cancelled"):
            raise ConflictError(
                f"work order {work_order_code} is {work['status']}", code="work_closed"
            )
        require_unique_code(store, "permits", code, "permit")
        store.execute(
            "INSERT INTO permits(code, work_order_id, asset_id, status, requested_by,"
            " created_at, updated_at) VALUES (?, ?, ?, 'requested', ?, ?, ?)",
            (code, work["id"], work["asset_id"], actor, now, now),
        )
        store.audit(actor, "permit.request", "permit", code, f"for {work_order_code}")
        return _present_permit(_permitasset_entity_row(store, code))


def issue_permit(
    store: Store, actor: str, code: str, *, lock_holder: str, expires_at: str
) -> Payload:
    lock_holder = require_name(lock_holder, "lock_holder", max_len=80)
    expires = parse_instant(expires_at, "expires_at")
    if expires <= now_utc():
        raise ValidationError("permit expiry must be in the future", code="bad_period")
    with store.transaction():
        row = _permitasset_entity_row(store, code)
        if row["status"] != "requested":
            raise ConflictError(
                f"permit {code} is {row['status']}, not requested", code="bad_transition"
            )
        if row["requested_by"] == actor:
            raise ConflictError(
                "the requester cannot issue their own permit", code="segregation_of_duties"
            )
        store.execute(
            "UPDATE permits SET status = 'issued', issued_by = ?, lock_holder = ?,"
            " issued_at = ?, expires_at = ?, updated_at = ? WHERE id = ?",
            (
                actor,
                lock_holder,
                format_instant(now_utc()),
                format_instant(expires),
                format_instant(now_utc()),
                row["id"],
            ),
        )
        store.audit(actor, "permit.issue", "permit", str(row["code"]), f"holder {lock_holder}")
        return _present_permit(_permitasset_entity_row(store, code))


def _permit_transition(
    store: Store, actor: str, code: str, *, from_status: str, to_status: str, action: str
) -> Payload:
    with store.transaction():
        row = _permitasset_entity_row(store, code)
        if row["status"] != from_status:
            raise ConflictError(
                f"permit {code} is {row['status']}, not {from_status}", code="bad_transition"
            )
        if to_status == "active":
            clash = store.fetch_one(
                "SELECT code FROM permits WHERE asset_id = ? AND status = 'active' AND id != ?",
                (row["asset_id"], row["id"]),
            )
            if clash is not None:
                raise ConflictError(
                    f"asset already has active permit {clash['code']}", code="permit_clash"
                )
            if row["expires_at"] and parse_instant(str(row["expires_at"])) <= now_utc():
                raise ConflictError(f"permit {code} has expired", code="permit_expired")
        store.execute(
            "UPDATE permits SET status = ?, updated_at = ?,"
            " released_at = CASE WHEN ? = 'released' THEN ? ELSE released_at END WHERE id = ?",
            (to_status, format_instant(now_utc()), to_status, format_instant(now_utc()), row["id"]),
        )
        store.audit(actor, action, "permit", str(row["code"]))
        return _present_permit(_permitasset_entity_row(store, code))


def activate_permit(store: Store, actor: str, code: str) -> Payload:
    """Apply the lock: issued -> active."""
    return _permit_transition(
        store, actor, code, from_status="issued", to_status="active", action="permit.activate"
    )


def release_permit(store: Store, actor: str, code: str) -> Payload:
    return _permit_transition(
        store, actor, code, from_status="active", to_status="released", action="permit.release"
    )


def cancel_permit(store: Store, actor: str, code: str) -> Payload:
    with store.transaction():
        row = _permitasset_entity_row(store, code)
        if row["status"] not in ("requested", "issued"):
            raise ConflictError(
                f"permit {code} is {row['status']} and cannot be cancelled",
                code="bad_transition",
            )
        store.execute(
            "UPDATE permits SET status = 'cancelled', updated_at = ? WHERE id = ?",
            (format_instant(now_utc()), row["id"]),
        )
        store.audit(actor, "permit.cancel", "permit", str(row["code"]))
        return _present_permit(_permitasset_entity_row(store, code))


list_permits = lister(
    "list_permits",
    "SELECT permits.*, assets.code AS asset_code, work_orders.code AS work_order_code"
    " FROM permits JOIN assets ON assets.id = permits.asset_id"
    " JOIN work_orders ON work_orders.id = permits.work_order_id",
    _PERMIT_SPEC,
    "permits.code",
    (("asset_code", "assets.code", optional_code),),
)


def active_permit_for_asset(store: Store, asset_id: int) -> Row | None:
    return store.fetch_one(
        "SELECT code FROM permits WHERE asset_id = ? AND status = 'active'", (asset_id,)
    )


def add_inspection(
    store: Store,
    actor: str,
    *,
    code: str,
    asset_code: str,
    at: str,
    inspector: str,
    result: str,
    score_bp: int | None = None,
    findings: str = "",
) -> Payload:
    code = require_code(code)
    moment = parse_instant(at, "at")
    inspector = require_name(inspector, "inspector", max_len=80)
    result = require_choice(result, INSPECTION_RESULTS, "result")
    if score_bp is not None and not 0 <= score_bp <= 10_000:
        raise ValidationError("score must be 0-10000 basis points", code="bad_score")
    if result == "fail" and not findings.strip():
        raise ValidationError("a failed inspection requires findings", code="note_required")
    with store.transaction():
        asset = get_asset_row(store, asset_code)
        require_unique_code(store, "inspections", code, "inspection")
        store.execute(
            "INSERT INTO inspections(code, asset_id, at, inspector, result, score_bp,"
            " findings, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                asset["id"],
                format_instant(moment),
                inspector,
                result,
                score_bp,
                optional_text(findings, "findings"),
                format_instant(now_utc()),
            ),
        )
        store.audit(actor, "inspection.add", "inspection", code, f"{result} on {asset_code}")
        return present(asset_entity_row(store, "inspections", code, "inspection"), _INSPECTION_SPEC)


_INSPECTION_SPEC: Spec = (
    ("code", "code"),
    ("asset_code", "asset_code"),
    ("at", "at"),
    ("inspector", "inspector"),
    ("result", "result"),
    ("score_bp", "score_bp"),
    ("findings", "findings"),
)


list_inspections = lister(
    "list_inspections",
    "SELECT inspections.*, assets.code AS asset_code FROM inspections"
    " JOIN assets ON assets.id = inspections.asset_id",
    _INSPECTION_SPEC,
    "inspections.at",
    (("asset_code", "assets.code", optional_code),),
)
