"""Structured operational logging with request correlation.

Split from ``observability`` at the head seam: JSON record formatting and request-id handling
live here; mutations stay in ``observability``, which
import surface.
"""

from __future__ import annotations

import contextvars
import json
import logging
import logging.handlers
import math
import os
import re
import secrets
from datetime import datetime, timezone

from solvara.timeutil import format_instant

LOGGER_NAME = "solvara"


# Operator-supplied ids end up in log files and error payloads, so the
# accepted shape is deliberately boring: no whitespace, no control
# characters, bounded length. Anything else is refused at the CLI
# boundary rather than silently rewritten, because a rewritten id no
# longer correlates with the system that minted it.
REQUEST_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")

_request_id: contextvars.ContextVar[str] = contextvars.ContextVar("solvara_request_id", default="")


def new_request_id() -> str:
    """Mint a fresh request id: 16 lowercase hex characters.

    Random rather than sequential: invocations are independent
    processes against a local file, so there is no counter to share,
    and a timestamp-derived id would collide for commands started in
    the same second by a wrapper script.
    """
    return secrets.token_hex(8)


def valid_request_id(value: str) -> bool:
    """Whether ``value`` is an acceptable operator-supplied id."""
    return REQUEST_ID_PATTERN.fullmatch(value) is not None


def resolve_request_id(explicit: str | None) -> str:
    """Pick the request id for one invocation.

    Precedence: an explicit ``--request-id`` wins, then the
    ``SOLVARA_REQUEST_ID`` environment variable, then a freshly
    minted id. An invalid supplied value raises ``ValueError`` so
    the CLI can refuse it as unusable input (exit 2) instead of
    logging under an id the caller will never search for.
    """
    candidate = explicit if explicit else os.environ.get("SOLVARA_REQUEST_ID", "")
    if not candidate:
        return new_request_id()
    if not valid_request_id(candidate):
        raise ValueError(
            "request id must be 1-64 characters of letters, digits, '.', '_' or '-'"
            " and start with a letter or digit"
        )
    return candidate


def set_request_id(value: str) -> contextvars.Token[str]:
    """Bind ``value`` as the current invocation's request id."""
    return _request_id.set(value)


def current_request_id() -> str:
    """The bound request id, or ``""`` outside a command."""
    return _request_id.get()


def reset_request_id(token: contextvars.Token[str]) -> None:
    """Restore the request id binding replaced by :func:`set_request_id`."""
    _request_id.reset(token)


def _millis_stamp(moment: datetime) -> str:
    """UTC stamp with milliseconds, year zero-padded via format_instant."""
    return f"{format_instant(moment)[:-1]}.{moment.microsecond // 1000:03d}Z"


def _json_safe(value: object, seen: frozenset[int] = frozenset()) -> object:
    """``value`` as strict JSON data, whatever the caller attached.

    ``json.dumps`` alone emits ``NaN``/``Infinity`` literals strict
    parsers reject, raises on circular structures, and passes lone
    surrogates through to blow up the handler's UTF-8 encode -- each
    turns one log line into a lost or unparseable record. Non-finite
    floats keep their name as a string, containers are rebuilt
    (sets sorted by text form, so the line is deterministic), cycles
    and non-native values degrade to text, and strings are
    surrogate-escaped back to encodable form.
    """
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, str):
        return value.encode("utf-8", "surrogatepass").decode("utf-8", "replace")
    if isinstance(value, dict):
        if id(value) in seen:
            return "<circular>"
        seen = seen | {id(value)}
        return {str(key): _json_safe(item, seen) for key, item in value.items()}
    if isinstance(value, list | tuple):
        if id(value) in seen:
            return "<circular>"
        seen = seen | {id(value)}
        return [_json_safe(item, seen) for item in value]
    if isinstance(value, set | frozenset):
        return sorted(str(_json_safe(item, seen)) for item in value)
    if value is None or isinstance(value, bool | int | float):
        return value
    return _json_safe(str(value), seen)


class JsonFormatter(logging.Formatter):
    """Render a log record as one JSON object.

    Structured fields ride on the record as ``fields``; the formatter
    merges them with the timestamp, level and logger name so callers
    never build JSON strings by hand. The timestamp is UTC ISO-8601
    with a ``Z`` suffix, matching the format stored in the database,
    so log lines and audit rows sort together.
    """

    def format(self, record: logging.LogRecord) -> str:
        moment = datetime.fromtimestamp(record.created, tz=timezone.utc)
        payload: dict[str, object] = {
            "ts": _millis_stamp(moment),
            "level": record.levelname.lower(),
            "logger": record.name,
            "event": record.getMessage(),
        }
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            # Caller fields never overwrite the reserved identity
            # fields: a stray ``level=``/``event=`` field must not
            # spoof the record a wrapper filters and alerts on.
            payload.update({key: value for key, value in fields.items() if key not in payload})
        if record.exc_info and record.exc_info[0] is not None:
            # Structured exception identity, not a traceback blob:
            # wrappers alert/group on the type, and the full frames
            # live in the error report file (see error_reports).
            payload["exception"] = record.exc_info[0].__name__
            payload["exception_message"] = str(record.exc_info[1])
        # _json_safe first: a field value that is not strict-JSON
        # data (NaN, a cycle, a Path) must degrade, never raise
        # inside the logging call or emit a line a strict parser
        # rejects and take the observed command's record with it.
        return json.dumps(_json_safe(payload), sort_keys=True, allow_nan=False)


def now_iso() -> str:
    """Current UTC instant in the log/database timestamp format."""
    moment = datetime.now(tz=timezone.utc)
    return _millis_stamp(moment)


def logging_enabled() -> bool:
    return os.environ.get("SOLVARA_LOG") == "json"


def _configured_level() -> int:
    """Level from ``SOLVARA_LOG_LEVEL``, defaulting to INFO.

    An unrecognised value falls back to INFO rather than failing the
    command: logging is an observability aid, and a typo in its
    configuration must not take down the operation being observed.
    """
    name = os.environ.get("SOLVARA_LOG_LEVEL", "info").strip().upper()
    level = logging.getLevelName(name)
    return level if isinstance(level, int) else logging.INFO


def env_positive_int(name: str, default: int) -> int:
    """Positive int from the environment, else ``default``.

    Same rule as the log level: a typo in observability config
    degrades to the default, it never fails the command.
    """
    try:
        value = int(os.environ.get(name, ""))
    except ValueError:
        return default
    return value if value > 0 else default


# Backwards-compatible private name; new callers use the public one.
_env_int = env_positive_int
