"""Threshold evaluation: one reading against one alarm rule.

The reading lands in exactly one zone. ``breach`` is beyond the
threshold plus deadband and raises (or re-raises the open alarm);
``clear`` is back at or inside the threshold and auto-clears an
active or acknowledged alarm; ``hold`` is the deadband in between,
where hysteresis means nothing changes. A shelved alarm is never
auto-cleared: the operator shelved it precisely to decide later.

When the rule carries a delay, a breach must persist: the first
breaching reading stamps ``pending_since`` on the rule, a later
breach at or after ``pending_since + delay`` raises, and any
non-breaching reading resets the clock. An already-open alarm
re-raises immediately, delay or not.
"""

from __future__ import annotations

from datetime import datetime

from solvara import entity
from solvara.alarm_state import (
    alarm_asset_id,
    alarm_row,
    clean_raise_inputs,
    insert_alarm,
    next_alarm_code,
    open_alarm,
    present_alarm,
    re_raise,
    record_event,
    require_rule_active,
)
from solvara.alarms import rule_row
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, parse_instant
from solvara.units import format_milliunits


def zone_of(rule: Row, value_milli: int) -> str:
    threshold = int(rule["threshold_milli"])
    deadband = int(rule["deadband_milli"])
    if rule["comparator"] == "above":
        if value_milli > threshold + deadband:
            return "breach"
        return "clear" if value_milli <= threshold else "hold"
    if value_milli < threshold - deadband:
        return "breach"
    return "clear" if value_milli >= threshold else "hold"


def _set_pending(
    store: Store, actor: str, rule: Row, pending: datetime | None, at: datetime
) -> None:
    """Stamp or reset the delay clock, auditing only a real change."""
    current = rule["pending_since"]
    stamp = format_instant(pending) if pending is not None else None
    if current == stamp:
        return
    store.execute(
        "UPDATE alarm_rules SET pending_since = ?, updated_at = ? WHERE id = ?",
        (stamp, format_instant(at), rule["id"]),
    )
    store.audit(
        actor,
        "alarm_rule.pending" if stamp else "alarm_rule.pending_reset",
        "alarm_rule",
        str(rule["code"]),
        f"pending_since={stamp}",
    )
    rule["pending_since"] = stamp


def _auto_clear(
    store: Store, actor: str, rule: Row, alarm: Row, value_milli: int, at: datetime
) -> Row:
    if at < parse_instant(str(alarm["raised_at"])):
        raise ValidationError(
            f"evaluation at {format_instant(at)} predates alarm"
            f" {alarm['code']} raised at {alarm['raised_at']}",
            code="out_of_order",
        )
    note = (
        f"auto-cleared: {rule['metric']} {format_milliunits(value_milli)} back"
        f" within threshold {format_milliunits(int(rule['threshold_milli']))}"
    )
    store.execute(
        "UPDATE alarms SET status = 'cleared', cleared_at = ?, cleared_by = ?,"
        " clear_note = ?, last_value_milli = ?, updated_at = ? WHERE id = ?",
        (format_instant(at), actor, note, value_milli, format_instant(at), alarm["id"]),
    )
    record_event(store, int(alarm["id"]), at, actor, "cleared", note)
    store.audit(actor, "alarm.clear", "alarm", str(alarm["code"]), "auto")
    return alarm_row(store, str(alarm["code"]))


def _result(
    rule: Row,
    outcome: str,
    zone: str,
    value_milli: int,
    alarm: Row | None,
    *,
    delay_remaining: int | None = None,
) -> Payload:
    return {
        "rule": rule["code"],
        "outcome": outcome,
        "zone": zone,
        "value_milli": value_milli,
        "value": format_milliunits(value_milli),
        "threshold_milli": rule["threshold_milli"],
        "deadband_milli": rule["deadband_milli"],
        "pending_since": rule["pending_since"],
        "delay_remaining_seconds": delay_remaining,
        "alarm": present_alarm(alarm) if alarm is not None else None,
    }


def evaluate(
    store: Store,
    actor: str,
    *,
    rule_code: str,
    value_milli: int,
    at: datetime,
    asset_code: str | None = None,
    code: str | None = None,
    message: str = "",
) -> Payload:
    """Evaluate one reading; see the module docstring for the zones."""
    code, message = clean_raise_inputs(code, message)
    with store.transaction():
        rule = rule_row(store, rule_code)
        require_rule_active(rule)
        asset_id = alarm_asset_id(store, rule, asset_code)
        zone = zone_of(rule, value_milli)
        existing = open_alarm(store, int(rule["id"]), asset_id)
        if zone != "breach":
            _set_pending(store, actor, rule, None, at)
            if zone == "clear" and existing is not None and existing["status"] != "shelved":
                cleared = _auto_clear(store, actor, rule, existing, value_milli, at)
                return _result(rule, "cleared", zone, value_milli, cleared)
            outcome = "held" if existing is not None else "no_change"
            return _result(rule, outcome, zone, value_milli, existing)
        if existing is not None:
            _set_pending(store, actor, rule, None, at)
            row = re_raise(store, actor, rule, existing, value_milli=value_milli, at=at)
            return _result(rule, "re_raised", zone, value_milli, row)
        delay = int(rule["delay_seconds"])
        if delay > 0:
            pending = rule["pending_since"]
            if pending is None:
                _set_pending(store, actor, rule, at, at)
                return _result(rule, "pending", zone, value_milli, None, delay_remaining=delay)
            since = parse_instant(str(pending))
            if at < since:
                raise ValidationError(
                    f"evaluation at {format_instant(at)} predates the pending"
                    f" breach since {pending}",
                    code="out_of_order",
                )
            # Elapsed seconds, not since + delay: a breach pending
            # near the calendar maximum has no representable
            # ready-at instant, but the remaining wait is exact.
            elapsed = int((at - since).total_seconds())
            if elapsed < delay:
                return _result(
                    rule, "pending", zone, value_milli, None, delay_remaining=delay - elapsed
                )
        _set_pending(store, actor, rule, None, at)
        alarm_code = code or next_alarm_code(store)
        if code is not None:
            entity.require_unique_code(store, "alarms", alarm_code, "alarm")
        row = insert_alarm(
            store,
            actor,
            rule,
            code=alarm_code,
            asset_id=asset_id,
            value_milli=value_milli,
            at=at,
            message=message,
        )
        return _result(rule, "raised", zone, value_milli, row)
