"""Charger faults: reporting, repair and downtime.

Split from ev_fleet.py at the fault seam: a fault takes its charger
out of service until it clears, and downtime is derived from the
reported/resolved dates. ev_fleet re-exports these names so existing
callers keep one import surface.
"""

from __future__ import annotations

from solvara import entity
from solvara.errors import ConflictError, ValidationError
from solvara.ev_fleet import charger_row
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import format_milliunits
from solvara.validate import (
    choice_filter,
    optional_code,
    optional_text,
    require_choice,
    require_code,
    require_name,
)

FAULT_SEVERITIES = ("minor", "major", "critical")
FAULT_STATUSES = ("open", "in_repair", "resolved")
FAULT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("in_repair", "resolved"),
    "in_repair": ("open", "resolved"),
    "resolved": (),
}

_FAULT_SELECT = (
    "SELECT charger_faults.*, ev_chargers.code AS charger_code,"
    " sites.code AS site_code FROM charger_faults"
    " JOIN ev_chargers ON ev_chargers.id = charger_faults.charger_id"
    " JOIN sites ON sites.id = ev_chargers.site_id"
)


def _downtime_milli_hours(row: Row) -> int | None:
    if not row["resolved_on"]:
        return None
    days = (
        parse_day(str(row["resolved_on"]), "resolved_on")
        - parse_day(str(row["reported_on"]), "reported_on")
    ).days
    return days * 24_000


_FAULT_SPEC: entity.Spec = (
    "code",
    ("charger", "charger_code"),
    ("site", "site_code"),
    "reported_on",
    "severity",
    "description",
    "status",
    "resolved_on",
    ("downtime_milli_hours", _downtime_milli_hours),
    (
        "downtime_hours",
        lambda row: (
            format_milliunits(_downtime_milli_hours(row) or 0) if row["resolved_on"] else None
        ),
    ),
    "created_by",
    "resolved_by",
    *entity.SPEC_TAIL,
)
fault_row = entity.row_lookup(_FAULT_SELECT, "charger_faults", "charger fault")
get_fault = entity.presenter(fault_row, _FAULT_SPEC)
list_faults = entity.lister(
    "list_faults",
    _FAULT_SELECT,
    _FAULT_SPEC,
    "charger_faults.reported_on, charger_faults.code",
    (
        ("charger_code", "ev_chargers.code", optional_code),
        ("site_code", "sites.code", optional_code),
        ("status", "charger_faults.status", choice_filter(FAULT_STATUSES, "status")),
        ("severity", "charger_faults.severity", choice_filter(FAULT_SEVERITIES, "severity")),
    ),
)


def report_fault(
    store: Store,
    actor: str,
    *,
    code: str,
    charger_code: str,
    reported_on: str,
    severity: str,
    description: str,
    note: str = "",
) -> Payload:
    """Report a fault; the charger leaves service until it clears."""
    code = require_code(code)
    level = require_choice(severity, FAULT_SEVERITIES, "severity")
    reported = parse_day(reported_on, "reported_on").isoformat()
    text = require_name(description, "description", max_len=500)
    with store.transaction():
        charger = charger_row(store, charger_code)
        if charger["status"] == "decommissioned":
            raise ConflictError(
                f"ev charger {charger_code} is decommissioned; faults are moot",
                code="charger_decommissioned",
            )
        if charger["installed_on"] and reported < str(charger["installed_on"]):
            raise ValidationError(
                f"reported_on {reported} precedes installation {charger['installed_on']}",
                code="fault_before_installation",
            )
        presented = entity.create_row(
            store,
            actor,
            table="charger_faults",
            label="charger fault",
            values={
                "code": code,
                "charger_id": charger["id"],
                "reported_on": reported,
                "severity": level,
                "description": text,
                "status": "open",
                "created_by": actor,
                "note": optional_text(note, "note"),
            },
            audit_action="evcharger.fault_report",
            entity="charger_fault",
            detail=f"{level} on {charger_code}: {text}",
            present_row=lambda s, c: get_fault(s, c),
        )
        if charger["status"] in ("available", "commissioning"):
            entity.update_row(store, "ev_chargers", charger["id"], {"status": "faulted"})
            store.audit(
                actor,
                "evcharger.status",
                "ev_charger",
                charger_code,
                f"{charger['status']}->faulted ({code})",
            )
        return presented


def set_fault_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
) -> Payload:
    target = require_choice(status, FAULT_STATUSES, "status")
    day = parse_day(on, "resolved_on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = fault_row(store, code)
        entity.check_transition(
            "charger fault", code, str(row["status"]), target, FAULT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "resolved":
            if day < str(row["reported_on"]):
                raise ValidationError(
                    f"resolved_on {day} precedes reported_on {row['reported_on']}",
                    code="resolved_before_reported",
                )
            extra = {"resolved_on": day, "resolved_by": actor}
        entity.apply_status_change(
            store,
            actor,
            table="charger_faults",
            label="charger fault",
            row=row,
            target=target,
            transitions=FAULT_TRANSITIONS,
            audit_action="evcharger.fault_status",
            entity="charger_fault",
            extra=extra,
        )
        if target == "resolved":
            charger = charger_row(store, str(row["charger_code"]))
            remaining = store.fetch_one(
                "SELECT code FROM charger_faults WHERE charger_id = ?"
                " AND status != 'resolved' ORDER BY code LIMIT 1",
                (charger["id"],),
            )
            if remaining is None and charger["status"] == "faulted" and charger["installed_on"]:
                entity.update_row(store, "ev_chargers", charger["id"], {"status": "available"})
                store.audit(
                    actor,
                    "evcharger.status",
                    "ev_charger",
                    str(row["charger_code"]),
                    f"faulted->available ({code} resolved)",
                )
        return get_fault(store, code)
