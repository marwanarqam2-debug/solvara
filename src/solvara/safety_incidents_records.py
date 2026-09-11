"""Safety incident investigations and corrective actions.

Split from ``safety_incidents`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``safety_incidents``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.assets import resolve_site_asset
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import format_instant, now_stamp, parse_instant

INCIDENT_KINDS = ("injury", "near_miss", "equipment", "environmental", "security")
INCIDENT_SEVERITIES = ("minor", "major", "critical")
INCIDENT_STATUSES = ("reported", "investigating", "actions_pending", "closed")
ACTION_STATUSES = ("open", "done", "verified", "cancelled")

_INCIDENT_SELECT = (
    "SELECT safety_incidents.*, sites.code AS site_code,"
    " assets.code AS asset_code, faults.code AS fault_code"
    " FROM safety_incidents JOIN sites ON sites.id = safety_incidents.site_id"
    " LEFT JOIN assets ON assets.id = safety_incidents.asset_id"
    " LEFT JOIN faults ON faults.id = safety_incidents.fault_id"
)
_INCIDENT_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    ("asset", "asset_code"),
    ("fault", "fault_code"),
    "kind",
    "severity",
    "occurred_at",
    "description",
    "status",
    "reported_by",
    "investigator",
    "root_cause",
    "closed_at",
)
incident_row = entity.row_lookup(_INCIDENT_SELECT, "safety_incidents", "safety incident")


def report_incident(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    kind: str,
    severity: str,
    occurred_at: str,
    description: str,
    asset_code: str | None = None,
    fault_code: str | None = None,
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, INCIDENT_KINDS, "kind")
    severity = validate.require_choice(severity, INCIDENT_SEVERITIES, "severity")
    occurred = parse_instant(occurred_at, "occurred_at")
    description = validate.optional_text(description, "description")
    if not description:
        raise ValidationError("an incident requires a description", code="note_required")
    stamp = now_stamp()
    with store.transaction():
        site, asset_id = resolve_site_asset(store, site_code, asset_code)
        fault_id = entity.optional_fault_id(store, fault_code)
        entity.require_unique_code(store, "safety_incidents", code, "safety incident")
        store.execute(
            "INSERT INTO safety_incidents(code, site_id, asset_id, fault_id, kind,"
            " severity, occurred_at, description, status, reported_by, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'reported', ?, ?, ?)",
            (
                code,
                site["id"],
                asset_id,
                fault_id,
                kind,
                severity,
                format_instant(occurred),
                description,
                actor,
                stamp,
                stamp,
            ),
        )
        store.audit(actor, "incident.report", "safety_incident", code, f"{kind}/{severity}")
        return entity.present(incident_row(store, code), _INCIDENT_SPEC)


def investigate_incident(store: Store, actor: str, code: str) -> Payload:
    """Start the investigation; major/critical need a second person."""
    with store.transaction():
        row = incident_row(store, code)
        if row["status"] != "reported":
            raise ConflictError(
                f"incident {code} is {row['status']}, not reported",
                code="bad_transition",
            )
        if row["severity"] in ("major", "critical"):
            entity.require_second_person(
                row["reported_by"],
                actor,
                "the reporter cannot investigate their own major incident",
            )
        store.execute(
            "UPDATE safety_incidents SET status = 'investigating', investigator = ?,"
            " updated_at = ? WHERE id = ?",
            (actor, now_stamp(), row["id"]),
        )
        store.audit(actor, "incident.investigate", "safety_incident", str(row["code"]))
        return entity.present(incident_row(store, code), _INCIDENT_SPEC)


def record_root_cause(store: Store, actor: str, code: str, *, root_cause: str) -> Payload:
    root_cause = validate.optional_text(root_cause, "root_cause")
    if not root_cause:
        raise ValidationError("root cause must not be blank", code="note_required")
    with store.transaction():
        row = incident_row(store, code)
        if row["status"] != "investigating":
            raise ConflictError(
                f"incident {code} is {row['status']}; root cause follows investigation",
                code="bad_transition",
            )
        store.execute(
            "UPDATE safety_incidents SET root_cause = ?, status = 'actions_pending',"
            " updated_at = ? WHERE id = ?",
            (root_cause, now_stamp(), row["id"]),
        )
        store.audit(actor, "incident.root_cause", "safety_incident", str(row["code"]))
        return entity.present(incident_row(store, code), _INCIDENT_SPEC)


def close_incident(store: Store, actor: str, code: str) -> Payload:
    """Close only with a root cause and no open corrective actions."""
    with store.transaction():
        row = incident_row(store, code)
        if row["status"] != "actions_pending":
            raise ConflictError(
                f"incident {code} is {row['status']}; it cannot close yet",
                code="bad_transition",
            )
        open_actions = store.fetch_one(
            "SELECT COUNT(*) AS n FROM corrective_actions"
            " WHERE incident_id = ? AND status = 'open'",
            (row["id"],),
        )
        if open_actions is not None and int(open_actions["n"]) > 0:
            raise ConflictError(
                f"incident {code} has {open_actions['n']} open corrective actions",
                code="actions_open",
            )
        now = now_stamp()
        store.execute(
            "UPDATE safety_incidents SET status = 'closed', closed_at = ?,"
            " updated_at = ? WHERE id = ?",
            (now, now, row["id"]),
        )
        store.audit(actor, "incident.close", "safety_incident", str(row["code"]))
        return entity.present(incident_row(store, code), _INCIDENT_SPEC)
