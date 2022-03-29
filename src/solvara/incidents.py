"""Faults and outages.

Recording a fault on an operating asset moves it to faulted status.
Only one outage may be open per asset at a time.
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

SEVERITIES = ("minor", "major", "critical")
FAULT_STATUSES = ("open", "acknowledged", "resolved")
OUTAGE_CAUSES = ("fault", "maintenance", "grid", "weather", "curtailment", "other")

_FAULT_SPEC: Spec = (
    ("code", "code"),
    ("asset", "asset_code"),
    ("detected_at", "detected_at"),
    ("severity", "severity"),
    ("status", "status"),
    ("description", "description"),
    ("resolved_at", "resolved_at"),
    ("resolution", "resolution"),
)


def _present_fault(row: Row) -> Payload:
    return present(row, _FAULT_SPEC)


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
        require_unique_code(store, "faults", code, "fault")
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
        return _present_fault(asset_entity_row(store, "faults", code, "fault"))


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
        row = asset_entity_row(store, "faults", code, "fault")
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
        return _present_fault(asset_entity_row(store, "faults", code, "fault"))


list_faults = lister(
    "list_faults",
    "SELECT faults.*, assets.code AS asset_code FROM faults"
    " JOIN assets ON assets.id = faults.asset_id",
    _FAULT_SPEC,
    "faults.detected_at",
    (
        ("asset_code", "assets.code", optional_code),
        ("status", "faults.status", choice_filter(FAULT_STATUSES, "status")),
    ),
)


_OUTAGE_SPEC: Spec = (
    ("code", "code"),
    ("asset", "asset_code"),
    ("starts_at", "starts_at"),
    ("ends_at", "ends_at"),
    ("cause", "cause"),
    ("planned", lambda r: bool(r["planned"])),
    ("note", "note"),
)


def _present_outage(row: Row) -> Payload:
    return present(row, _OUTAGE_SPEC)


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
        require_unique_code(store, "outages", code, "outage")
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
        return _present_outage(asset_entity_row(store, "outages", code, "outage"))


def close_outage(store: Store, actor: str, code: str, *, ends_at: str) -> Payload:
    end = parse_instant(ends_at, "ends_at")
    with store.transaction():
        row = asset_entity_row(store, "outages", code, "outage")
        if row["ends_at"] is not None:
            raise ConflictError(f"outage {code} is already closed", code="already_in_status")
        require_period(parse_instant(str(row["starts_at"])), end, "outage")
        store.execute(
            "UPDATE outages SET ends_at = ? WHERE id = ?", (format_instant(end), row["id"])
        )
        store.audit(actor, "outage.close", "outage", str(row["code"]))
        return _present_outage(asset_entity_row(store, "outages", code, "outage"))


list_outages = lister(
    "list_outages",
    "SELECT outages.*, assets.code AS asset_code FROM outages"
    " JOIN assets ON assets.id = outages.asset_id",
    _OUTAGE_SPEC,
    "outages.starts_at",
    (("asset_code", "assets.code", optional_code),),
)
