"""Operator handling of open alarms: ack, shelve, unshelve, clear.

Acknowledgement says a human has seen the alarm; shelving parks it
until a stated instant for a stated reason (a known maintenance
window, say) without clearing the underlying condition; clearing
closes it with a note. Every move lands in the alarm event ledger
and the audit log in the same transaction as the status change,
and timestamps are operator-supplied so response-time reporting
measures the plant's clock, not this tool's.
"""

from __future__ import annotations

from datetime import datetime

from solvara import entity, validate
from solvara.alarm_state import alarm_row, present_alarm, record_event
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, parse_instant


def _checked_alarm(
    store: Store, code: str, at: datetime, verb: str, allowed: tuple[str, ...], target: str
) -> Row:
    """Fetch an alarm and refuse an illegal or out-of-order move."""
    row = alarm_row(store, code)
    entity.require_status_change("alarm", str(row["code"]), str(row["status"]), target)
    if row["status"] not in allowed:
        raise ConflictError(
            f"alarm {row['code']} is {row['status']} and cannot be {verb}",
            code="bad_transition",
        )
    if at < parse_instant(str(row["raised_at"])):
        raise ValidationError(
            f"{verb} at {format_instant(at)} predates alarm {row['code']}"
            f" raised at {row['raised_at']}",
            code="out_of_order",
        )
    return row


def _finish(
    store: Store,
    actor: str,
    row: Row,
    at: datetime,
    *,
    kind: str,
    detail: str,
    audit_action: str,
) -> Payload:
    record_event(store, int(row["id"]), at, actor, kind, detail)
    store.audit(actor, audit_action, "alarm", str(row["code"]), detail)
    return present_alarm(alarm_row(store, str(row["code"])))


def ack_alarm(store: Store, actor: str, code: str, *, at: datetime) -> Payload:
    """Acknowledge an active alarm; acked or shelved alarms refuse."""
    with store.transaction():
        row = _checked_alarm(store, code, at, "acknowledged", ("active",), "acknowledged")
        store.execute(
            "UPDATE alarms SET status = 'acknowledged', ack_at = ?, ack_by = ?,"
            " updated_at = ? WHERE id = ?",
            (format_instant(at), actor, format_instant(at), row["id"]),
        )
        return _finish(
            store, actor, row, at, kind="acknowledged", detail="", audit_action="alarm.ack"
        )


def shelve_alarm(
    store: Store, actor: str, code: str, *, at: datetime, until: datetime, reason: str
) -> Payload:
    """Shelve an active or acknowledged alarm until a future instant."""
    reason = validate.optional_text(reason, "reason")
    if not reason:
        raise ValidationError("shelving requires a reason", code="note_required")
    if until <= at:
        raise ValidationError("shelved_until must be after the shelving instant", code="bad_period")
    with store.transaction():
        row = _checked_alarm(store, code, at, "shelved", ("active", "acknowledged"), "shelved")
        store.execute(
            "UPDATE alarms SET status = 'shelved', shelved_until = ?,"
            " shelved_by = ?, shelve_reason = ?, updated_at = ? WHERE id = ?",
            (format_instant(until), actor, reason, format_instant(at), row["id"]),
        )
        detail = f"until {format_instant(until)}: {reason}"
        return _finish(
            store, actor, row, at, kind="shelved", detail=detail, audit_action="alarm.shelve"
        )


def unshelve_alarm(store: Store, actor: str, code: str, *, at: datetime) -> Payload:
    """Return a shelved alarm to active, or acknowledged if it was acked."""
    with store.transaction():
        row = alarm_row(store, code)
        if row["status"] != "shelved":
            raise ConflictError(
                f"alarm {row['code']} is {row['status']} and cannot be unshelved",
                code="bad_transition",
            )
        if at < parse_instant(str(row["raised_at"])):
            raise ValidationError(
                f"unshelve at {format_instant(at)} predates alarm {row['code']}"
                f" raised at {row['raised_at']}",
                code="out_of_order",
            )
        target = "acknowledged" if row["ack_at"] else "active"
        store.execute(
            "UPDATE alarms SET status = ?, shelved_until = NULL, shelved_by = '',"
            " shelve_reason = '', updated_at = ? WHERE id = ?",
            (target, format_instant(at), row["id"]),
        )
        return _finish(
            store,
            actor,
            row,
            at,
            kind="unshelved",
            detail=f"shelved->{target}",
            audit_action="alarm.unshelve",
        )
