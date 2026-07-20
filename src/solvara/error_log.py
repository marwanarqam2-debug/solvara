"""Persistent append-only error log beside the error reports.

Individual report files (see :mod:`solvara.error_reports`) are
pruned to the newest few dozen, so they answer "what just broke"
but not "how often has this broken this month". The error log is
the long memory: one compact JSON line per failed command appended
to ``errors.jsonl`` in the report directory, kept to a much larger
bound (``SOLVARA_ERROR_LOG_KEEP``, default 1000 entries). It is a
file, not a table, on purpose: failures include database errors
against a database that may not open, and the log must record those
too without a schema migration.

Reading is tolerant by contract. A torn final line from a process
killed mid-append, or a hand-edited line, is counted as corrupt and
skipped rather than making the whole history unreadable — the log
exists to be inspected after something already went wrong.
"""

from __future__ import annotations

import contextlib
import json
import os
from collections import Counter
from pathlib import Path

from solvara.observability import env_positive_int
from solvara.render import Payload

LOG_NAME = "errors.jsonl"
DEFAULT_KEEP = 1000

# Fields copied from a report into its log line. The traceback and
# platform detail stay in the report file; the log line is the
# index an operator scans and aggregates, so it stays small enough
# that a thousand entries are still a trivial file.
_ENTRY_FIELDS = (
    "report_id",
    "ts",
    "kind",
    "command",
    "actor",
    "request_id",
    "error",
    "message",
    "exit_status",
    "duration_ms",
    "solvara_version",
    "exception",
)


def log_path(directory: Path) -> Path:
    """The error log file inside a report directory."""
    return directory / LOG_NAME


def entry_from_report(report: dict[str, object], report_file: str) -> Payload:
    """The compact log entry indexing one written report."""
    entry: Payload = {field: report[field] for field in _ENTRY_FIELDS if field in report}
    entry["report_file"] = report_file
    return entry


def append_error(directory: Path, report: dict[str, object], report_file: str) -> bool:
    """Append one entry for ``report``; ``False`` if it could not land.

    Best-effort like the report write itself: a full disk or a
    read-only directory must never mask the original error. The
    file is created ``0600`` because messages can carry operator
    input, same as the reports it indexes. When the log grows past
    the keep bound it is rewritten with the newest entries via a
    temp file + rename, so a crash mid-prune cannot truncate the
    history it was trimming.
    """
    path = log_path(directory)
    line = json.dumps(entry_from_report(report, report_file), sort_keys=True) + "\n"
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            # os.write may land only part of a long line (full disk,
            # interrupted write); loop until the whole entry is in
            # or the write fails, never leave a torn half-entry that
            # reads back as corruption on the next append.
            pending = memoryview(line.encode("utf-8"))
            while pending:
                pending = pending[os.write(fd, pending) :]
        finally:
            os.close(fd)
    except OSError:
        return False
    _prune(path, env_positive_int("SOLVARA_ERROR_LOG_KEEP", DEFAULT_KEEP))
    return True


def read_entries(directory: Path) -> tuple[list[Payload], int]:
    """``(entries oldest first, corrupt line count)`` for a directory.

    A missing log is an empty history, not an error: a database
    that has never failed a command has nothing to inspect.
    """
    try:
        # errors="replace": a torn append can split a multi-byte
        # character (or a hand edit can drop raw bytes in), and the
        # tolerant-read contract counts that line corrupt instead of
        # crashing the whole history on UnicodeDecodeError.
        text = log_path(directory).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return [], 0
    entries: list[Payload] = []
    corrupt = 0
    for raw in text.splitlines():
        if not raw.strip():
            continue
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            corrupt += 1
            continue
        if isinstance(parsed, dict) and "error" in parsed:
            entries.append(parsed)
        else:
            corrupt += 1
    return entries, corrupt


def _prune(path: Path, keep: int) -> None:
    entries, _corrupt = read_entries(path.parent)
    if len(entries) <= keep:
        return
    kept = entries[-keep:]
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(
            "".join(json.dumps(entry, sort_keys=True) + "\n" for entry in kept),
            encoding="utf-8",
        )
        os.chmod(tmp, 0o600)
        tmp.replace(path)
    except OSError:
        with contextlib.suppress(OSError):
            tmp.unlink()


def filter_entries(
    entries: list[Payload],
    *,
    code: str = "",
    kind: str = "",
    command: str = "",
    limit: int = 50,
) -> list[Payload]:
    """Newest ``limit`` entries matching every given filter, oldest first.

    ``limit`` below 1 means no limit. Filters are exact matches on
    the stable fields (error code, ``error``/``crash`` kind, command
    path) — the values a wrapper already keys on.
    """
    matched = [
        entry
        for entry in entries
        if (not code or entry.get("error") == code)
        and (not kind or entry.get("kind") == kind)
        and (not command or entry.get("command") == command)
    ]
    return matched[-limit:] if limit > 0 else matched


def find_entry(entries: list[Payload], needle: str) -> Payload | None:
    """One entry by report id (or unique prefix) or request id.

    Operators copy whichever id they have: the ``report_id`` from a
    report file, its first characters from a log scan, or the
    ``--request-id`` their wrapper minted. An ambiguous prefix
    matches nothing rather than guessing between two failures.
    """
    if not needle.strip():
        # An empty needle prefixes every report id; with one entry
        # on file it would "find" that entry for a blank search.
        return None
    exact = [
        entry
        for entry in entries
        if needle in (str(entry.get("report_id", "")), str(entry.get("request_id", "")))
    ]
    if exact:
        return exact[-1]
    prefixed = [e for e in entries if str(e.get("report_id", "")).startswith(needle)]
    return prefixed[0] if len(prefixed) == 1 else None


def summarize(directory: Path) -> Payload:
    """Aggregate view of the log: totals, breakdowns, first/last seen.

    ``by_code``/``by_command`` are ordered most-frequent first so
    the recurring failure an operator should fix first is at the
    top of both the JSON payload and the text rendering.
    """
    entries, corrupt = read_entries(directory)
    by_code = Counter(str(entry.get("error", "")) for entry in entries)
    by_command = Counter(str(entry.get("command", "")) for entry in entries)
    by_kind = Counter(str(entry.get("kind", "")) for entry in entries)
    return {
        "total": len(entries),
        "crashes": by_kind.get("crash", 0),
        "corrupt_lines": corrupt,
        "by_code": dict(by_code.most_common()),
        "by_kind": dict(by_kind.most_common()),
        "by_command": dict(by_command.most_common()),
        "first_at": entries[0].get("ts") if entries else None,
        "last_at": entries[-1].get("ts") if entries else None,
        "last_error": entries[-1].get("error") if entries else None,
        "log_file": str(log_path(directory)),
    }
