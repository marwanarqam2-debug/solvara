"""Export, import, backup, restore, health and metrics.

Export is a JSON document of every table (allowlisted from
sqlite_master) plus the schema version. Import applies in one
transaction with a savepoint per row: typed row failures are reported
by table and row, a crash rolls back the whole file, and unknown
tables or fields are refused rather than skipped. Backups use the
SQLite backup API and are written 0600.
"""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any

from solvara import __version__
from solvara.errors import EnvironmentError_, ValidationError
from solvara.render import Payload
from solvara.schema import SCHEMA_VERSION
from solvara.store import Store
from solvara.timeutil import format_instant, now_utc

# Foreign-key-safe insertion order for the tables this version knows.
TABLE_ORDER = (
    "sites",
    "assets",
    "meters",
    "readings",
    "tariffs",
    "curtailments",
    "settlements",
    "settlement_lines",
    "work_orders",
    "permits",
    "inspections",
    "faults",
    "outages",
    "crew_members",
    "certifications",
    "shifts",
    "spare_parts",
    "part_consumption",
    "dispatch_plans",
    "forecasts",
    "contracts",
    "billing_periods",
    "decommission_plans",
    "decommission_steps",
    "users",
    "audit_log",
)


def export_document(store: Store) -> Payload:
    tables: dict[str, list[Payload]] = {}
    for name in TABLE_ORDER:
        if name in store.table_names():
            tables[name] = [dict(row) for row in store.fetch_all(f"SELECT * FROM {name}")]  # noqa: S608
    return {
        "solvara_version": __version__,
        "schema_version": store.schema_version(),
        "exported_at": format_instant(now_utc()),
        "tables": tables,
    }


def write_export(store: Store, path: Path) -> Payload:
    document = export_document(store)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n")
        os.chmod(path, 0o600)
    except OSError as exc:
        raise EnvironmentError_(f"cannot write export {path}: {exc}") from exc
    counts = {name: len(rows) for name, rows in document["tables"].items()}
    return {"path": str(path), "schema_version": document["schema_version"], "counts": counts}


def _columns(store: Store, table: str) -> list[str]:
    return [str(row["name"]) for row in store.fetch_all(f"PRAGMA table_info({table})")]


def import_document(store: Store, actor: str, document: dict[str, Any]) -> Payload:
    if document.get("schema_version") != SCHEMA_VERSION:
        raise ValidationError(
            f"export schema {document.get('schema_version')} does not match"
            f" this tool ({SCHEMA_VERSION})",
            code="schema_mismatch",
        )
    tables = document.get("tables")
    if not isinstance(tables, dict):
        raise ValidationError("export document has no tables object", code="bad_export")
    unknown = sorted(set(tables) - set(TABLE_ORDER))
    if unknown:
        raise ValidationError(f"unknown tables in export: {', '.join(unknown)}", code="bad_export")
    imported: dict[str, int] = {}
    failures: list[Payload] = []
    with store.transaction():
        for table in TABLE_ORDER:
            rows = tables.get(table, [])
            if not isinstance(rows, list):
                raise ValidationError(f"table {table} is not a list", code="bad_export")
            columns = _columns(store, table)
            imported[table] = 0
            for index, row in enumerate(rows):
                if not isinstance(row, dict):
                    failures.append({"table": table, "row": index, "error": "not_an_object"})
                    continue
                extra = sorted(set(row) - set(columns))
                if extra:
                    failures.append(
                        {
                            "table": table,
                            "row": index,
                            "error": f"unknown fields: {', '.join(extra)}",
                        }
                    )
                    continue
                present = [column for column in columns if column in row]
                placeholders = ", ".join("?" for _ in present)
                sql = f"INSERT INTO {table}({', '.join(present)}) VALUES ({placeholders})"  # noqa: S608
                store.conn.execute("SAVEPOINT import_row")
                try:
                    store.execute(sql, [row[column] for column in present])
                except sqlite3.Error as exc:
                    store.conn.execute("ROLLBACK TO import_row")
                    failures.append({"table": table, "row": index, "error": str(exc)})
                else:
                    imported[table] += 1
                finally:
                    store.conn.execute("RELEASE import_row")
        store.audit(
            actor,
            "import",
            "database",
            str(store.path),
            f"{sum(imported.values())} rows, {len(failures)} failures",
        )
    return {"imported": imported, "failures": failures, "partial": bool(failures)}


