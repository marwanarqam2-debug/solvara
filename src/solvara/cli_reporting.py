"""Report, export/import, backup/restore, health, metrics, user commands."""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
from typing import Any

from solvara import access, ops_health, reconciliation, reporting, transfer
from solvara.observability import log_event
from solvara.cli_common import (
    CODE_ARG,
    FROM_ARG,
    SITE_ARG,
    TO_ARG,
    arg,
    cmd,
    command_group,
    entity_handler,
    lines_handler,
    list_handler,
    path_handler,
    single_command,
    status_handler,
    window_lines_handler,
    window_report_handler,
)
from solvara.cli_fields import report_lines
from solvara.render import Payload, kv, table
from solvara.store import Store
from solvara.validate import require_actor

_site_report = window_report_handler(
    lambda a, s, start, end: reporting.site_performance(
        s,
        site_code=a.site,
        start=start,
        end=end,
    ),
    "partial",
)
_asset_report = window_report_handler(
    lambda a, s, start, end: reporting.asset_performance(
        s,
        asset_code=a.asset,
        start=start,
        end=end,
    ),
    "open_outages",
)


_fleet_report = window_lines_handler(
    "report",
    lambda a, s, start, end: reporting.fleet_performance(s, start=start, end=end),
    lambda report: table(
        list(report["sites"]),
        [
            "site",
            ("generation_kwh", "generation kWh"),
            ("capacity_factor", "capacity factor"),
            "availability",
            ("open_faults", "faults"),
            "partial",
        ],
    ),
    "partial",
)


_outage_lines = report_lines(
    "{outages} outages ({unplanned_outages} unplanned), downtime {downtime_seconds}s, "
    "estimated lost {estimated_lost_wh} Wh",
    ("by_cause", ["cause", "outages", ("overlap_seconds", "seconds")]),
)


_outage_report = window_lines_handler(
    "report",
    lambda a, s, start, end: reporting.outage_report(s, start=start, end=end, site_code=a.site),
    _outage_lines,
    "open_outages",
)


def _reconciliation_lines(report: Payload) -> list[str]:
    lines = [
        f"{report['settlement_count']} settlements,"
        f" finalized net {report['finalized_net_usd']} USD,"
        f" {report['problem_count']} problems"
    ]
    lines += [
        f"{p['settlement']} at {p['site']} ({p['status']}):"
        f" {len(p['discrepancies'])} discrepancies,"
        f" unbilled_finalized={p['unbilled_finalized']}"
        for p in report["problems"]
    ]
    return lines


_reconciliation_report = lines_handler(
    "reconciliation",
    lambda a, s: reconciliation.reconciliation_report(s, site_code=a.site),
    _reconciliation_lines,
    lambda report: not report["reconciled"],
)


_export = path_handler(
    "export",
    lambda a, s: transfer.write_export(s, Path(a.path)),
    lambda result: f"exported to {result['path']}",
)
_backup = path_handler(
    "backup",
    lambda a, s: transfer.backup(s, Path(a.path)),
    lambda result: f"backup written to {result['path']} ({result['bytes']} bytes)",
)


def _restore_build(args: argparse.Namespace, store: Store) -> Payload:
    require_actor(args.actor)
    return transfer.restore(Path(args.path), Path(args.to), force=args.force)


_restore = path_handler("restore", _restore_build, lambda result: f"restored to {result['path']}")


def _import(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    result = transfer.read_import(
        store, require_actor(args.actor), Path(args.path), dry_run=bool(args.dry_run)
    )
    verb = "would import" if result["dry_run"] else "imported"
    lines = [f"{verb} {sum(result['imported'].values())} rows, {len(result['failures'])} failures"]
    lines += [f"{f['table']} row {f['row']}: {f['error']}" for f in result["failures"]]
    return {"import": result}, lines, 1 if result["partial"] else 0


def _verify(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    result = transfer.verify_export(store, Path(args.path))
    lines = [
        f"{result['rows']} rows, checksum {result['checksum']},"
        f" {len(result['failures'])} failures"
    ]
    lines += [f"{f['table']} row {f['row']}: {f['error']}" for f in result["failures"]]
    return {"verify": result}, lines, 0 if result["valid"] else 1


def _health(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    result = ops_health.health(store)
    # Correlated with the command lifecycle records, so a wrapper
    # alerting on the log stream sees which checks failed without
    # re-running health or parsing the payload it may not capture.
    log_event(
        "health_checked",
        # Degraded/warning health is exactly what a log-stream alert
        # keys on, so it must not hide at info level.
        level=logging.WARNING if result["status"] != "ok" or result["warnings"] else logging.INFO,
        health_status=result["status"],
        failed_checks=result["failed_checks"],
        warnings=result["warnings"],
        disk_free_bp=result["disk_free_bp"],
        error_report_count=result["error_report_count"],
    )
    lines = [
        f"status {result['status']} schema {result['schema_version']}"
        f" integrity {result['integrity']}"
        f" tables {result['table_count']} rows {result['total_rows']}"
        f" bytes {result['database_bytes']}"
        f" disk_free {result['disk_free_bp'] / 100:.1f}%"
    ]
    # Passing checks are noise in text mode; warnings and failures
    # are the reason a human ran the command, so they get a line
    # each with the detail the JSON payload carries.
    lines += [
        f"{check['status']} {check['name']}: {check['detail']}"
        for check in result["checks"]
        if check["status"] != "pass"
    ]
    degraded = result["status"] != "ok"
    # --strict promotes warnings (freelist bloat, empty audit trail,
    # non-durable journal) to a failing exit for cron wrappers that
    # would rather hear about them than not; the payload is the same.
    strict = bool(getattr(args, "strict", False)) and bool(result["warnings"])
    return {"health": result}, lines, 1 if degraded or strict else 0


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
