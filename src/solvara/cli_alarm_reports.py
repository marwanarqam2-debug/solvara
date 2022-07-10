"""CLI for alarm reports: KPIs, escalations, floods, staleness."""

from __future__ import annotations

import argparse

from solvara import alarm_reports
from solvara import cli_common as cc
from solvara.render import Payload, kv
from solvara.store import Store
from solvara.timeutil import parse_instant
from solvara.validate import require_actor

_REQ = {"required": True}
_A = cc.arg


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
