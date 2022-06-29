"""SCADA-style alarm rules and threshold evaluation.

A rule watches one metric at a site (optionally one asset) and
raises an alarm when a reading breaches its threshold beyond the
deadband. The deadband is hysteresis: an ``above`` rule raises
strictly above ``threshold + deadband`` and only auto-clears back
at or below ``threshold``, so a value hovering in between neither
re-raises nor clears. A rule may also demand the breach persist
for ``delay_seconds`` before raising; the first breaching reading
starts that clock (``pending_since``) and any non-breaching
reading resets it. Values are integer milli-units throughout, so
threshold arithmetic is exact for every metric kind.
"""

from __future__ import annotations

from datetime import datetime

from solvara import entity, validate
from solvara.alarm_state import (
    alarm_asset_id,
    insert_alarm,
    open_alarm,
    present_alarm,
    re_raise,
    require_rule_active,
)
from solvara.assets import get_asset_row
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc
from solvara.units import format_milliunits, require_non_negative

METRICS = ("power", "temperature", "soc", "voltage", "frequency", "status")
COMPARATORS = ("above", "below")
SEVERITIES = ("info", "warning", "major", "critical")
RULE_STATUSES = ("active", "disabled", "retired")
ALARM_STATUSES = ("active", "acknowledged", "shelved", "cleared")
EVENT_KINDS = (
    "raised",
    "acknowledged",
    "shelved",
    "unshelved",
    "cleared",
    "escalated",
    "re_raised",
)
# Minutes an unacknowledged active alarm may age before it counts
# as escalated; info alarms never escalate.
ESCALATION_MINUTES: dict[str, int | None] = {
    "critical": 15,
    "major": 60,
    "warning": 240,
    "info": None,
}
MAX_DELAY_SECONDS = 86_400

_RULE_SELECT = (
    "SELECT alarm_rules.*, sites.code AS site_code, assets.code AS asset_code"
    " FROM alarm_rules JOIN sites ON sites.id = alarm_rules.site_id"
    " LEFT JOIN assets ON assets.id = alarm_rules.asset_id"
)
_RULE_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    ("asset", "asset_code"),
    "name",
    "metric",
    "comparator",
    "threshold_milli",
    ("threshold", lambda r: format_milliunits(int(r["threshold_milli"]))),
    "severity",
    "deadband_milli",
    "delay_seconds",
    ("enabled", lambda r: bool(r["enabled"])),
    "status",
    "pending_since",
    "created_at",
    "updated_at",
)
rule_row = entity.row_lookup(_RULE_SELECT, "alarm_rules", "alarm rule")


def resolve_site_asset(
    store: Store, site_code: str, asset_code: str | None
) -> tuple[Row, int | None]:
    """Site row plus optional asset id, refusing a foreign asset."""
    site = get_site_row(store, site_code)
    if asset_code is None:
        return site, None
    asset = get_asset_row(store, asset_code)
    if int(asset["site_id"]) != int(site["id"]):
        raise ValidationError(
            f"asset {asset_code} is not at site {site_code}",
            code="asset_site_mismatch",
        )
    return site, int(asset["id"])


