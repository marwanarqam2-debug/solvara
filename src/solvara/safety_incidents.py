"""Safety incident investigations and corrective actions.

A fault is equipment misbehaving; a safety incident is people or the
environment at risk, and it follows a different path: reported,
investigated (by someone other than the reporter for major and
critical events), root-caused, and closed only when every corrective
action is done or verified. Corrective actions have owners and due
dates, completion and verification are separate people, and overdue
actions are reported rather than ageing silently in a list.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import now_stamp, parse_day

from solvara.safety_incidents_records import (
    INCIDENT_KINDS as INCIDENT_KINDS,
    INCIDENT_SEVERITIES as INCIDENT_SEVERITIES,
    INCIDENT_STATUSES as INCIDENT_STATUSES,
    ACTION_STATUSES as ACTION_STATUSES,
    _INCIDENT_SELECT as _INCIDENT_SELECT,
    _INCIDENT_SPEC as _INCIDENT_SPEC,
    incident_row as incident_row,
    report_incident as report_incident,
    investigate_incident as investigate_incident,
    record_root_cause as record_root_cause,
    close_incident as close_incident,
)


def get_incident(store: Store, code: str) -> Payload:
    row = incident_row(store, code)
    result = entity.present(row, _INCIDENT_SPEC)
    result["actions"] = [
        entity.present(action, _ACTION_SPEC)
        for action in store.fetch_all(
            f"{_ACTION_SELECT} WHERE corrective_actions.incident_id = ?"
            " ORDER BY corrective_actions.due_on, corrective_actions.code",
            (row["id"],),
        )
    ]
    return result


list_incidents = entity.lister(
    "list_incidents",
    _INCIDENT_SELECT,
    _INCIDENT_SPEC,
    "safety_incidents.occurred_at, safety_incidents.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("kind", "safety_incidents.kind", validate.choice_filter(INCIDENT_KINDS, "kind")),
        (
            "severity",
            "safety_incidents.severity",
            validate.choice_filter(INCIDENT_SEVERITIES, "severity"),
        ),
        (
            "status",
            "safety_incidents.status",
            validate.choice_filter(INCIDENT_STATUSES, "status"),
        ),
    ),
)

_ACTION_SELECT = (
    "SELECT corrective_actions.*, safety_incidents.code AS incident_code"
    " FROM corrective_actions"
    " JOIN safety_incidents ON safety_incidents.id = corrective_actions.incident_id"
)
_ACTION_SPEC: entity.Spec = (
    "code",
    ("incident", "incident_code"),
    "title",
    "owner",
    "due_on",
    "status",
    "completed_by",
    "completed_at",
    "verified_by",
)
action_row = entity.row_lookup(_ACTION_SELECT, "corrective_actions", "corrective action")


def add_action(
    store: Store,
    actor: str,
    *,
    code: str,
    incident_code: str,
    title: str,
    owner: str,
    due_on: str,
) -> Payload:
    code = validate.require_code(code)
    title = validate.require_name(title, "title")
    owner = validate.optional_text(owner, "owner", max_len=80)
    if not owner:
        raise ValidationError("a corrective action requires an owner", code="note_required")
    due = parse_day(due_on, "due_on")
    stamp = now_stamp()
    with store.transaction():
        incident = incident_row(store, incident_code)
        if incident["status"] == "closed":
            raise ConflictError(f"incident {incident_code} is closed", code="incident_closed")
        entity.require_unique_code(store, "corrective_actions", code, "corrective action")
        store.execute(
            "INSERT INTO corrective_actions(code, incident_id, title, owner, due_on,"
            " status, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, 'open', ?, ?)",
            (code, incident["id"], title, owner, due.isoformat(), stamp, stamp),
        )
        store.audit(actor, "action.add", "corrective_action", code, f"on {incident_code}")
        return entity.present(action_row(store, code), _ACTION_SPEC)


def complete_action(store: Store, actor: str, code: str) -> Payload:
    with store.transaction():
        row = action_row(store, code)
        if row["status"] != "open":
            raise ConflictError(
                f"action {code} is {row['status']}, not open", code="bad_transition"
            )
        now = now_stamp()
        store.execute(
            "UPDATE corrective_actions SET status = 'done', completed_by = ?,"
            " completed_at = ?, updated_at = ? WHERE id = ?",
            (actor, now, now, row["id"]),
        )
        store.audit(actor, "action.complete", "corrective_action", str(row["code"]))
        return entity.present(action_row(store, code), _ACTION_SPEC)


def verify_action(store: Store, actor: str, code: str) -> Payload:
    """Verification is a second person confirming the fix held."""
    with store.transaction():
        row = action_row(store, code)
        if row["status"] != "done":
            raise ConflictError(
                f"action {code} is {row['status']}, not done", code="bad_transition"
            )
        entity.require_second_person(
            row["completed_by"], actor, "the completer cannot verify their own action"
        )
        store.execute(
            "UPDATE corrective_actions SET status = 'verified', verified_by = ?,"
            " updated_at = ? WHERE id = ?",
            (actor, now_stamp(), row["id"]),
        )
        store.audit(actor, "action.verify", "corrective_action", str(row["code"]))
        return entity.present(action_row(store, code), _ACTION_SPEC)


def cancel_action(store: Store, actor: str, code: str) -> Payload:
    with store.transaction():
        row = action_row(store, code)
        if row["status"] != "open":
            raise ConflictError(
                f"action {code} is {row['status']} and cannot be cancelled",
                code="bad_transition",
            )
        store.execute(
            "UPDATE corrective_actions SET status = 'cancelled', updated_at = ?" " WHERE id = ?",
            (now_stamp(), row["id"]),
        )
        store.audit(actor, "action.cancel", "corrective_action", str(row["code"]))
        return entity.present(action_row(store, code), _ACTION_SPEC)


list_actions = entity.lister(
    "list_actions",
    _ACTION_SELECT,
    _ACTION_SPEC,
    "corrective_actions.due_on, corrective_actions.code",
    (
        ("incident_code", "safety_incidents.code", validate.optional_code),
        (
            "status",
            "corrective_actions.status",
            validate.choice_filter(ACTION_STATUSES, "status"),
        ),
        ("owner", "corrective_actions.owner", validate.name_filter("owner")),
    ),
)


def overdue_actions(store: Store, *, as_of: str) -> Payload:
    day = parse_day(as_of, "as_of")
    items: list[Payload] = []
    for row in store.fetch_all(
        f"{_ACTION_SELECT} WHERE corrective_actions.status = 'open'"
        " AND corrective_actions.due_on < ?"
        " ORDER BY corrective_actions.due_on, corrective_actions.code",
        (day.isoformat(),),
    ):
        presented = entity.present(row, _ACTION_SPEC)
        presented["days_overdue"] = (day - parse_day(str(row["due_on"]))).days
        items.append(presented)
    return {"as_of": day.isoformat(), "count": len(items), "actions": items}


def incident_summary(store: Store, *, site_code: str | None = None) -> Payload:
    """Open incident load by severity/kind plus overdue action count."""
    site_filter = validate.require_code(site_code, "site") if site_code else None
    rows = store.fetch_all(
        "SELECT safety_incidents.kind AS kind, severity,"
        " safety_incidents.status AS status, COUNT(*) AS n"
        " FROM safety_incidents JOIN sites ON sites.id = safety_incidents.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " GROUP BY safety_incidents.kind, severity, safety_incidents.status"
        " ORDER BY severity, safety_incidents.kind, safety_incidents.status",
        (site_filter, site_filter),
    )
    by_severity: dict[str, dict[str, int]] = {}
    open_total = 0
    for row in rows:
        entry = by_severity.setdefault(str(row["severity"]), {"total": 0, "open": 0, "closed": 0})
        entry["total"] += int(row["n"])
        if row["status"] == "closed":
            entry["closed"] += int(row["n"])
        else:
            entry["open"] += int(row["n"])
            open_total += int(row["n"])
    return {
        "site": site_code,
        "open_incidents": open_total,
        "by_severity": by_severity,
        "breakdown": [
            {
                "kind": row["kind"],
                "severity": row["severity"],
                "status": row["status"],
                "count": int(row["n"]),
            }
            for row in rows
        ],
    }
