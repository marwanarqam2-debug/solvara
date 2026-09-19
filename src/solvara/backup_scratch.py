"""Scratch staging and probing for the backup restore drill.

Everything that touches the scratch-restored copy lives here: the
byte-for-byte copy ``restore`` would make, the integrity and
foreign-key probes, the manifest read, and -- for a backup older
than this build -- migration of the scratch copy to the current
schema, which is the state a real restore would hand to ``init``.
A malformed scratch database is a drill finding, not a crash:
SQLite errors are collected into the returned facts so the report
can name every check that could not pass. Nothing here ever opens
the live database or writes to the backup file.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import sqlite3
from pathlib import Path

from solvara.backup_drill_report import drill_check
from solvara.backup_manifest import Manifest, read_manifest
from solvara.errors import EnvironmentError_
from solvara.render import Payload
from solvara.schema import SCHEMA_VERSION
from solvara.store import Store

_SAMPLE_CAP = 20


def file_sha256(path: Path) -> str:
    """Streaming SHA-256 of a file, however large the backup is."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def stage_scratch(path: Path, scratch_dir: Path) -> tuple[Path, str]:
    """Copy the backup into scratch exactly as ``restore`` copies it.

    Returns the scratch path and its SHA-256; comparing that with
    the source digest proves the staged restore is byte-identical
    to the backup file (and catches a source changing mid-drill).
    """
    scratch = scratch_dir / "scratch.db"
    try:
        shutil.copyfile(path, scratch)
        os.chmod(scratch, 0o600)
        return scratch, file_sha256(scratch)
    except OSError as exc:
        raise EnvironmentError_(
            f"cannot stage scratch restore of {path}: {exc}", code="scratch_unavailable"
        ) from exc


def probe_scratch(
    scratch: Path,
) -> tuple[list[str], list[Payload], Manifest | None, str, int | None]:
    """Integrity, FK rows, manifest, manifest error, schema version.

    The schema version is probed separately from the manifest so a
    truncated backup still reports the version it claims, even
    when its tables can no longer be read.
    """
    integrity_messages: list[str] = []
    fk_rows: list[Payload] = []
    manifest: Manifest | None = None
    manifest_error = ""
    schema_version: int | None = None
    conn = sqlite3.connect(str(scratch))
    conn.row_factory = sqlite3.Row
    try:
        try:
            schema_version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        except sqlite3.Error:
            # A truncated file may refuse even the pragma; the
            # user_version still sits in the database header
            # (bytes 60-63, big-endian) of the scratch copy.
            try:
                with scratch.open("rb") as handle:
                    header = handle.read(64)
                schema_version = int.from_bytes(header[60:64], "big") if len(header) == 64 else None
            except OSError:
                schema_version = None
        try:
            integrity_messages = [
                str(row[0]) for row in conn.execute("PRAGMA integrity_check").fetchall()
            ]
        except sqlite3.Error as exc:
            integrity_messages = [f"integrity_check failed: {exc}"]
        try:
            fk_rows = [
                {
                    "table": str(row[0]),
                    "rowid": row[1],
                    "parent": str(row[2]),
                    "fk_index": row[3],
                }
                for row in conn.execute("PRAGMA foreign_key_check").fetchall()
            ]
        except sqlite3.Error as exc:
            fk_rows = [
                {"table": "", "rowid": None, "parent": "", "fk_index": None, "error": str(exc)}
            ]
        try:
            manifest = read_manifest(conn)
        except sqlite3.Error as exc:
            manifest_error = str(exc)
    finally:
        conn.close()
    return integrity_messages, fk_rows, manifest, manifest_error, schema_version


def _registered_check(manifest: Manifest) -> Payload:
    missing, extra = manifest.registered_missing, manifest.unregistered
    if not missing and not extra:
        return drill_check(
            "registered_tables", "backup", "pass", "every registered table present, no extras"
        )
    parts = []
    if missing:
        parts.append(f"missing {', '.join(missing[:_SAMPLE_CAP])}")
    if extra:
        parts.append(f"unregistered {', '.join(extra[:_SAMPLE_CAP])}")
    return drill_check("registered_tables", "backup", "fail", "; ".join(parts))


def migration_check(
    scratch: Path, manifest: Manifest | None
) -> tuple[Payload, Payload | None, int | None]:
    """Prove an older backup migrates; registered-set check rides along.

    Returns the migration check, the registered-tables check (when
    it can be judged) and the schema version migrated to. At the
    current schema the registered set is judged directly; below
    it, only the post-migration scratch database can be judged.
    """
    if manifest is None:
        return (
            drill_check(
                "migration", "backup", "fail", "scratch manifest unreadable; not attempted"
            ),
            None,
            None,
        )
    version = manifest.schema_version
    if version == SCHEMA_VERSION:
        return (
            drill_check("migration", "backup", "pass", f"already at current schema {version}"),
            _registered_check(manifest),
            None,
        )
    if not 1 <= version < SCHEMA_VERSION:
        return (
            drill_check(
                "migration",
                "backup",
                "fail",
                f"schema {version} cannot be migrated by this build ({SCHEMA_VERSION})",
            ),
            None,
            None,
        )
    try:
        with Store(scratch) as migrated:
            migrated_to = migrated.migrate()
            integrity = str(migrated.conn.execute("PRAGMA integrity_check").fetchone()[0])
            after = read_manifest(migrated.conn)
    except (EnvironmentError_, sqlite3.Error) as exc:
        return (
            drill_check("migration", "backup", "fail", f"migrating schema {version} failed: {exc}"),
            None,
            None,
        )
    status = "pass" if integrity == "ok" and migrated_to == SCHEMA_VERSION else "fail"
    return (
        drill_check(
            "migration",
            "backup",
            status,
            f"schema {version} migrated to {migrated_to} in scratch; integrity {integrity}",
        ),
        _registered_check(after),
        migrated_to,
    )
