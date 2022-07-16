"""CLI for alarm rules, alarms and alarm reports."""

from __future__ import annotations

import argparse
from datetime import datetime

from solvara import alarm_eval, alarm_ops, alarms
from solvara import cli_common as cc
from solvara.cli_alarm_reports import register_reports
from solvara.render import Payload, kv
from solvara.store import Store
from solvara.timeutil import now_utc, parse_instant
from solvara.units import parse_milliunits
from solvara.validate import require_actor

_RULE: cc.Columns = [
    "code",
    "site",
    "asset",
    "name",
    "metric",
    "comparator",
    "threshold",
    "severity",
    "deadband_milli",
    "delay_seconds",
    "enabled",
    "status",
]
_ALARM: cc.Columns = [
    "code",
    "rule",
    "site",
    "asset",
    "severity",
    "status",
    "raised_at",
    "peak_value",
    "last_value",
    "raise_count",
    "message",
]
_REQ = {"required": True}
_E, _L, _S, _A, _C = (cc.entity_handler, cc.list_handler, cc.show_handler, cc.arg, cc.CODE_ARG)
_AT = _A("--at")


def _at(args: argparse.Namespace) -> datetime:
    """Operator-supplied instant, or now when the flag is omitted."""
    return parse_instant(str(args.at), "at") if args.at else now_utc()