def add_rule(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    metric: str,
    comparator: str,
    threshold_milli: int,
    severity: str,
    asset_code: str | None = None,
    deadband_milli: int = 0,
    delay_seconds: int = 0,
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    metric = validate.require_choice(metric, METRICS, "metric")
    comparator = validate.require_choice(comparator, COMPARATORS, "comparator")
    severity = validate.require_choice(severity, SEVERITIES, "severity")
    require_non_negative(deadband_milli, "deadband")
    if not 0 <= delay_seconds <= MAX_DELAY_SECONDS:
        raise ValidationError(
            f"delay_seconds must be between 0 and {MAX_DELAY_SECONDS}",
            code="out_of_range",
        )
    stamp = format_instant(now_utc())
    with store.transaction():
        site, asset_id = resolve_site_asset(store, site_code, asset_code)
        entity.require_unique_code(store, "alarm_rules", code, "alarm rule")
        store.execute(
            "INSERT INTO alarm_rules(code, site_id, asset_id, name, metric,"
            " comparator, threshold_milli, severity, deadband_milli,"
            " delay_seconds, enabled, status, pending_since, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 'active',"
            " NULL, ?, ?)",
            (
                code,
                site["id"],
                asset_id,
                name,
                metric,
                comparator,
                threshold_milli,
                severity,
                deadband_milli,
                delay_seconds,
                stamp,
                stamp,
            ),
        )
        store.audit(
            actor,
            "alarm_rule.add",
            "alarm_rule",
            code,
            f"{metric} {comparator} {format_milliunits(threshold_milli)}"
            f" at {site_code} severity={severity}",
        )
        return entity.present(rule_row(store, code), _RULE_SPEC)


def get_rule(store: Store, code: str) -> Payload:
    return entity.present(rule_row(store, code), _RULE_SPEC)


list_rules = entity.lister(
    "list_rules",
    _RULE_SELECT,
    _RULE_SPEC,
    "alarm_rules.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("asset_code", "assets.code", validate.optional_code),
        ("status", "alarm_rules.status", validate.choice_filter(RULE_STATUSES, "status")),
        (
            "severity",
            "alarm_rules.severity",
            validate.choice_filter(SEVERITIES, "severity"),
        ),
        ("metric", "alarm_rules.metric", validate.choice_filter(METRICS, "metric")),
    ),
)


_RULE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("disabled", "retired"),
    "disabled": ("active", "retired"),
    "retired": (),
}


def _move_rule(store: Store, actor: str, code: str, target: str, verb: str) -> Payload:
    """Move a rule, keeping ``enabled`` and the delay clock in step.

    Disabling or retiring also drops any pending breach, so a rule
    brought back later starts its delay from the next reading
    rather than raising on a stale clock.
    """
    with store.transaction():
        row = rule_row(store, code)
        entity.check_transition(
            "alarm rule", str(row["code"]), str(row["status"]), target, _RULE_TRANSITIONS
        )
        store.execute(
            "UPDATE alarm_rules SET status = ?, enabled = ?,"
            " pending_since = NULL, updated_at = ? WHERE id = ?",
            (target, 1 if target == "active" else 0, format_instant(now_utc()), row["id"]),
        )
        store.audit(
            actor,
            f"alarm_rule.{verb}",
            "alarm_rule",
            str(row["code"]),
            f"{row['status']}->{target}",
        )
        return entity.present(rule_row(store, code), _RULE_SPEC)


def disable_rule(store: Store, actor: str, code: str) -> Payload:
    return _move_rule(store, actor, code, "disabled", "disable")


def enable_rule(store: Store, actor: str, code: str) -> Payload:
    return _move_rule(store, actor, code, "active", "enable")


def retire_rule(store: Store, actor: str, code: str) -> Payload:
    return _move_rule(store, actor, code, "retired", "retire")


def raise_alarm(
    store: Store,
    actor: str,
    *,
    code: str,
    rule_code: str,
    value_milli: int,
    at: datetime,
    asset_code: str | None = None,
    message: str = "",
) -> Payload:
    """Raise manually, or count a re-raise on the open alarm.

    A manual raise bypasses threshold and delay (the operator saw
    something the reading did not say) but never the rule lifecycle:
    a disabled or retired rule raises nothing, by hand or otherwise.
    """
    code = validate.require_code(code)
    message = validate.optional_text(message, "message")
    with store.transaction():
        rule = rule_row(store, rule_code)
        require_rule_active(rule)
        asset_id = alarm_asset_id(store, rule, asset_code)
        existing = open_alarm(store, int(rule["id"]), asset_id)
        if existing is not None:
            if code != existing["code"]:
                entity.require_unique_code(store, "alarms", code, "alarm")
            row = re_raise(store, actor, rule, existing, value_milli=value_milli, at=at)
            return {**present_alarm(row), "deduplicated": True}
        entity.require_unique_code(store, "alarms", code, "alarm")
        row = insert_alarm(
            store,
            actor,
            rule,
            code=code,
            asset_id=asset_id,
            value_milli=value_milli,
            at=at,
            message=message,
        )
        return {**present_alarm(row), "deduplicated": False}
