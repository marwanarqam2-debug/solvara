"""Maintenance work orders.

A work order that requires a permit cannot start without an active
permit on the same asset, and cannot complete until its permits are
released (see ``safety.py`` for the permit lifecycle).
"""

from __future__ import annotations

from solvara.assets import get_asset_row
from solvara.entity import (
    Spec,
    asset_entity_row,
    check_transition,
    lister,
    present,
    require_unique_code,
)
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc, parse_instant, require_period
from solvara.validate import (
    choice_filter,
    optional_code,
    optional_text,
    require_choice,
    require_code,
    require_name,
)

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

_WORK_SPEC: Spec = (
    ("code", "code"),
    ("asset", "asset_code"),
    ("title", "title"),
    ("kind", "kind"),
    ("priority", "priority"),
    ("status", "status"),
    ("requires_permit", lambda r: bool(r["requires_permit"])),
    ("scheduled_start", "scheduled_start"),
    ("scheduled_end", "scheduled_end"),
    ("assigned_to", "assigned_to"),
    ("completed_at", "completed_at"),
    ("completion_note", "completion_note"),
)


def _present_work(row: Row) -> Payload:
    return present(row, _WORK_SPEC)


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
        require_unique_code(store, "work_orders", code, "work order")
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
        return _present_work(asset_entity_row(store, "work_orders", code, "work_order"))


def set_work_status(store: Store, actor: str, code: str, status: str, *, note: str = "") -> Payload:
    status = require_choice(status, WORK_STATUSES, "status")
    note = optional_text(note, "note")
    with store.transaction():
        row = asset_entity_row(store, "work_orders", code, "work_order")
        current = str(row["status"])
        check_transition("work order", code, current, status, WORK_TRANSITIONS)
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
        return _present_work(asset_entity_row(store, "work_orders", code, "work_order"))


list_work_orders = lister(
    "list_work_orders",
    "SELECT work_orders.*, assets.code AS asset_code FROM work_orders"
    " JOIN assets ON assets.id = work_orders.asset_id",
    _WORK_SPEC,
    "work_orders.code",
    (
        ("asset_code", "assets.code", optional_code),
        ("status", "work_orders.status", choice_filter(WORK_STATUSES, "status")),
    ),
)


def get_work_order(store: Store, code: str) -> Payload:
    return _present_work(asset_entity_row(store, "work_orders", code, "work_order"))
