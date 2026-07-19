"""Structured error/crash reports written beside the database.

A typed error already reaches the caller as a stable code and exit
status, but a cron wrapper that only kept the exit code has nothing
to hand whoever investigates at 03:00. So every command that ends in
a typed error (or an unexpected crash) also writes one JSON report:
when, which command and actor, the stable error code, exit status,
duration, build/schema versions, and — for unexpected exceptions —
the traceback frames. The report path rides back in the error
payload as ``error_report`` so the caller can point at the file.

Reports live in ``<db>.errors/`` beside the database (override with
``--error-report-dir`` or ``SOLVARA_ERROR_REPORT_DIR``; disable with
``SOLVARA_ERROR_REPORTS=off``). Only the newest reports are kept
(``SOLVARA_ERROR_REPORT_KEEP``, default 50) so a failing cron job
cannot fill the disk it is complaining about. Writing is atomic
(temp file + rename, 0600) and strictly best-effort: a report that
cannot be written must never mask or replace the original error.
Each written report also appends one line to the persistent error
log in the same directory (see :mod:`solvara.error_log`), which
outlives report pruning and backs the ``errors`` inspection
commands.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import platform
import secrets
import sys
import time
import traceback
from pathlib import Path

from solvara import __version__
from solvara.error_log import append_error
from solvara.observability import env_positive_int, log_event, now_iso
from solvara.schema import SCHEMA_VERSION

REPORT_PREFIX = "solvara-error-"
DEFAULT_KEEP = 50


def reports_enabled() -> bool:
    """Whether error reports are written (default yes)."""
    return os.environ.get("SOLVARA_ERROR_REPORTS", "").strip().lower() != "off"


def report_dir(db_path: Path, explicit: str = "") -> Path:
    """Directory reports for ``db_path`` are written to.

    Precedence: explicit ``--error-report-dir``, then
    ``SOLVARA_ERROR_REPORT_DIR``, then ``<db>.errors`` beside the
    database file — beside, so reports travel with the database
    they describe when an operator copies it for investigation.
    """
    chosen = explicit or os.environ.get("SOLVARA_ERROR_REPORT_DIR", "").strip()
    if chosen:
        return Path(chosen)
    return db_path.with_name(db_path.name + ".errors")


def build_report(
    *,
    command: str,
    actor: str,
    request_id: str,
    error_code: str,
    message: str,
    exit_status: int,
    started: float,
    db_path: Path,
    exc: BaseException | None = None,
) -> dict[str, object]:
    """The report document for one failed command.

    The database is named by basename only: a report is meant to be
    attached to a ticket, and the operator's directory layout is not
    part of the failure. Traceback frames are included only for
    unexpected exceptions — a typed error's code and message are its
    whole story, and frames would invite reading domain refusals as
    crashes.
    """
    report: dict[str, object] = {
        "report_id": secrets.token_hex(8),
        "ts": now_iso(),
        "kind": "crash" if error_code == "internal_error" else "error",
        "solvara_version": __version__,
        "schema_expected": SCHEMA_VERSION,
        "command": command,
        "command_id": request_id,
        "request_id": request_id,
        "actor": actor,
        "error": error_code,
        "message": message,
        "exit_status": exit_status,
        "duration_ms": round((time.monotonic() - started) * 1000, 3),
        "database": db_path.name,
        "python": platform.python_version(),
        "platform": sys.platform,
    }
    if exc is not None:
        report["exception"] = type(exc).__name__
        if error_code == "internal_error":
            report["traceback"] = traceback.format_exception(exc)
    return report


def list_reports(directory: Path) -> list[Path]:
    """Tracked reports in ``directory``, oldest first (``[]`` if none)."""
    # Stat per file, not one sort key over the glob: a report
    # pruned by a concurrent invocation between glob and stat must
    # drop out of the list, not void the whole listing (which
    # would also silently skip this invocation's own prune).
    stamped: list[tuple[float, Path]] = []
    try:
        candidates = list(directory.glob(REPORT_PREFIX + "*.json"))
    except OSError:
        return []
    for candidate in candidates:
        try:
            if candidate.is_file():
                stamped.append((candidate.stat().st_mtime, candidate))
        except OSError:
            continue
    return [path for _mtime, path in sorted(stamped)]


def _prune(directory: Path, keep: int) -> None:
    """Drop all but the newest ``keep`` reports in ``directory``."""
    reports = list_reports(directory)
    for stale in reports[: max(0, len(reports) - keep)]:
        # A report we cannot prune is not worth failing over.
        with contextlib.suppress(OSError):
            stale.unlink()


def write_error_report(
    *,
    command: str,
    actor: str,
    request_id: str,
    error_code: str,
    message: str,
    exit_status: int,
    started: float,
    db_path: Path,
    explicit_dir: str = "",
    exc: BaseException | None = None,
) -> Path | None:
    """Write one report; return its path, or ``None`` if not written.

    Best-effort by contract: disabled, unwritable directory, full
    disk — all return ``None`` and the caller reports the original
    error exactly as it would have without tracking.
    """
    if not reports_enabled():
        return None
    report = build_report(
        command=command,
        actor=actor,
        request_id=request_id,
        error_code=error_code,
        message=message,
        exit_status=exit_status,
        started=started,
        db_path=db_path,
        exc=exc,
    )
    directory = report_dir(db_path, explicit_dir)
    stamp = str(report["ts"]).replace(":", "").replace("-", "")
    name = f"{REPORT_PREFIX}{stamp}-{report['report_id']}.json"
    target = directory / name
    try:
        directory.mkdir(parents=True, exist_ok=True)
        tmp = directory / (name + ".tmp")
        tmp.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(target)
    except OSError:
        return None
    _prune(directory, env_positive_int("SOLVARA_ERROR_REPORT_KEEP", DEFAULT_KEEP))
    # Index the report in the persistent log before announcing it:
    # the log line is what `errors list/show/summary` read, and it
    # survives the report-file pruning above.
    append_error(directory, report, target.name)
    log_event(
        "error_report_written",
        level=logging.WARNING,
        component="errors",
        error=error_code,
        report=target.name,
    )
    return target
