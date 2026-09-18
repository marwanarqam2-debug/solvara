"""Export, import, backup and restore.

Export is a JSON document of every table plus the schema version and
a SHA-256 checksum of the canonical tables payload. Import verifies
the checksum when present, validates row types against the schema
(SQLite affinity would otherwise store text in integer columns), and
applies in one transaction with a savepoint per row: typed row
failures are reported by table and row, a crash rolls back the whole
file, and unknown tables or fields are refused rather than skipped.
A dry run performs the whole import and rolls it back. Backups use
the SQLite backup API and are written 0600.
"""

from __future__ import annotations  # noqa: I001

# Health and metrics live in ops_health (they answer "is this
# database sound?" rather than moving data in and out); re-exported
# here so existing callers keep one import surface.
from solvara.ops_health import (
    health as health,
    metrics as metrics,
)

import hashlib
import json
import logging
import os
import sqlite3
from pathlib import Path
from typing import Any

from solvara import __version__, sqlident
from solvara.errors import EnvironmentError_, ValidationError
from solvara.observability import log_event
from solvara.render import Payload
from solvara.schema import SCHEMA_VERSION
from solvara.store import Row, Store
from solvara.tables import TABLE_ORDER
from solvara.timeutil import now_stamp


def tables_checksum(tables: dict[str, Any]) -> str:
    """SHA-256 of the canonical JSON encoding of the tables payload."""
    canonical = json.dumps(tables, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def export_document(store: Store) -> Payload:
    tables: dict[str, list[Payload]] = {}
    for name in TABLE_ORDER:
        if name in store.table_names():
            tables[name] = [dict(row) for row in store.fetch_all(sqlident.select_all_sql(name))]
    return {
        "solvara_version": __version__,
        "schema_version": store.schema_version(),
        "exported_at": now_stamp(),
        "checksum": tables_checksum(tables),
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
    log_event(
        "export_written",
        component="transfer",
        file=path.name,
        rows=sum(counts.values()),
        checksum=str(document["checksum"])[:12],
    )
    return {
        "path": str(path),
        "schema_version": document["schema_version"],
        "checksum": document["checksum"],
        "counts": counts,
    }


def _column_info(store: Store, table: str) -> list[Row]:
    return store.fetch_all(sqlident.pragma_table_info_sql(table))


def _type_ok(declared: str, value: object) -> bool:
    """JSON value against a column's declared type; bool is never an int."""
    if isinstance(value, bool):
        return False
    if "INT" in declared:
        return isinstance(value, int)
    if "TEXT" in declared or "CHAR" in declared:
        return isinstance(value, str)
    if "REAL" in declared or "FLOA" in declared or "DOUB" in declared:
        return isinstance(value, int | float)
    return isinstance(value, str | int | float)


def _row_problems(info: list[Row], row: dict[str, Any]) -> list[str]:
    """Unknown/missing/mistyped fields in one imported row."""
    problems: list[str] = []
    names = {str(column["name"]) for column in info}
    extra = sorted(set(row) - names)
    if extra:
        problems.append(f"unknown fields: {', '.join(extra)}")
    for column in info:
        name = str(column["name"])
        if name not in row:
            if column["notnull"] and column["dflt_value"] is None and not column["pk"]:
                problems.append(f"missing field: {name}")
            continue
        value = row[name]
        if value is None:
            if column["notnull"]:
                problems.append(f"null field: {name}")
        elif not _type_ok(str(column["type"]).upper(), value):
            problems.append(f"field {name} must be {column['type']}")
    return problems


def _document_tables(document: dict[str, Any]) -> dict[str, Any]:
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
    return tables


def verify_document(store: Store, document: dict[str, Any]) -> Payload:
    """Validate an export document without importing it."""
    tables = _document_tables(document)
    failures: list[Payload] = []
    counts: dict[str, int] = {}
    for table in TABLE_ORDER:
        rows = tables.get(table, [])
        if not isinstance(rows, list):
            raise ValidationError(f"table {table} is not a list", code="bad_export")
        counts[table] = len(rows)
        info = _column_info(store, table)
        seen_ids: set[object] = set()
        seen_codes: set[object] = set()
        for index, row in enumerate(rows):
            if not isinstance(row, dict):
                failures.append({"table": table, "row": index, "error": "not_an_object"})
                continue
            for problem in _row_problems(info, row):
                failures.append({"table": table, "row": index, "error": problem})
            for key, seen in (("id", seen_ids), ("code", seen_codes)):
                if key in row:
                    # Document families repeat their code per revision;
                    # their identity is the (code, revision) pair.
                    # Non-scalar values are already reported as type
                    # failures above; they are unhashable, so they
                    # cannot take part in duplicate detection.
                    identity = (row[key], row.get("revision")) if table == "documents" else row[key]
                    parts = identity if isinstance(identity, tuple) else (identity,)
                    if not all(
                        part is None or (isinstance(part, str | int) and not isinstance(part, bool))
                        for part in parts
                    ):
                        continue
                    if identity in seen:
                        failures.append(
                            {"table": table, "row": index, "error": f"duplicate {key}: {row[key]}"}
                        )
                    seen.add(identity)
    checksum = document.get("checksum")
    checksum_status = (
        "missing"
        if checksum is None
        else "match"
        if checksum == tables_checksum(tables)
        else "mismatch"
    )
    return {
        "schema_version": document.get("schema_version"),
        "checksum": checksum_status,
        "counts": counts,
        "rows": sum(counts.values()),
        "failures": failures,
        "valid": not failures and checksum_status != "mismatch",
    }


class _DryRunRollback(Exception):
    """Internal control flow: roll back a dry-run import."""


def import_document(
    store: Store, actor: str, document: dict[str, Any], *, dry_run: bool = False
) -> Payload:
    if not dry_run:
        return _import_document(store, actor, document)
    result: Payload = {}
    try:
        with store.transaction():
            result = _import_document(store, actor, document)
            raise _DryRunRollback
    except _DryRunRollback:
        pass
    result["dry_run"] = True
    log_event(
        "import_dry_run",
        component="transfer",
        rows=sum(result["imported"].values()),
        failures=len(result["failures"]),
    )
    return result


def _import_document(store: Store, actor: str, document: dict[str, Any]) -> Payload:
    tables = _document_tables(document)
    checksum = document.get("checksum")
    if checksum is not None and checksum != tables_checksum(tables):
        raise ValidationError(
            "export checksum does not match its tables; refusing to import",
            code="checksum_mismatch",
        )
    imported: dict[str, int] = {}
    failures: list[Payload] = []
    with store.transaction():
        for table in TABLE_ORDER:
            rows = tables.get(table, [])
            if not isinstance(rows, list):
                raise ValidationError(f"table {table} is not a list", code="bad_export")
            info = _column_info(store, table)
            columns = [str(column["name"]) for column in info]
            imported[table] = 0
            for index, row in enumerate(rows):
                if not isinstance(row, dict):
                    failures.append({"table": table, "row": index, "error": "not_an_object"})
                    continue
                problems = _row_problems(info, row)
                if problems:
                    failures.extend(
                        {"table": table, "row": index, "error": problem} for problem in problems
                    )
                    continue
                present = [column for column in columns if column in row]
                sql = sqlident.insert_sql(table, present, allowed_columns=columns)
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
    log_event(
        "import_applied",
        level=logging.WARNING if failures else logging.INFO,
        component="transfer",
        rows=sum(imported.values()),
        failures=len(failures),
    )
    return {
        "imported": imported,
        "failures": failures,
        "partial": bool(failures),
        "dry_run": False,
    }


def _read_document(path: Path) -> dict[str, Any]:
    try:
        # utf-8-sig so an export saved by a Windows editor with a
        # byte-order mark still reads; binary or otherwise
        # undecodable files are a typed bad_export, not a crash.
        document = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValidationError(f"cannot read import {path}: {exc}", code="bad_export") from exc
    if not isinstance(document, dict):
        raise ValidationError("import document is not a JSON object", code="bad_export")
    return document


def read_import(store: Store, actor: str, path: Path, *, dry_run: bool = False) -> Payload:
    return import_document(store, actor, _read_document(path), dry_run=dry_run)


def verify_export(store: Store, path: Path) -> Payload:
    result = verify_document(store, _read_document(path))
    result["path"] = str(path)
    return result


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
    size = path.stat().st_size
    log_event("backup_written", component="transfer", file=path.name, bytes=size)
    return {
        "path": str(path),
        "schema_version": store.schema_version(),
        "bytes": size,
    }


def restore(source: Path, target: Path, *, force: bool = False) -> Payload:
    if not source.is_file():
        raise EnvironmentError_(f"backup not found: {source}")
    if target.exists() and not force:
        raise ValidationError(
            f"target {target} exists; pass --force to overwrite", code="target_exists"
        )
    try:
        # as_uri percent-encodes '?'/'#' in the file name; building
        # the URI by hand would truncate such a path at the '?' and
        # probe (and then restore) an empty database instead.
        probe = sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True)
        try:
            version = int(probe.execute("PRAGMA user_version").fetchone()[0])
            integrity = str(probe.execute("PRAGMA integrity_check").fetchone()[0])
        finally:
            probe.close()
    except sqlite3.Error as exc:
        raise EnvironmentError_(f"backup {source} is not a readable database: {exc}") from exc
    if integrity != "ok":
        raise EnvironmentError_(f"backup {source} fails integrity check: {integrity}")
    if version < 1:
        # An empty file is a valid empty SQLite database with
        # user_version 0, but it is not a Solvara backup; restoring
        # it would silently replace the target with nothing.
        raise EnvironmentError_(f"backup {source} has no Solvara schema (version 0)")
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
    log_event(
        "restore_applied",
        level=logging.WARNING,
        component="transfer",
        file=target.name,
        schema_version=version,
        bytes=len(data),
    )
    return {"path": str(target), "schema_version": version, "bytes": len(data)}
