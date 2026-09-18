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
from datetime import date, timedelta
from pathlib import Path

from solvara.errors import ValidationError
from solvara.observability import env_positive_int
from solvara.render import Payload
from solvara.timeutil import date_or_today, parse_day, parse_instant, shifted_day
from solvara.units import ratio_bp

LOG_NAME = "errors.jsonl"
DEFAULT_KEEP = 1000
DEFAULT_TREND_DAYS = 30
# A trend bucket per day is the point of the report, so the window
# is capped where the per-day series stops being a report and
# starts being a dump: ten years of buckets, far past the keep
# bound of the log itself (1000 entries by default).
MAX_TREND_DAYS = 3660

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


def _entry_day(entry: Payload) -> date | None:
    """The UTC day an entry belongs to, or ``None`` when undated.

    Written entries carry a millisecond ISO-Z ``ts``; a hand-edited
    log may carry an offset stamp (converted to UTC, so an entry
    near midnight lands on the day it happened in UTC, not the
    day its writer's clock showed) or a bare ISO date (read as
    that day). Anything else — missing, blank, non-text, garbage,
    or a naive timestamp whose timezone nobody recorded — is
    undated: counted separately by the caller, never guessed into
    a bucket and never fatal, matching the tolerant-read contract.
    """
    ts = entry.get("ts")
    if not isinstance(ts, str) or not ts.strip():
        return None
    text = ts.strip()
    try:
        return parse_instant(text, "ts").date()
    except ValidationError:
        pass
    try:
        return parse_day(text, "ts")
    except ValidationError:
        return None


def _quiet_streaks(day_totals: list[int]) -> tuple[int, int]:
    """``(trailing, longest)`` runs of zero-entry days in a series."""
    trailing = 0
    for total in reversed(day_totals):
        if total:
            break
        trailing += 1
    longest = run = 0
    for total in day_totals:
        run = run + 1 if not total else 0
        longest = max(longest, run)
    return trailing, longest