def _show_alarm(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    alarm = alarm_ops.get_alarm(store, str(args.code))
    lines = kv(alarm, _ALARM)
    lines += [
        f"event  {event['at']} {event['kind']} by {event['actor']}"
        + (f" — {event['detail']}" if event["detail"] else "")
        for event in alarm["events"]
    ]
    return {"alarm": alarm}, lines, 0


def _evaluate(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    result = alarm_eval.evaluate(
        store,
        require_actor(str(args.actor)),
        rule_code=args.rule,
        value_milli=parse_milliunits(args.value, "value"),
        at=parse_instant(str(args.at), "at"),
        asset_code=args.asset,
        code=args.code,
        message=args.message or "",
    )
    alarm = result["alarm"]
    suffix = f" alarm {alarm['code']} ({alarm['status']})" if alarm else ""
    line = f"{result['rule']}: {result['outcome']} [{result['zone']}]{suffix}"
    if result["outcome"] == "pending":
        line += f", {result['delay_remaining_seconds']}s of delay remaining"
    return {"evaluation": result}, [line], 0


def _code_action(
    key: str,
    columns: cc.Columns,
    name: str,
    help_text: str,
    action: object,
    *,
    timed: bool = False,
) -> cc.CommandSpec:
    """One-code mutation command, optionally carrying an --at instant."""
    if timed:
        handler = _E(key, columns, lambda a, s, u: action(s, u, a.code, at=_at(a)))  # type: ignore[operator]
        return name, help_text, handler, (_C, _AT)
    handler = _E(key, columns, lambda a, s, u: action(s, u, a.code))  # type: ignore[operator]
    return name, help_text, handler, (_C,)


def register(sub: cc.SubParsers) -> None:
    cc.command_group(
        sub,
        "alarm-rule",
        "SCADA alarm rules",
        (
            (
                "add",
                "add an alarm rule",
                _E(
                    "alarm_rule",
                    _RULE,
                    lambda a, s, u: alarms.add_rule(
                        s,
                        u,
                        code=a.code,
                        site_code=a.site,
                        asset_code=a.asset,
                        name=a.name,
                        metric=a.metric,
                        comparator=a.comparator,
                        threshold_milli=parse_milliunits(a.threshold, "threshold"),
                        severity=a.severity,
                        deadband_milli=parse_milliunits(a.deadband, "deadband"),
                        delay_seconds=a.delay_seconds,
                    ),
                ),
                (
                    _C,
                    _A("--site", **_REQ),
                    _A("--asset"),
                    _A("--name", **_REQ),
                    _A("--metric", choices=alarms.METRICS, **_REQ),
                    _A("--comparator", choices=alarms.COMPARATORS, **_REQ),
                    _A("--threshold", **_REQ),
                    _A("--severity", choices=alarms.SEVERITIES, **_REQ),
                    _A("--deadband", default="0"),
                    _A("--delay-seconds", type=int, default=0),
                ),
            ),
            (
                "list",
                "list alarm rules",
                _L(
                    "alarm_rules",
                    _RULE,
                    lambda a, s: alarms.list_rules(
                        s,
                        site_code=a.site,
                        asset_code=a.asset,
                        status=a.status,
                        severity=a.severity,
                        metric=a.metric,
                    ),
                ),
                (
                    _A("--site"),
                    _A("--asset"),
                    _A("--status", choices=alarms.RULE_STATUSES),
                    _A("--severity", choices=alarms.SEVERITIES),
                    _A("--metric", choices=alarms.METRICS),
                ),
            ),
            ("show", "show one alarm rule", _S("alarm_rule", _RULE, alarms.get_rule), (_C,)),
            _code_action(
                "alarm_rule", _RULE, "disable", "disable an alarm rule", alarms.disable_rule
            ),
            _code_action(
                "alarm_rule", _RULE, "enable", "re-enable a disabled alarm rule", alarms.enable_rule
            ),
            _code_action(
                "alarm_rule", _RULE, "retire", "retire an alarm rule for good", alarms.retire_rule
            ),
        ),
    )
    cc.command_group(
        sub,
        "alarm",
        "raised alarms",
        (
            (
                "raise",
                "raise an alarm manually against a rule",
                _E(
                    "alarm",
                    _ALARM,
                    lambda a, s, u: alarms.raise_alarm(
                        s,
                        u,
                        code=a.code,
                        rule_code=a.rule,
                        value_milli=parse_milliunits(a.value, "value"),
                        at=parse_instant(str(a.at), "at"),
                        asset_code=a.asset,
                        message=a.message or "",
                    ),
                ),
                (
                    _C,
                    _A("--rule", **_REQ),
                    _A("--value", **_REQ),
                    _A("--at", **_REQ),
                    _A("--asset"),
                    _A("--message"),
                ),
            ),
            (
                "list",
                "list alarms",
                _L(
                    "alarms",
                    _ALARM,
                    lambda a, s: alarm_ops.list_alarms(
                        s,
                        site_code=a.site,
                        asset_code=a.asset,
                        rule_code=a.rule,
                        status=a.status,
                        severity=a.severity,
                    ),
                ),
                (
                    _A("--site"),
                    _A("--asset"),
                    _A("--rule"),
                    _A("--status", choices=alarms.ALARM_STATUSES),
                    _A("--severity", choices=alarms.SEVERITIES),
                ),
            ),
            ("show", "show one alarm with its events", _show_alarm, (_C,)),
            _code_action(
                "alarm",
                _ALARM,
                "ack",
                "acknowledge an active alarm",
                alarm_ops.ack_alarm,
                timed=True,
            ),
            (
                "shelve",
                "shelve an alarm until an instant, with a reason",
                _E(
                    "alarm",
                    _ALARM,
                    lambda a, s, u: alarm_ops.shelve_alarm(
                        s,
                        u,
                        a.code,
                        at=_at(a),
                        until=parse_instant(str(a.until), "until"),
                        reason=a.reason,
                    ),
                ),
                (_C, _A("--until", **_REQ), _A("--reason", **_REQ), _AT),
            ),
            _code_action(
                "alarm",
                _ALARM,
                "unshelve",
                "return a shelved alarm",
                alarm_ops.unshelve_alarm,
                timed=True,
            ),
            (
                "clear",
                "clear an open alarm with a note",
                _E(
                    "alarm",
                    _ALARM,
                    lambda a, s, u: alarm_ops.clear_alarm(s, u, a.code, at=_at(a), note=a.note),
                ),
                (_C, _A("--note", **_REQ), _AT),
            ),
            (
                "evaluate",
                "evaluate one reading against a rule",
                _evaluate,
                (
                    _A("--rule", **_REQ),
                    _A("--value", **_REQ),
                    _A("--at", **_REQ),
                    _A("--asset"),
                    _A("--code"),
                    _A("--message"),
                ),
            ),
        ),
    )
    register_reports(sub)
