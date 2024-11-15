"""Health checks and operational metrics for the local database.

Split out of ``transfer`` (export/import/backup/restore) because
health and metrics answer a different question — "is this database
sound, and what needs attention today?" — and grow on their own
schedule. ``transfer`` re-exports both names so existing callers
keep one import surface.

Health is a list of named checks, each ``pass``, ``warn`` or
``fail`` with a human-readable detail. Only a ``fail`` makes the
overall status ``degraded`` (exit 1 at the CLI): a warning such as
a large freelist or an empty audit trail is worth seeing in the
payload, but paging an operator for it would train them to ignore
the command. Metrics are plain counters over current state; money
and energy detail belong to the settlement, billing and report
commands, not here.
"""

from __future__ import annotations

from datetime import timedelta

from solvara import __version__
from solvara.render import Payload
from solvara.schema import SCHEMA_VERSION
from solvara.store import Store
from solvara.timeutil import format_instant, now_stamp, now_utc

# A freelist past this share of the file means deleted rows are
# holding space a VACUUM would reclaim; below it the overhead is
# normal churn for a working database.
FREELIST_WARN_BP = 2500

# Journal modes that keep a rollback journal on disk. ``memory`` and
# ``off`` trade crash safety for speed and are never a deliberate
# choice for the operations database, so they warn rather than pass.
_DURABLE_JOURNALS = ("delete", "truncate", "persist", "wal")


def _pragma(store: Store, name: str) -> object:
    row = store.fetch_one(f"PRAGMA {name}")
    return next(iter(row.values())) if row else None


def _check(name: str, status: str, detail: str) -> Payload:
    return {"name": name, "status": status, "detail": detail}


def health(store: Store) -> Payload:
    """Database health: named checks plus the facts behind them.

    ``status`` is ``ok`` only when no check fails; warnings are
    listed separately and do not change the exit status. The flat
    fields (``integrity``, ``schema_version``, ``counts``, …) are
    kept alongside ``checks`` so scripts written against the older
    payload keep working.
    """
    integrity = str(_pragma(store, "integrity_check"))
    fk_violations = len(store.fetch_all("PRAGMA foreign_key_check"))
    schema_version = store.schema_version()
    page_count = int(str(_pragma(store, "page_count")))
    page_size = int(str(_pragma(store, "page_size")))
    freelist = int(str(_pragma(store, "freelist_count")))
    journal_mode = str(_pragma(store, "journal_mode"))
    last_audit = store.fetch_one("SELECT MAX(at) AS at FROM audit_log")
    last_audit_at = last_audit["at"] if last_audit else None
    counts = {name: store.count_rows(name) for name in store.table_names()}
    freelist_bp = freelist * 10000 // page_count if page_count else 0

    checks = [
        _check(
            "integrity",
            "pass" if integrity == "ok" else "fail",
            f"SQLite integrity_check: {integrity}",
        ),
        _check(
            "foreign_keys",
            "pass" if fk_violations == 0 else "fail",
            f"{fk_violations} foreign-key violations",
        ),
        _check(
            "schema",
            "pass" if schema_version == SCHEMA_VERSION else "fail",
            f"schema {schema_version}, this build expects {SCHEMA_VERSION}",
        ),
        _check(
            "journal_mode",
            "pass" if journal_mode in _DURABLE_JOURNALS else "warn",
            f"journal mode {journal_mode}"
            + ("" if journal_mode in _DURABLE_JOURNALS else " keeps no on-disk rollback journal"),
        ),
        _check(
            "freelist",
            "warn" if freelist_bp > FREELIST_WARN_BP else "pass",
            f"{freelist} of {page_count} pages free ({freelist_bp / 100:.1f}%)"
            + (
                "; consider VACUUM during a maintenance window"
                if freelist_bp > FREELIST_WARN_BP
                else ""
            ),
        ),
        _check(
            "audit_trail",
            "pass" if last_audit_at else "warn",
            f"most recent audit entry {last_audit_at}"
            if last_audit_at
            else "no audit entries yet; no mutation has been recorded",
        ),
    ]
    failed = [str(c["name"]) for c in checks if c["status"] == "fail"]
    warnings = [str(c["name"]) for c in checks if c["status"] == "warn"]
    return {
        "status": "degraded" if failed else "ok",
        "version": __version__,
        "checked_at": now_stamp(),
        "schema_version": schema_version,
        "schema_expected": SCHEMA_VERSION,
        "integrity": integrity,
        "foreign_key_violations": fk_violations,
        "journal_mode": journal_mode,
        "database_bytes": page_count * page_size,
        "page_count": page_count,
        "page_size": page_size,
        "freelist_pages": freelist,
        "last_audit_at": last_audit_at,
        "audit_entries": counts.get("audit_log", 0),
        "table_count": len(counts),
        "total_rows": sum(counts.values()),
        "checks": checks,
        "failed_checks": failed,
        "warnings": warnings,
        "counts": counts,
    }


def _count(store: Store, sql: str, params: tuple[object, ...] = ()) -> int:
    row = store.fetch_one(sql, params)
    return int(row["n"]) if row else 0


def _by_status(store: Store, table: str) -> dict[str, int]:
    """Row counts grouped by the table's ``status`` column.

    ``table`` is always a literal from this module, never operator
    input, so interpolating the identifier is safe here.
    """
    rows = store.fetch_all(f"SELECT status, COUNT(*) AS n FROM {table} GROUP BY status")  # noqa: S608
    return {str(row["status"]): int(row["n"]) for row in rows}


