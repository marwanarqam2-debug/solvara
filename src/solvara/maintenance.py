"""Maintenance: work orders, safety permits (lockout/tagout), inspections,
faults and outages.

Safety rules are enforced, not advisory: a work order that requires a
permit cannot start without an active permit on the same asset, a permit
cannot be issued by its requester, completing a work order requires its
permits released, and an asset with an active permit cannot return to
operating status through the asset lifecycle (checked here via
``active_permit_for_asset`` used by the CLI status path in later rounds).
"""

from __future__ import annotations

from solvara.assets import get_asset_row
from solvara.errors import ConflictError, NotFoundError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc, parse_instant, require_period
from solvara.validate import optional_text, require_choice, require_code, require_name

WORK_KINDS = ("preventive", "corrective", "upgrade")
PRIORITIES = ("low", "normal", "high", "critical")
WORK_STATUSES = ("open", "in_progress", "on_hold", "completed", "cancelled")
WORK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("in_progress", "cancelled"),
    "in_progress": ("on_hold", "completed", "cancelled"),
    "on_hold": ("in_progress", "cancelled"),
    "completed": (),
    "cancelled": (),
}
PERMIT_STATUSES = ("requested", "issued", "active", "released", "cancelled")
INSPECTION_RESULTS = ("pass", "conditional", "fail")
SEVERITIES = ("minor", "major", "critical")
FAULT_STATUSES = ("open", "acknowledged", "resolved")
OUTAGE_CAUSES = ("fault", "maintenance", "grid", "weather", "curtailment", "other")


def _row(store: Store, table: str, code: str, label: str) -> Row:
    # Table names come only from the literals at call sites below.
    row = store.fetch_one(
        f"SELECT {table}.*, assets.code AS asset_code FROM {table}"  # noqa: S608
        f" JOIN assets ON assets.id = {table}.asset_id WHERE {table}.code = ?",
        (require_code(code),),
    )
    if row is None:
        raise NotFoundError(f"{label} not found: {code}", code=f"{label}_not_found")
    return row


def _duplicate(store: Store, table: str, code: str, label: str) -> None:
    if store.fetch_one(f"SELECT id FROM {table} WHERE code = ?", (code,)):  # noqa: S608
        raise ConflictError(f"{label} code already exists: {code}", code="duplicate_code")


# --- work orders -------------------------------------------------------


def _present_work(row: Row) -> Payload:
    return {
        "code": row["code"],
        "asset": row["asset_code"],
        "title": row["title"],
        "kind": row["kind"],
        "priority": row["priority"],
        "status": row["status"],
        "requires_permit": bool(row["requires_permit"]),
        "scheduled_start": row["scheduled_start"],
        "scheduled_end": row["scheduled_end"],
        "assigned_to": row["assigned_to"],
        "completed_at": row["completed_at"],
        "completion_note": row["completion_note"],
    }


def add_work_order(
    store: Store,
    actor: str,
    *,
    code: str,
    asset_code: str,
    title: str,
    kind: str = "preventive",
    priority: str = "normal",
    requires_permit: bool = False,
    scheduled_start: str | None = None,
    scheduled_end: str | None = None,
    assigned_to: str = "",
) -> Payload:
    code = require_code(code)
    title = require_name(title, "title")
    kind = require_choice(kind, WORK_KINDS, "kind")
    priority = require_choice(priority, PRIORITIES, "priority")
    start = parse_instant(scheduled_start, "scheduled_start") if scheduled_start else None
    end = parse_instant(scheduled_end, "scheduled_end") if scheduled_end else None
    if start and end:
        require_period(start, end, "scheduled window")
    if end and not start:
        raise ValidationError("scheduled_end requires scheduled_start", code="bad_period")
    now = format_instant(now_utc())
    with store.transaction():
        asset = get_asset_row(store, asset_code)
        if asset["status"] == "decommissioned":
            raise ConflictError(f"asset {asset_code} is decommissioned", code="asset_closed")
        _duplicate(store, "work_orders", code, "work order")
        store.execute(
            "INSERT INTO work_orders(code, asset_id, title, kind, priority, status,"
            " requires_permit, scheduled_start, scheduled_end, assigned_to,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'open', ?, ?, ?, ?, ?, ?)",
            (
                code,
                asset["id"],
                title,
                kind,
                priority,
                1 if requires_permit else 0,
                format_instant(start) if start else None,
                format_instant(end) if end else None,
                optional_text(assigned_to, "assigned_to", max_len=80),
                now,
                now,
            ),
        )
        store.audit(actor, "work.add", "work_order", code, f"on {asset_code}")
        return _present_work(_row(store, "work_orders", code, "work_order"))