def trend_entries(
    entries: list[Payload],
    *,
    days: int = DEFAULT_TREND_DAYS,
    as_of: str | None = None,
    corrupt_lines: int = 0,
) -> Payload:
    """Pure per-day aggregation of log entries over a trailing window.

    The window is ``days`` calendar days ending on ``as_of``
    (today UTC when omitted), both ends inclusive, bucketed by
    UTC day with a bucket for every day — quiet days included, so
    the series is a trend and not just the days that broke. The
    equal-length window immediately before it is totalled too, so
    "worse than last month" is a number in the payload rather
    than arithmetic the reader redoes.

    Every entry is accounted for exactly once: ``total`` (inside
    the window) + ``before_window`` + ``after_window`` +
    ``undated`` == ``entries_total``. ``before_window`` includes
    the previous window; ``older_than_previous`` is the remainder
    before that. ``corrupt_lines`` is carried through from the
    tolerant reader — corrupt lines are not entries and never
    enter any bucket. Shares are basis points (``None`` on a zero
    denominator), the house ratio shape.
    """
    if days < 1:
        raise ValidationError("days must be positive", code="non_positive_value")
    if days > MAX_TREND_DAYS:
        raise ValidationError(f"days must be 1..{MAX_TREND_DAYS}", code="days_out_of_range")
    if corrupt_lines < 0:
        raise ValidationError("corrupt_lines must not be negative", code="negative_value")
    end = date_or_today(as_of, "as_of")
    # shifted_day refuses a window reaching before year 1 with the
    # typed out_of_range error instead of a raw OverflowError.
    start = shifted_day(end, -(days - 1), "as_of")
    # The previous window may reach before the representable
    # calendar when the window itself starts near year 1; no entry
    # can predate date.min, so clamping its start there is exact.
    previous_start = date.fromordinal(max(1, start.toordinal() - days))

    window_days = [start + timedelta(days=offset) for offset in range(days)]
    day_totals: Counter[date] = Counter()
    day_crashes: Counter[date] = Counter()
    day_codes: dict[date, Counter[str]] = {day: Counter() for day in window_days}
    day_kinds: dict[date, Counter[str]] = {day: Counter() for day in window_days}
    by_code: Counter[str] = Counter()
    by_kind: Counter[str] = Counter()
    by_command: Counter[str] = Counter()
    crashes = 0
    before = after = undated = 0
    previous_total = previous_crashes = 0
    for entry in entries:
        day = _entry_day(entry)
        if day is None:
            undated += 1
            continue
        if day > end:
            after += 1
            continue
        if day < start:
            before += 1
            if day >= previous_start:
                previous_total += 1
                if entry.get("kind") == "crash":
                    previous_crashes += 1
            continue
        code = str(entry.get("error", ""))
        kind = str(entry.get("kind", ""))
        by_code[code] += 1
        by_kind[kind] += 1
        by_command[str(entry.get("command", ""))] += 1
        day_totals[day] += 1
        day_codes[day][code] += 1
        day_kinds[day][kind] += 1
        if kind == "crash":
            crashes += 1
            day_crashes[day] += 1

    by_day: list[Payload] = [
        {
            "date": day.isoformat(),
            "total": day_totals[day],
            "crashes": day_crashes[day],
            "crash_share_bp": ratio_bp(day_crashes[day], day_totals[day]),
            "by_code": dict(day_codes[day].most_common()),
            "by_kind": dict(day_kinds[day].most_common()),
        }
        for day in window_days
    ]
    total = sum(int(row["total"]) for row in by_day)
    active = [row for row in by_day if row["total"]]
    crash_days = [row for row in by_day if row["crashes"]]
    # max() keeps the first maximum, so a tie names the earliest
    # busiest day — the day the trouble started, deterministically.
    busiest = max(active, key=lambda row: int(row["total"])) if active else None
    trailing_quiet, longest_quiet = _quiet_streaks([int(row["total"]) for row in by_day])
    top = by_code.most_common(1)
    change = total - previous_total
    return {
        "days": days,
        "as_of": end.isoformat(),
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "total": total,
        "crashes": crashes,
        "crash_share_bp": ratio_bp(crashes, total),
        "by_code": dict(by_code.most_common()),
        "by_kind": dict(by_kind.most_common()),
        "by_command": dict(by_command.most_common()),
        "top_code": (
            {"code": top[0][0], "count": top[0][1], "share_bp": ratio_bp(top[0][1], total)}
            if top
            else None
        ),
        "by_day": by_day,
        "busiest_day": (
            {
                "date": busiest["date"],
                "total": busiest["total"],
                "crashes": busiest["crashes"],
            }
            if busiest
            else None
        ),
        "active_days": len(active),
        "quiet_days": days - len(active),
        "crash_days": len(crash_days),
        "first_active_day": active[0]["date"] if active else None,
        "last_active_day": active[-1]["date"] if active else None,
        "last_crash_day": crash_days[-1]["date"] if crash_days else None,
        "trailing_quiet_days": trailing_quiet,
        "longest_quiet_streak_days": longest_quiet,
        "previous_window_start": previous_start.isoformat(),
        "previous_window_end": (start - timedelta(days=1)).isoformat()
        if start > date.min
        else None,
        "previous_total": previous_total,
        "previous_crashes": previous_crashes,
        "change": change,
        "change_bp": ratio_bp(change, previous_total),
        "entries_total": len(entries),
        "before_window": before,
        "older_than_previous": before - previous_total,
        "after_window": after,
        "undated": undated,
        "corrupt_lines": corrupt_lines,
    }


def trend(
    directory: Path,
    *,
    days: int = DEFAULT_TREND_DAYS,
    as_of: str | None = None,
) -> Payload:
    """``trend_entries`` over a directory's log, corrupt lines counted.

    A missing log is an empty trend, not an error — the same
    contract as ``summarize``: a database that has never failed a
    command has a flat line, and a wrapper polling the trend
    should read that as zero, not as a failure of the poll itself.
    """
    entries, corrupt = read_entries(directory)
    result = trend_entries(entries, days=days, as_of=as_of, corrupt_lines=corrupt)
    result["log_file"] = str(log_path(directory))
    return result
