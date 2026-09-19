"""Report, transfer, health, metrics, error-log and user commands."""

from __future__ import annotations  # noqa: I001

import argparse
import json
from pathlib import Path
from typing import Any

from solvara import access, error_log, ops_health
from solvara.cli_common import (
    CODE_ARG,
    FROM_ARG,
    SITE_ARG,
    TO_ARG,
    arg,
    cmd,
    command_group,
    entity_handler,
    list_handler,
    single_command,
    status_handler,
)
from solvara.error_reports import report_dir
from solvara.errors import NotFoundError
from solvara.render import Payload, kv, table
from solvara.store import Store

from solvara.cli_reporting_fields import (
    _site_report as _site_report,
    _asset_report as _asset_report,
    _fleet_report as _fleet_report,
    _outage_lines as _outage_lines,
    _outage_report as _outage_report,
    _reconciliation_lines as _reconciliation_lines,
    _reconciliation_report as _reconciliation_report,
    _export as _export,
    _backup as _backup,
    _backup_drill as _backup_drill,
    _restore_build as _restore_build,
    _restore as _restore,
    _import as _import,
    _verify as _verify,
    _health as _health,
)


def _metrics(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    result = ops_health.metrics(store)
    if getattr(args, "prometheus", False):
        return {"metrics": result}, ops_health.prometheus_text(result).splitlines(), 0
    flat = {key: value for key, value in result.items() if not isinstance(value, dict)}
    lines = kv(flat, [(key, key) for key in flat])
    for key, value in result.items():
        if isinstance(value, dict):
            rendered = ", ".join(f"{name} {count}" for name, count in sorted(value.items()))
            lines.append(f"{key}: {rendered or 'none'}")
    return {"metrics": result}, lines, 0


def _error_dir(args: argparse.Namespace, store: Store) -> Path:
    # The inspection commands read exactly where the failure funnel
    # writes: --error-report-dir / SOLVARA_ERROR_REPORT_DIR / <db>.errors.
    return report_dir(store.path, str(getattr(args, "error_report_dir", "") or ""))


def _errors_list(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    entries, corrupt = error_log.read_entries(_error_dir(args, store))
    rows = error_log.filter_entries(
        entries,
        code=str(args.code or ""),
        kind=str(args.kind or ""),
        command=str(args.command_filter or ""),
        limit=int(args.limit),
    )
    payload: Payload = {"errors": rows, "count": len(rows), "corrupt_lines": corrupt}
    lines = table(rows, ["ts", "kind", "error", "command", "actor", "report_id"])
    return payload, lines, 0


def _errors_show(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    directory = _error_dir(args, store)
    entries, _corrupt = error_log.read_entries(directory)
    entry = error_log.find_entry(entries, str(args.id))
    if entry is None:
        raise NotFoundError(f"no error log entry matches {args.id!r}", code="error_entry_not_found")
    shown: Payload = dict(entry)
    # The full report (traceback for crashes) joins the index entry
    # when pruning has not removed it yet; after pruning the log
    # line is the surviving record and says so.
    report_file = directory / str(entry.get("report_file", ""))
    shown["report_available"] = report_file.is_file()
    if shown["report_available"]:
        try:
            shown["report"] = json.loads(report_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            shown["report_available"] = False
    lines = kv(shown, [(key, key) for key in shown if key != "report"])
    return {"error_entry": shown}, lines, 0


def _errors_summary(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    summary = error_log.summarize(_error_dir(args, store))
    lines = [
        f"{summary['total']} errors ({summary['crashes']} crashes)"
        f" first {summary['first_at']} last {summary['last_at']}"
    ]
    lines += [f"{code}: {count}" for code, count in summary["by_code"].items()]
    # Exit 1 when crashes are on record so a cron wrapper can alert
    # on the summary alone; typed refusals are routine answers.
    return {"error_summary": summary}, lines, 1 if summary["crashes"] else 0


def _errors_trend(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    trend = error_log.trend(
        _error_dir(args, store),
        days=int(args.days),
        as_of=str(args.as_of) if args.as_of else None,
    )
    share_bp = trend["crash_share_bp"]
    share = f"{share_bp / 100:.1f}% crashes" if share_bp is not None else "no entries"
    lines = [
        f"{trend['total']} errors ({trend['crashes']} crashes, {share})"
        f" in {trend['days']} days {trend['window_start']}..{trend['window_end']}"
    ]
    if trend["busiest_day"] is not None:
        busiest = trend["busiest_day"]
        lines.append(
            f"busiest {busiest['date']}: {busiest['total']}"
            f" ({busiest['crashes']} crashes),"
            f" {trend['active_days']} active days, {trend['quiet_days']} quiet"
        )
    change_bp = trend["change_bp"]
    change = f"{change_bp / 100:+.1f}%" if change_bp is not None else "n/a"
    lines.append(
        f"previous {trend['days']} days: {trend['previous_total']}"
        f" ({trend['previous_crashes']} crashes), change {trend['change']:+d} ({change})"
    )
    lines += [f"{code}: {count}" for code, count in trend["by_code"].items()]
    # Active days only in text: the JSON series carries every
    # bucket, but thirty (or 3660) zero lines bury the days that
    # broke. Undated/corrupt counts surface when nonzero because
    # they are entries the trend could not place, not noise.
    for row in trend["by_day"]:
        if row["total"]:
            codes = ", ".join(f"{code} {count}" for code, count in row["by_code"].items())
            lines.append(f"{row['date']}: {row['total']} ({row['crashes']} crashes) {codes}")
    if trend["undated"] or trend["corrupt_lines"]:
        lines.append(
            f"undated {trend['undated']}, corrupt_lines {trend['corrupt_lines']}"
            " (counted, not bucketed)"
        )
    # Exit 1 when crashes fall inside the window, mirroring the
    # summary's alert contract but scoped: a crash that aged out
    # of the window stops alerting, which is what makes the trend
    # pollable by a wrapper that summary would keep waking.
    return {"error_trend": trend}, lines, 1 if trend["crashes"] else 0


_user_add = entity_handler(
    "user",
    [],
    lambda a, s, actor: access.add_user(s, actor, code=a.code, name=a.name, role=a.role),
)
_user_list = list_handler(
    "users",
    ["code", "name", "role", ("status", "status")],
    lambda a, s: access.list_users(s),
)


_user_status = status_handler("user", access.set_user_status)


def register(sub: Any) -> None:
    command_group(
        sub,
        "report",
        "performance reports",
        (
            cmd("site", "one site performance", _site_report, SITE_ARG, FROM_ARG, TO_ARG),
            cmd(
                "reconciliation",
                "settlement/billing reconciliation",
                _reconciliation_report,
                arg("--site"),
            ),
            cmd(
                "asset",
                "one asset availability and MTBF/MTTR",
                _asset_report,
                arg("--asset", required=True),
                FROM_ARG,
                TO_ARG,
            ),
            cmd(
                "outages",
                "outage Pareto by cause and asset",
                _outage_report,
                FROM_ARG,
                TO_ARG,
                arg("--site"),
            ),
            cmd("fleet", "all sites performance", _fleet_report, FROM_ARG, TO_ARG),
        ),
    )
    single_command(sub, "export", "export all data as JSON", _export, (arg("path"),))
    single_command(
        sub,
        "import",
        "import a JSON export",
        _import,
        (arg("path"), arg("--dry-run", action="store_true")),
    )
    single_command(sub, "verify", "validate a JSON export", _verify, (arg("path"),))
    single_command(sub, "backup", "back up the database", _backup, (arg("path"),))
    single_command(
        sub,
        "backup-drill",
        "prove a backup restores into scratch and matches the live database",
        _backup_drill,
        (
            arg("path"),
            arg("--checksum", default="", help="expected SHA-256 of the backup file"),
            arg("--expect-schema", type=int, help="expected backup schema version"),
            arg(
                "--allow-drift",
                action="store_true",
                help="report differences from the live database without failing",
            ),
            arg("--strict", action="store_true", help="exit 1 on warnings too"),
        ),
    )
    single_command(
        sub,
        "restore",
        "restore a backup",
        _restore,
        (
            arg("path"),
            arg("--to", required=True),
            arg("--force", action="store_true"),
        ),
    )
    single_command(
        sub,
        "health",
        "database health",
        _health,
        (arg("--strict", action="store_true", help="exit 1 on warnings too"),),
    )
    single_command(
        sub,
        "metrics",
        "operational metrics",
        _metrics,
        (arg("--prometheus", action="store_true", help="Prometheus text exposition"),),
    )

    command_group(
        sub,
        "errors",
        "persistent error log inspection",
        (
            cmd(
                "list",
                "recent error log entries, oldest first",
                _errors_list,
                arg("--code", help="only this stable error code"),
                arg("--kind", choices=("error", "crash")),
                arg("--command", dest="command_filter", help="only this command path"),
                arg("--limit", type=int, default=50, help="newest N (0 = all)"),
            ),
            cmd(
                "show",
                "one entry by report id, id prefix or request id",
                _errors_show,
                arg("id"),
            ),
            cmd(
                "summary",
                "error totals by code/kind/command (exit 1 if crashes)",
                _errors_summary,
            ),
            cmd(
                "trend",
                "errors per day/code/kind over a window (exit 1 if crashes in window)",
                _errors_trend,
                arg(
                    "--days",
                    type=int,
                    default=error_log.DEFAULT_TREND_DAYS,
                    help=f"window length in days, 1..{error_log.MAX_TREND_DAYS}",
                ),
                arg("--as-of", help="last day of window YYYY-MM-DD (default today UTC)"),
            ),
        ),
    )
    command_group(
        sub,
        "user",
        "user accounts and roles",
        (
            cmd(
                "add",
                "add a user (first must be admin)",
                _user_add,
                CODE_ARG,
                arg("--name", required=True),
                arg("--role", required=True, choices=access.ROLES),
            ),
            cmd("list", "list users", _user_list),
            cmd(
                "status",
                "activate or disable a user",
                _user_status,
                CODE_ARG,
                arg("status", choices=("active", "disabled")),
            ),
        ),
    )
