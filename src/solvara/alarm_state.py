"""Shared alarm state: presentation, ledger, dedupe, insertion.

Both the rule/evaluation side (``alarms``) and the operator side
(``alarm_ops``) move the same alarm rows, so the row shape, the
event ledger write and the open-alarm dedupe lookup live here once.
"""

from __future__ import annotations

from datetime import datetime
from typing import overload

from solvara import entity, validate
from solvara.assets import get_asset_row
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, parse_instant
from solvara.units import format_milliunits

ALARM_SELECT = (
    "SELECT alarms.*, alarm_rules.code AS rule_code, sites.code AS site_code,"
    " assets.code AS asset_code FROM alarms"
    " JOIN alarm_rules ON alarm_rules.id = alarms.rule_id"
    " JOIN sites ON sites.id = alarms.site_id"
    " LEFT JOIN assets ON assets.id = alarms.asset_id"
)
ALARM_SPEC: entity.Spec = (
    "code",
    ("rule", "rule_code"),
    ("site", "site_code"),
    ("asset", "asset_code"),
    "severity",
    "status",
    "raised_at",
    "ack_at",
    "ack_by",
    "shelved_until",
    "shelved_by",
    "shelve_reason",
    "cleared_at",
    "cleared_by",
    "clear_note",
    "escalated_at",
    "peak_value_milli",
    ("peak_value", lambda r: format_milliunits(int(r["peak_value_milli"]))),
    "last_value_milli",
    ("last_value", lambda r: format_milliunits(int(r["last_value_milli"]))),
    "raise_count",
    "message",
    "created_at",
    "updated_at",
)
alarm_row = entity.row_lookup(ALARM_SELECT, "alarms", "alarm")


def present_alarm(row: Row) -> Payload:
    return entity.present(row, ALARM_SPEC)


@overload
def clean_raise_inputs(code: str, message: str) -> tuple[str, str]: ...


@overload
def clean_raise_inputs(code: None, message: str) -> tuple[None, str]: ...


def clean_raise_inputs(code: str | None, message: str) -> tuple[str | None, str]:
    """Validate the operator-named code and message shared by raises.

    Manual raises always name their alarm; evaluation may leave the
    code to the auto-generator, hence the optional code.
    """
    named = validate.require_code(code) if code is not None else None
    return named, validate.optional_text(message, "message")


def record_event(
    store: Store, alarm_id: int, at: datetime, actor: str, kind: str, detail: str = ""
) -> None:
    """Append one ledger row; caller owns the transaction and audit."""
    store.execute(
        "INSERT INTO alarm_events(alarm_id, at, actor, kind, detail)" " VALUES (?, ?, ?, ?, ?)",
        (alarm_id, format_instant(at), actor, kind, detail),
    )


def open_alarm(store: Store, rule_id: int, asset_id: int | None) -> Row | None:
    """The uncleared alarm for one rule+asset pair, if any.

    This is the dedupe key: a rule never holds two open alarms for
    the same asset (or two site-wide alarms), however often the
    reading breaches while one is already open.
    """
    return store.fetch_one(
        f"{ALARM_SELECT} WHERE alarms.rule_id = ? AND alarms.status != 'cleared'"
        " AND ((? IS NULL AND alarms.asset_id IS NULL) OR alarms.asset_id = ?)"
        " ORDER BY alarms.raised_at, alarms.code LIMIT 1",
        (rule_id, asset_id, asset_id),
    )


def require_rule_active(rule: Row) -> None:
    if rule["status"] != "active" or not rule["enabled"]:
        raise ConflictError(
            f"alarm rule {rule['code']} is {rule['status']} and cannot raise",
            code="rule_not_active",
        )


def alarm_asset_id(store: Store, rule: Row, asset_code: str | None) -> int | None:
    """Asset an alarm belongs to: the rule's, or a validated override.

    A site-wide rule may raise per asset; an asset-scoped rule may
    only raise for its own asset.
    """
    if asset_code is None:
        return int(rule["asset_id"]) if rule["asset_id"] is not None else None
    asset = get_asset_row(store, asset_code)
    if int(asset["site_id"]) != int(rule["site_id"]):
        raise ValidationError(
            f"asset {asset_code} is not at site {rule['site_code']}",
            code="asset_site_mismatch",
        )
    if rule["asset_id"] is not None and int(asset["id"]) != int(rule["asset_id"]):
        raise ValidationError(
            f"alarm rule {rule['code']} is scoped to asset {rule['asset_code']},"
            f" not {asset_code}",
            code="asset_rule_mismatch",
        )
    return int(asset["id"])


def _peak(comparator: str, current: int, value: int) -> int:
    """Most extreme value seen, in the direction the rule watches."""
    return max(current, value) if comparator == "above" else min(current, value)


def _default_message(rule: Row, value_milli: int) -> str:
    return (
        f"{rule['metric']} {format_milliunits(value_milli)} {rule['comparator']}"
        f" threshold {format_milliunits(int(rule['threshold_milli']))}"
        f" ({rule['name']})"
    )


def insert_alarm(
    store: Store,
    actor: str,
    rule: Row,
    *,
    code: str,
    asset_id: int | None,
    value_milli: int,
    at: datetime,
    message: str,
) -> Row:
    stamp = format_instant(at)
    alarm_id = store.execute(
        "INSERT INTO alarms(code, rule_id, site_id, asset_id, severity, status,"
        " raised_at, peak_value_milli, last_value_milli, raise_count, message,"
        " created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'active', ?, ?, ?, 1,"
        " ?, ?, ?)",
        (
            code,
            rule["id"],
            rule["site_id"],
            asset_id,
            rule["severity"],
            stamp,
            value_milli,
            value_milli,
            message or _default_message(rule, value_milli),
            stamp,
            stamp,
        ),
    )
    record_event(store, alarm_id, at, actor, "raised", f"value={value_milli}")
    store.audit(actor, "alarm.raise", "alarm", code, f"rule {rule['code']}")
    return alarm_row(store, code)


def re_raise(
    store: Store, actor: str, rule: Row, alarm: Row, *, value_milli: int, at: datetime
) -> Row:
    """Count another breach against the open alarm instead of duplicating it."""
    if at < parse_instant(str(alarm["raised_at"])):
        raise ValidationError(
            f"re-raise at {format_instant(at)} predates alarm {alarm['code']}"
            f" raised at {alarm['raised_at']}",
            code="out_of_order",
        )
    peak = _peak(str(rule["comparator"]), int(alarm["peak_value_milli"]), value_milli)
    store.execute(
        "UPDATE alarms SET peak_value_milli = ?, last_value_milli = ?,"
        " raise_count = raise_count + 1, updated_at = ? WHERE id = ?",
        (peak, value_milli, format_instant(at), alarm["id"]),
    )
    record_event(
        store, int(alarm["id"]), at, actor, "re_raised", f"value={value_milli} peak={peak}"
    )
    store.audit(actor, "alarm.re_raise", "alarm", str(alarm["code"]), f"rule {rule['code']}")
    return alarm_row(store, str(alarm["code"]))


def next_alarm_code(store: Store) -> str:
    """First free ``ALM-NNNN`` code, for raises the operator did not name."""
    row = store.fetch_one("SELECT COUNT(*) AS n FROM alarms")
    number = int(row["n"]) + 1 if row else 1
    while store.fetch_one("SELECT id FROM alarms WHERE code = ?", (f"ALM-{number:04d}",)):
        number += 1
    return f"ALM-{number:04d}"
