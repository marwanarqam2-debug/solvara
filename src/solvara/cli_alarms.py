"""CLI for alarm rules, alarms and alarm reports."""

from __future__ import annotations

import argparse
from datetime import datetime

from solvara import alarm_eval, alarm_ops, alarm_reports, alarms
from solvara import cli_common as cc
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


def _rule_action(name: str, help_text: str, action: object) -> cc.CommandSpec:
    return (
        name,
        help_text,
        _E("alarm_rule", _RULE, lambda a, s, u: action(s, u, a.code)),  # type: ignore[operator]
        (_C,),
    )


def _alarm_at_action(name: str, help_text: str, action: object) -> cc.CommandSpec:
    return (
        name,
        help_text,
        _E("alarm", _ALARM, lambda a, s, u: action(s, u, a.code, at=_at(a))),  # type: ignore[operator]
        (_C, _AT),
    )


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
            _rule_action("disable", "disable an alarm rule", alarms.disable_rule),
            _rule_action("enable", "re-enable a disabled alarm rule", alarms.enable_rule),
            _rule_action("retire", "retire an alarm rule for good", alarms.retire_rule),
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
            _alarm_at_action("ack", "acknowledge an active alarm", alarm_ops.ack_alarm),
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
            _alarm_at_action("unshelve", "return a shelved alarm", alarm_ops.unshelve_alarm),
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


def _report_lines(report: Payload, summary: str) -> list[str]:
    scalars = {key: value for key, value in report.items() if not isinstance(value, list | dict)}
    return [summary, *kv(scalars, cc.all_keys(scalars))]


def _kpis(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = alarm_reports.kpis(
        store,
        site_code=args.site,
        start=parse_instant(str(args.from_at), "from"),
        end=parse_instant(str(args.to_at), "to"),
    )
    summary = (
        f"{report['site']}: raised {report['raised']}, cleared {report['cleared']},"
        f" open {report['open']}, MTTA {report['mtta_seconds']}s,"
        f" MTTR {report['mttr_seconds']}s"
    )
    return {"report": report}, _report_lines(report, summary), 0


def _escalations(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = alarm_reports.escalation_check(
        store,
        require_actor(str(args.actor)),
        at=parse_instant(str(args.at), "at"),
        site_code=args.site,
    )
    lines = [
        f"{item['code']} {item['severity']} unacknowledged {item['age_seconds']}s"
        f" (limit {item['limit_minutes']}m)"
        + (" [newly escalated]" if item["newly_escalated"] else "")
        for item in report["escalations"]
    ] or ["no escalated alarms"]
    return {"report": report}, lines, 1 if report["count"] else 0


def _flood(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = alarm_reports.flood_check(
        store,
        site_code=args.site,
        start=parse_instant(str(args.from_at), "from"),
        end=parse_instant(str(args.to_at), "to"),
        threshold=args.threshold,
    )
    verdict = "FLOODING" if report["flooding"] else "not flooding"
    summary = f"{report['site']}: {report['raises']} raises, threshold {report['threshold']}"
    return {"report": report}, [f"{summary} — {verdict}"], 1 if report["flooding"] else 0


def _stale(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = alarm_reports.stale_alarms(
        store,
        at=parse_instant(str(args.at), "at"),
        site_code=args.site,
        min_age_seconds=args.min_age_seconds,
    )
    lines = [
        f"{item['code']} {item['severity']} {item['status']}"
        f" raised {item['raised_at']} age {item['age_seconds']}s"
        for item in report["alarms"]
    ] or ["no stale alarms"]
    return {"report": report}, lines, 1 if report["count"] else 0


def register_reports(sub: cc.SubParsers) -> None:
    cc.command_group(
        sub,
        "alarm-report",
        "alarm escalations, floods, staleness and KPIs",
        (
            (
                "kpis",
                "alarm KPIs for one site over a window",
                _kpis,
                (_A("--site", **_REQ), cc.FROM_ARG, cc.TO_ARG),
            ),
            (
                "escalations",
                "flag and list alarms past their ack limit (exit 1 if any)",
                _escalations,
                (_A("--at", **_REQ), _A("--site")),
            ),
            (
                "flood",
                "raise flood check for one site (exit 1 if flooding)",
                _flood,
                (
                    _A("--site", **_REQ),
                    cc.FROM_ARG,
                    cc.TO_ARG,
                    _A("--threshold", type=int, default=alarm_reports.DEFAULT_FLOOD_THRESHOLD),
                ),
            ),
            (
                "stale",
                "open alarms older than a minimum age (exit 1 if any)",
                _stale,
                (
                    _A("--at", **_REQ),
                    _A("--site"),
                    _A(
                        "--min-age-seconds",
                        type=int,
                        default=alarm_reports.DEFAULT_STALE_SECONDS,
                    ),
                ),
            ),
        ),
    )