def read_import(store: Store, actor: str, path: Path) -> Payload:
    try:
        document = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise ValidationError(f"cannot read import {path}: {exc}", code="bad_export") from exc
    if not isinstance(document, dict):
        raise ValidationError("import document is not a JSON object", code="bad_export")
    return import_document(store, actor, document)


def backup(store: Store, path: Path) -> Payload:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        destination = sqlite3.connect(str(path))
        try:
            store.conn.backup(destination)
        finally:
            destination.close()
        os.chmod(path, 0o600)
    except (OSError, sqlite3.Error) as exc:
        raise EnvironmentError_(f"cannot write backup {path}: {exc}") from exc
    return {
        "path": str(path),
        "schema_version": store.schema_version(),
        "bytes": path.stat().st_size,
    }


def restore(source: Path, target: Path, *, force: bool = False) -> Payload:
    if not source.exists():
        raise EnvironmentError_(f"backup not found: {source}")
    if target.exists() and not force:
        raise ValidationError(
            f"target {target} exists; pass --force to overwrite", code="target_exists"
        )
    try:
        probe = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
        try:
            version = int(probe.execute("PRAGMA user_version").fetchone()[0])
            integrity = str(probe.execute("PRAGMA integrity_check").fetchone()[0])
        finally:
            probe.close()
    except sqlite3.Error as exc:
        raise EnvironmentError_(f"backup {source} is not a readable database: {exc}") from exc
    if integrity != "ok":
        raise EnvironmentError_(f"backup {source} fails integrity check: {integrity}")
    if version > SCHEMA_VERSION:
        raise EnvironmentError_(
            f"backup schema {version} is newer than this tool ({SCHEMA_VERSION})"
        )
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        data = source.read_bytes()
        target.write_bytes(data)
        os.chmod(target, 0o600)
    except OSError as exc:
        raise EnvironmentError_(f"cannot restore to {target}: {exc}") from exc
    return {"path": str(target), "schema_version": version, "bytes": len(data)}


def health(store: Store) -> Payload:
    integrity = store.fetch_one("PRAGMA integrity_check")
    ok = integrity is not None and str(next(iter(integrity.values()))) == "ok"
    counts = {name: store.count_rows(name) for name in store.table_names()}
    return {
        "status": "ok" if ok else "degraded",
        "version": __version__,
        "schema_version": store.schema_version(),
        "integrity": "ok" if ok else "failed",
        "counts": counts,
    }


def metrics(store: Store) -> Payload:
    def count(sql: str) -> int:
        row = store.fetch_one(sql)
        return int(row["n"]) if row else 0

    return {
        "sites_operating": count("SELECT COUNT(*) AS n FROM sites WHERE status = 'operating'"),
        "assets_operating": count("SELECT COUNT(*) AS n FROM assets WHERE status = 'operating'"),
        "operating_rated_w": count(
            "SELECT COALESCE(SUM(rated_power_w), 0) AS n FROM assets" " WHERE status = 'operating'"
        ),
        "open_faults": count("SELECT COUNT(*) AS n FROM faults WHERE status != 'resolved'"),
        "open_work_orders": count(
            "SELECT COUNT(*) AS n FROM work_orders"
            " WHERE status IN ('open','in_progress','on_hold')"
        ),
        "active_permits": count("SELECT COUNT(*) AS n FROM permits WHERE status = 'active'"),
        "readings": count("SELECT COUNT(*) AS n FROM readings"),
        "settlements_finalized": count(
            "SELECT COUNT(*) AS n FROM settlements WHERE status = 'finalized'"
        ),
        "audit_entries": count("SELECT COUNT(*) AS n FROM audit_log"),
    }
