"""Report, transfer, health, metrics, error-log and user commands.

Split from ``cli_reporting`` at the head seam: field specs and report-line declarations
live here; mutations stay in ``cli_reporting``, which
import surface.
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

from solvara import backup_drill, ops_health, reconciliation, reporting, transfer
from solvara.cli_common import (
    lines_handler,
    path_handler,
    window_lines_handler,
    window_report_handler,
)
from solvara.cli_fields import report_lines
from solvara.observability import log_event
from solvara.render import Payload, table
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


def _backup_drill(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    result = backup_drill.drill_backup(
        store,
        Path(args.path),
        expected_sha256=str(getattr(args, "checksum", "") or ""),
        expected_schema=getattr(args, "expect_schema", None),
        allow_drift=bool(getattr(args, "allow_drift", False)),
    )
    verdict = "passed" if result["valid"] else "FAILED"
    lines = [
        f"backup drill {verdict}: schema {result['schema_version']}"
        f" (live {result['live_schema_version']})"
        f" integrity {result['integrity']}"
        f" tables {result['table_count']}/{result['live_table_count']}"
        f" rows {result['total_rows']}/{result['live_total_rows']}"
        f" manifest checksum {'match' if result['manifest_checksum_match'] else 'MISMATCH'}"
        f" file sha256 {str(result['file_sha256'])[:12]}"
    ]
    if result["migrated_to"] is not None:
        lines.append(f"scratch copy migrated to schema {result['migrated_to']}")
    # Passing checks are noise in text mode (as in health); every
    # warning, drift and failure gets its line, then the per-table
    # count differences an operator would chase first.
    lines += [
        f"{check['status']} {check['name']}: {check['detail']}"
        for check in result["checks"]
        if check["status"] != "pass"
    ]
    mismatched = result["mismatched_tables"]
    lines += [
        f"count {row['table']}: backup {row['backup_rows']} live {row['live_rows']}"
        for row in mismatched[:20]
    ]
    if len(mismatched) > 20:
        lines.append(f"count ... and {len(mismatched) - 20} more tables differ")
    # --strict promotes warnings (loose permissions, WAL sidecar)
    # to a failing exit for cron wrappers, as in health; the
    # payload and its valid flag are unchanged either way.
    strict = bool(getattr(args, "strict", False)) and bool(result["warnings"])
    return {"backup_drill": result}, lines, 0 if result["valid"] and not strict else 1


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
        component="health",
        # Degraded/warning health is exactly what a log-stream alert
        # keys on, so it must not hide at info level.
        level=logging.WARNING if result["status"] != "ok" or result["warnings"] else logging.INFO,
        health_status=result["status"],
        failed_checks=result["failed_checks"],
        warnings=result["warnings"],
        disk_free_bp=result["disk_free_bp"],
        error_report_count=result["error_report_count"],
        error_log_total=result["error_log_total"],
        error_log_crashes=result["error_log_crashes"],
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