def metrics(store: Store) -> Payload:
    """Operational counters an operator checks daily.

    Every value is a plain count or watt total over current state.
    The ``*_by_status`` groupings sit beside the flat headline
    counters so a wrapper can alert on one number while a human
    reading the JSON sees where the rest of the fleet sits. Time
    windows (overdue work, permits expiring within a week, audit
    entries in the last day) are computed against the current UTC
    instant, matching the stored timestamp format.
    """
    now = now_utc()
    today = now.date().isoformat()
    stamp = format_instant(now)
    week_ahead = format_instant(now + timedelta(days=7))
    day_ago = format_instant(now - timedelta(days=1))
    page_count = int(str(_pragma(store, "page_count")))
    page_size = int(str(_pragma(store, "page_size")))
    counts = {name: store.count_rows(name) for name in store.table_names()}
    return {
        "sites_total": _count(store, "SELECT COUNT(*) AS n FROM sites"),
        "sites_operating": _count(
            store, "SELECT COUNT(*) AS n FROM sites WHERE status = 'operating'"
        ),
        "sites_by_status": _by_status(store, "sites"),
        "assets_total": _count(store, "SELECT COUNT(*) AS n FROM assets"),
        "assets_operating": _count(
            store, "SELECT COUNT(*) AS n FROM assets WHERE status = 'operating'"
        ),
        "assets_by_status": _by_status(store, "assets"),
        "operating_rated_w": _count(
            store,
            "SELECT COALESCE(SUM(rated_power_w), 0) AS n FROM assets" " WHERE status = 'operating'",
        ),
        "open_faults": _count(store, "SELECT COUNT(*) AS n FROM faults WHERE status != 'resolved'"),
        "open_critical_faults": _count(
            store,
            "SELECT COUNT(*) AS n FROM faults"
            " WHERE status != 'resolved' AND severity = 'critical'",
        ),
        "open_outages": _count(store, "SELECT COUNT(*) AS n FROM outages WHERE ends_at IS NULL"),
        "open_work_orders": _count(
            store,
            "SELECT COUNT(*) AS n FROM work_orders"
            " WHERE status IN ('open','in_progress','on_hold')",
        ),
        "overdue_work_orders": _count(
            store,
            "SELECT COUNT(*) AS n FROM work_orders"
            " WHERE status IN ('open','in_progress','on_hold')"
            " AND scheduled_end IS NOT NULL AND scheduled_end < ?",
            (stamp,),
        ),
        "active_permits": _count(
            store, "SELECT COUNT(*) AS n FROM permits WHERE status = 'active'"
        ),
        "permits_expiring_7d": _count(
            store,
            "SELECT COUNT(*) AS n FROM permits WHERE status = 'active'"
            " AND expires_at >= ? AND expires_at < ?",
            (stamp, week_ahead),
        ),
        "scheduled_dispatch_plans": _count(
            store, "SELECT COUNT(*) AS n FROM dispatch_plans WHERE status = 'scheduled'"
        ),
        "decommissioning_in_progress": _count(
            store,
            "SELECT COUNT(*) AS n FROM decommission_plans WHERE status = 'in_progress'",
        ),
        "overdue_billing_periods": _count(
            store,
            "SELECT COUNT(*) AS n FROM billing_periods" " WHERE status = 'invoiced' AND due_on < ?",
            (today,),
        ),
        "readings": _count(store, "SELECT COUNT(*) AS n FROM readings"),
        "estimated_readings": _count(
            store, "SELECT COUNT(*) AS n FROM readings WHERE quality = 'estimated'"
        ),
        "settlements_draft": _count(
            store, "SELECT COUNT(*) AS n FROM settlements WHERE status = 'draft'"
        ),
        "settlements_finalized": _count(
            store, "SELECT COUNT(*) AS n FROM settlements WHERE status = 'finalized'"
        ),
        "settlements_partial": _count(
            store, "SELECT COUNT(*) AS n FROM settlements WHERE partial != 0"
        ),
        "users_total": _count(store, "SELECT COUNT(*) AS n FROM users"),
        "users_active": _count(store, "SELECT COUNT(*) AS n FROM users WHERE status = 'active'"),
        "audit_entries": _count(store, "SELECT COUNT(*) AS n FROM audit_log"),
        "audit_entries_24h": _count(
            store, "SELECT COUNT(*) AS n FROM audit_log WHERE at >= ?", (day_ago,)
        ),
        "schema_version": store.schema_version(),
        "database_bytes": page_count * page_size,
        "table_count": len(counts),
        "total_rows": sum(counts.values()),
    }


def prometheus_text(metrics_payload: Payload) -> str:
    """Render metrics as Prometheus text exposition format.

    Flat numeric counters become ``solvara_<name>`` gauges; the
    ``*_by_status`` groupings become one series per status with a
    ``status`` label. A wrapper can therefore scrape
    ``solvara metrics --prometheus`` from a textfile collector or a
    tiny HTTP shim without parsing JSON, while the JSON payload
    remains the richer contract. Non-numeric values are skipped
    rather than coerced: a gauge that silently reads zero is worse
    than a missing series an alert can notice.
    """
    lines: list[str] = []
    for key in sorted(metrics_payload):
        value = metrics_payload[key]
        if isinstance(value, dict):
            base = key.removesuffix("_by_status")
            lines.append(f"# TYPE solvara_{base} gauge")
            for status in sorted(value):
                count = value[status]
                if isinstance(count, int):
                    lines.append(f'solvara_{base}{{status="{status}"}} {count}')
        elif isinstance(value, int) and not isinstance(value, bool):
            lines.append(f"# TYPE solvara_{key} gauge")
            lines.append(f"solvara_{key} {value}")
    return "\n".join(lines) + "\n"