def set_work_status(store: Store, actor: str, code: str, status: str, *, note: str = "") -> Payload:
    status = require_choice(status, WORK_STATUSES, "status")
    note = optional_text(note, "note")
    with store.transaction():
        row = _row(store, "work_orders", code, "work_order")
        current = str(row["status"])
        if status == current:
            raise ConflictError(f"work order {code} is already {status}", code="already_in_status")
        if status not in WORK_TRANSITIONS[current]:
            raise ConflictError(
                f"work order {code} cannot move from {current} to {status}",
                code="bad_transition",
            )
        if status == "in_progress" and row["requires_permit"]:
            active = store.fetch_one(
                "SELECT code FROM permits WHERE work_order_id = ? AND status = 'active'",
                (row["id"],),
            )
            if active is None:
                raise ConflictError(
                    f"work order {code} requires an active safety permit before starting",
                    code="permit_required",
                )
        if status == "completed":
            if not note:
                raise ValidationError(
                    "completing a work order requires a note", code="note_required"
                )
            unreleased = store.fetch_one(
                "SELECT code FROM permits WHERE work_order_id = ?"
                " AND status IN ('issued', 'active')",
                (row["id"],),
            )
            if unreleased is not None:
                raise ConflictError(
                    f"permit {unreleased['code']} must be released before completion",
                    code="permit_unreleased",
                )
        store.execute(
            "UPDATE work_orders SET status = ?, updated_at = ?,"
            " completed_at = CASE WHEN ? = 'completed' THEN ? ELSE completed_at END,"
            " completion_note = CASE WHEN ? = 'completed' THEN ? ELSE completion_note END"
            " WHERE id = ?",
            (
                status,
                format_instant(now_utc()),
                status,
                format_instant(now_utc()),
                status,
                note,
                row["id"],
            ),
        )
        store.audit(actor, "work.status", "work_order", str(row["code"]), f"{current}->{status}")
        return _present_work(_row(store, "work_orders", code, "work_order"))


def list_work_orders(
    store: Store, *, asset_code: str | None = None, status: str | None = None
) -> list[Payload]:
    asset_code = require_code(asset_code) if asset_code is not None else None
    status = require_choice(status, WORK_STATUSES, "status") if status is not None else None
    rows = store.fetch_all(
        "SELECT work_orders.*, assets.code AS asset_code FROM work_orders"
        " JOIN assets ON assets.id = work_orders.asset_id"
        " WHERE (? IS NULL OR assets.code = ?) AND (? IS NULL OR work_orders.status = ?)"
        " ORDER BY work_orders.code",
        (asset_code, asset_code, status, status),
    )
    return [_present_work(row) for row in rows]


def get_work_order(store: Store, code: str) -> Payload:
    return _present_work(_row(store, "work_orders", code, "work_order"))


# --- permits -----------------------------------------------------------


def _present_permit(row: Row) -> Payload:
    return {
        "code": row["code"],
        "work_order": row["work_order_code"],
        "asset": row["asset_code"],
        "status": row["status"],
        "requested_by": row["requested_by"],
        "issued_by": row["issued_by"],
        "lock_holder": row["lock_holder"],
        "issued_at": row["issued_at"],
        "expires_at": row["expires_at"],
        "released_at": row["released_at"],
    }


def _permit_row(store: Store, code: str) -> Row:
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
        work = _row(store, "work_orders", work_order_code, "work_order")
        if work["status"] in ("completed", "cancelled"):
            raise ConflictError(
                f"work order {work_order_code} is {work['status']}", code="work_closed"
            )
        _duplicate(store, "permits", code, "permit")
        store.execute(
            "INSERT INTO permits(code, work_order_id, asset_id, status, requested_by,"
            " created_at, updated_at) VALUES (?, ?, ?, 'requested', ?, ?, ?)",
            (code, work["id"], work["asset_id"], actor, now, now),
        )
        store.audit(actor, "permit.request", "permit", code, f"for {work_order_code}")
        return _present_permit(_permit_row(store, code))


