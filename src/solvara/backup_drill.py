"""Backup restore drill: prove a backup restores, without restoring it.

``restore`` probes a backup (integrity, schema version) and then
copies it over a target; nothing proved the copy would answer as
the database it claims to be, and the runbook's answer was a manual
restore to a scratch path plus eyeballing ``status``. The drill is
that procedure as one read-only command: the backup file is copied
byte for byte into a scratch database in a temporary directory
(exactly the copy ``restore`` would make), the scratch copy is
opened and checked -- integrity, foreign keys, schema version,
registered table set, and, for an older backup, migration to the
current schema -- and its manifest is compared with the live
database's manifest (table set, per-table row counts, contents
checksum, schema objects). The scratch directory is always removed
and the live database is only ever read.

Unusable input is a typed error (exit 2), never a payload: a
missing file, a file that is not SQLite at all, the live database
itself offered as its own backup, or a malformed expectation. A
readable-but-wrong backup is a payload with ``valid: false`` and
exit 1, like ``verify`` on an invalid export. Check scopes and the
``--allow-drift`` policy live in ``backup_drill_report``; scratch
staging and probing live in ``backup_scratch``.
"""

from __future__ import annotations

import logging
import os
import re
import tempfile
from pathlib import Path

from solvara.backup_drill_report import assemble_payload, drill_check
from solvara.backup_manifest import read_manifest
from solvara.backup_scratch import file_sha256, migration_check, probe_scratch, stage_scratch
from solvara.errors import EnvironmentError_, ValidationError
from solvara.observability import log_event
from solvara.render import Payload
from solvara.store import Store

_SQLITE_MAGIC = b"SQLite format 3\x00"
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def _validate_expectations(expected_sha256: str, expected_schema: int | None) -> str:
    """Normalise the operator's expectations or refuse them typed."""
    if expected_sha256 and not _SHA256_RE.match(expected_sha256):
        raise ValidationError(
            "--checksum must be a 64-character hex SHA-256 digest", code="bad_checksum"
        )
    if expected_schema is not None and expected_schema < 1:
        raise ValidationError(
            "--expect-schema must be a positive schema version",
            code="invalid_expected_schema",
        )
    return expected_sha256.lower()


def _refuse_unusable(store: Store, path: Path) -> None:
    """Typed refusals before any scratch work: missing, live, not SQLite."""
    if not path.is_file():
        # A directory, FIFO or dangling symlink is not a backup
        # file; refusing here also avoids blocking on a FIFO read.
        raise EnvironmentError_(f"backup not found: {path}", code="backup_not_found")
    try:
        same = path.resolve() == store.path.resolve() or os.path.samefile(path, store.path)
    except OSError:
        same = False
    if same:
        # Drilling the live file would copy a database out from
        # under its writer and then trivially match itself.
        raise ValidationError(
            "backup path is the live database; drill a backup file instead",
            code="backup_is_live_database",
        )
    try:
        with path.open("rb") as handle:
            magic = handle.read(len(_SQLITE_MAGIC))
    except OSError as exc:
        raise EnvironmentError_(
            f"backup {path} is not readable: {exc}", code="backup_unreadable"
        ) from exc
    if magic != _SQLITE_MAGIC:
        raise EnvironmentError_(
            f"backup {path} is not a SQLite database file", code="backup_unreadable"
        )


def _environment_warnings(path: Path) -> list[Payload]:
    """Permission and sidecar warnings about the backup file itself."""
    mode = path.stat().st_mode & 0o777
    sidecars = [
        suffix
        for suffix in ("-wal", "-journal")
        if (sidecar := path.with_name(path.name + suffix)).is_file() and sidecar.stat().st_size > 0
    ]
    return [
        drill_check(
            "backup_permissions",
            "backup",
            "pass" if mode & 0o077 == 0 else "warn",
            f"backup file mode {mode:04o}"
            + ("" if mode & 0o077 == 0 else "; backups hold the full audit trail, keep 0600"),
        ),
        drill_check(
            "wal_sidecar",
            "backup",
            "warn" if sidecars else "pass",
            f"sidecar file(s) {', '.join(sidecars)} beside the backup are not part of it; "
            "the drill (and restore) uses the backup file alone"
            if sidecars
            else "no WAL/journal sidecar beside the backup file",
        ),
    ]


def drill_backup(
    store: Store,
    path: Path,
    *,
    expected_sha256: str = "",
    expected_schema: int | None = None,
    allow_drift: bool = False,
) -> Payload:
    """Restore ``path`` into scratch, check it, compare it with live.

    Never writes to the live database or the backup file; the only
    writes are the scratch copy inside a temporary directory that
    is removed before returning, whatever the outcome.
    """
    expected_sha256 = _validate_expectations(expected_sha256, expected_schema)
    _refuse_unusable(store, path)
    live = read_manifest(store.conn)
    checks = _environment_warnings(path)
    try:
        digest = file_sha256(path)
        size = path.stat().st_size
    except OSError as exc:
        raise EnvironmentError_(
            f"backup {path} is not readable: {exc}", code="backup_unreadable"
        ) from exc
    scratch_dir: Path | None = None
    try:
        with tempfile.TemporaryDirectory(prefix="solvara-drill-") as tmp:
            scratch_dir = Path(tmp)
            scratch, scratch_sha256 = stage_scratch(path, scratch_dir)
            integrity_messages, fk_rows, manifest, manifest_error, probed = probe_scratch(scratch)
            migration, registered, migrated_to = migration_check(scratch, manifest)
            payload = assemble_payload(
                path=path,
                size=size,
                file_sha256=digest,
                scratch_sha256=scratch_sha256,
                expected_sha256=expected_sha256,
                expected_schema=expected_schema,
                allow_drift=allow_drift,
                live=live,
                manifest=manifest,
                manifest_error=manifest_error,
                probed_schema_version=probed,
                integrity_messages=integrity_messages,
                fk_rows=fk_rows,
                migration=migration,
                registered=registered,
                migrated_to=migrated_to,
                checks=checks,
            )
    except OSError as exc:
        # EnvironmentError_ from staging is a SolvaraError, not an
        # OSError, so it passes through with its own code intact.
        raise EnvironmentError_(
            f"cannot create scratch directory for drill: {exc}", code="scratch_unavailable"
        ) from exc
    payload["scratch_removed"] = scratch_dir is not None and not scratch_dir.exists()
    log_event(
        "backup_drill_completed",
        component="transfer",
        level=logging.WARNING if not payload["valid"] else logging.INFO,
        file=path.name,
        valid=payload["valid"],
        failed_checks=",".join(payload["failed_checks"]),
        drift=",".join(payload["drift"]),
        schema_version=payload["schema_version"],
    )
    return payload