def issue_permit(
    store: Store, actor: str, code: str, *, lock_holder: str, expires_at: str
) -> Payload:
    lock_holder = require_name(lock_holder, "lock_holder", max_len=80)
    expires = parse_instant(expires_at, "expires_at")
    if expires <= now_utc():
        raise ValidationError("permit expiry must be in the future", code="bad_period")
    with store.transaction():
        row = _permit_row(store, code)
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
        return _present_permit(_permit_row(store, code))


def _permit_transition(
    store: Store, actor: str, code: str, *, from_status: str, to_status: str, action: str
) -> Payload:
    with store.transaction():
        row = _permit_row(store, code)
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
        return _present_permit(_permit_row(store, code))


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
        row = _permit_row(store, code)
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
        return _present_permit(_permit_row(store, code))


def list_permits(store: Store, *, asset_code: str | None = None) -> list[Payload]:
    asset_code = require_code(asset_code) if asset_code is not None else None
    rows = store.fetch_all(
        "SELECT permits.*, assets.code AS asset_code, work_orders.code AS work_order_code"
        " FROM permits JOIN assets ON assets.id = permits.asset_id"
        " JOIN work_orders ON work_orders.id = permits.work_order_id"
        " WHERE (? IS NULL OR assets.code = ?) ORDER BY permits.code",
        (asset_code, asset_code),
    )
    return [_present_permit(row) for row in rows]


def active_permit_for_asset(store: Store, asset_id: int) -> Row | None:
    return store.fetch_one(
        "SELECT code FROM permits WHERE asset_id = ? AND status = 'active'", (asset_id,)
    )


# --- inspections, faults, outages --------------------------------------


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
        _duplicate(store, "inspections", code, "inspection")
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
        row = _row(store, "inspections", code, "inspection")
        return {
            key: row[key]
            for key in ("code", "asset_code", "at", "inspector", "result", "score_bp", "findings")
        }


def list_inspections(store: Store, *, asset_code: str | None = None) -> list[Payload]:
    asset_code = require_code(asset_code) if asset_code is not None else None
    rows = store.fetch_all(
        "SELECT inspections.*, assets.code AS asset_code FROM inspections"
        " JOIN assets ON assets.id = inspections.asset_id"
        " WHERE (? IS NULL OR assets.code = ?) ORDER BY inspections.at",
        (asset_code, asset_code),
    )
    return [
        {
            key: row[key]
            for key in ("code", "asset_code", "at", "inspector", "result", "score_bp", "findings")
        }
        for row in rows
    ]


def _present_fault(row: Row) -> Payload:
    return {
        "code": row["code"],
        "asset": row["asset_code"],
        "detected_at": row["detected_at"],
        "severity": row["severity"],
        "status": row["status"],
        "description": row["description"],
        "resolved_at": row["resolved_at"],
        "resolution": row["resolution"],
    }


def add_fault(
    store: Store,
    actor: str,
    *,
    code: str,
    asset_code: str,
    detected_at: str,
    severity: str,
    description: str,
) -> Payload:
    code = require_code(code)
    moment = parse_instant(detected_at, "detected_at")
    severity = require_choice(severity, SEVERITIES, "severity")
    description = require_name(description, "description", max_len=500)
    now = format_instant(now_utc())
    with store.transaction():
        asset = get_asset_row(store, asset_code)
        _duplicate(store, "faults", code, "fault")
        store.execute(
            "INSERT INTO faults(code, asset_id, detected_at, severity, status, description,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, 'open', ?, ?, ?)",
            (code, asset["id"], format_instant(moment), severity, description, now, now),
        )
        if asset["status"] == "operating":
            store.execute(
                "UPDATE assets SET status = 'faulted', updated_at = ? WHERE id = ?",
                (now, asset["id"]),
            )
            store.audit(actor, "asset.status", "asset", asset_code, "operating->faulted (fault)")
        store.audit(actor, "fault.add", "fault", code, f"{severity} on {asset_code}")
        return _present_fault(_row(store, "faults", code, "fault"))


def set_fault_status(
    store: Store, actor: str, code: str, status: str, *, resolution: str = ""
) -> Payload:
    status = require_choice(status, FAULT_STATUSES, "status")
    transitions = {
        "open": ("acknowledged", "resolved"),
        "acknowledged": ("resolved",),
        "resolved": (),
    }
    with store.transaction():
        row = _row(store, "faults", code, "fault")
        current = str(row["status"])
        if status not in transitions[current]:
            raise ConflictError(
                f"fault {code} cannot move from {current} to {status}", code="bad_transition"
            )
        if status == "resolved" and not resolution.strip():
            raise ValidationError("resolving a fault requires a resolution", code="note_required")
        store.execute(
            "UPDATE faults SET status = ?, updated_at = ?,"
            " resolved_at = CASE WHEN ? = 'resolved' THEN ? ELSE resolved_at END,"
            " resolution = CASE WHEN ? = 'resolved' THEN ? ELSE resolution END WHERE id = ?",
            (
                status,
                format_instant(now_utc()),
                status,
                format_instant(now_utc()),
                status,
                optional_text(resolution, "resolution"),
                row["id"],
            ),
        )
        store.audit(actor, "fault.status", "fault", str(row["code"]), f"{current}->{status}")
        return _present_fault(_row(store, "faults", code, "fault"))


def list_faults(
    store: Store, *, asset_code: str | None = None, status: str | None = None
) -> list[Payload]:
    asset_code = require_code(asset_code) if asset_code is not None else None
    status = require_choice(status, FAULT_STATUSES, "status") if status is not None else None
    rows = store.fetch_all(
        "SELECT faults.*, assets.code AS asset_code FROM faults"
        " JOIN assets ON assets.id = faults.asset_id"
        " WHERE (? IS NULL OR assets.code = ?) AND (? IS NULL OR faults.status = ?)"
        " ORDER BY faults.detected_at",
        (asset_code, asset_code, status, status),
    )
    return [_present_fault(row) for row in rows]


def _present_outage(row: Row) -> Payload:
    return {
        "code": row["code"],
        "asset": row["asset_code"],
        "starts_at": row["starts_at"],
        "ends_at": row["ends_at"],
        "cause": row["cause"],
        "planned": bool(row["planned"]),
        "note": row["note"],
    }


def add_outage(
    store: Store,
    actor: str,
    *,
    code: str,
    asset_code: str,
    starts_at: str,
    ends_at: str | None = None,
    cause: str = "fault",
    planned: bool = False,
    note: str = "",
) -> Payload:
    code = require_code(code)
    start = parse_instant(starts_at, "starts_at")
    end = parse_instant(ends_at, "ends_at") if ends_at else None
    if end:
        require_period(start, end, "outage")
    cause = require_choice(cause, OUTAGE_CAUSES, "cause")
    with store.transaction():
        asset = get_asset_row(store, asset_code)
        _duplicate(store, "outages", code, "outage")
        open_outage = store.fetch_one(
            "SELECT code FROM outages WHERE asset_id = ? AND ends_at IS NULL", (asset["id"],)
        )
        if open_outage is not None and end is None:
            raise ConflictError(
                f"asset {asset_code} already has open outage {open_outage['code']}",
                code="outage_overlap",
            )
        store.execute(
            "INSERT INTO outages(code, asset_id, starts_at, ends_at, cause, planned, note,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                asset["id"],
                format_instant(start),
                format_instant(end) if end else None,
                cause,
                1 if planned else 0,
                optional_text(note, "note"),
                format_instant(now_utc()),
            ),
        )
        store.audit(actor, "outage.add", "outage", code, f"{cause} on {asset_code}")
        return _present_outage(_row(store, "outages", code, "outage"))


def close_outage(store: Store, actor: str, code: str, *, ends_at: str) -> Payload:
    end = parse_instant(ends_at, "ends_at")
    with store.transaction():
        row = _row(store, "outages", code, "outage")
        if row["ends_at"] is not None:
            raise ConflictError(f"outage {code} is already closed", code="already_in_status")
        require_period(parse_instant(str(row["starts_at"])), end, "outage")
        store.execute(
            "UPDATE outages SET ends_at = ? WHERE id = ?", (format_instant(end), row["id"])
        )
        store.audit(actor, "outage.close", "outage", str(row["code"]))
        return _present_outage(_row(store, "outages", code, "outage"))


def list_outages(store: Store, *, asset_code: str | None = None) -> list[Payload]:
    asset_code = require_code(asset_code) if asset_code is not None else None
    rows = store.fetch_all(
        "SELECT outages.*, assets.code AS asset_code FROM outages"
        " JOIN assets ON assets.id = outages.asset_id"
        " WHERE (? IS NULL OR assets.code = ?) ORDER BY outages.starts_at",
        (asset_code, asset_code),
    )
    return [_present_outage(row) for row in rows]
