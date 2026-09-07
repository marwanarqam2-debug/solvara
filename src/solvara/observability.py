"""Structured operational logging with request correlation.

Logging is opt-in through ``SOLVARA_LOG=json`` so normal CLI output
stays clean for piping. When enabled, every command emits a
lifecycle pair — ``command_started`` then a closing ``command``
record (``phase=finished``) — as JSON objects, one per line, to
stderr, sharing a ``command_id`` and carrying the command path,
actor, outcome, exit status, duration, and, for errors, the stable
error code. A start with no finish is a process that died
mid-command. Machine-parseable throughout, no free-text messages
to scrape.

Every invocation also carries a request id. A wrapper that already
has a correlation id (a cron run id, a CI job id, an upstream trace
id) passes it with ``--request-id`` or ``SOLVARA_REQUEST_ID`` and the
same value comes back in the log record and in JSON error payloads,
so one failing invocation can be found in a merged log stream
without guessing from timestamps. When nobody supplies one, the CLI
mints a short random id per invocation. The id is held in a context
variable, so code running inside a command can attach the same id
to its own structured events through :func:`log_event` without
threading a parameter through every domain function. Events carry
a component logger (``solvara.store``, ``solvara.transfer``, …) so
a wrapper can filter by subsystem on the ``logger`` field alone;
all components share the one JSON handler installed on the parent
``solvara`` logger by :func:`configure_logging`.

When the ``observability`` extra is installed, records are built
and rendered through structlog's processor pipeline (bound fields,
level/logger/timestamp processors, JSON renderer) over the same
stdlib handler transport, so operators get the standard structlog
shape their log shippers already parse. Without the extra, the
built-in :class:`JsonFormatter` renders the identical record
shape — the extra changes the pipeline, never the contract.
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
import sys
import time
from collections.abc import MutableMapping
from datetime import datetime, timezone
from typing import Any

from solvara.timeutil import format_instant

LOGGER_NAME = "solvara"

try:  # the observability extra; absence is a supported install
    import structlog
except ImportError:  # pragma: no cover - exercised by minimal installs
    structlog = None  # type: ignore[assignment]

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


def _sync_file_handler(logger: logging.Logger) -> None:
    """Reconcile the optional rotating file handler with the env.

    ``SOLVARA_LOG_FILE`` adds a size-rotated JSON log file beside
    the stderr stream (``SOLVARA_LOG_MAX_BYTES``, default 5 MiB;
    ``SOLVARA_LOG_BACKUPS``, default 3) for cron wrappers that would
    rather tail a file than capture stderr. The handler is tagged
    with its path so a changed/removed setting replaces it instead
    of stacking; an unopenable path is ignored — stderr logging
    still works and the command is never failed by its log file.
    """
    wanted = os.environ.get("SOLVARA_LOG_FILE", "").strip()
    tagged = [
        handler
        for handler in logger.handlers
        if getattr(handler, "_solvara_log_file", None) is not None
    ]
    for handler in tagged:
        if getattr(handler, "_solvara_log_file", None) != wanted:
            logger.removeHandler(handler)
            handler.close()
    if not wanted or any(
        getattr(handler, "_solvara_log_file", None) == wanted for handler in logger.handlers
    ):
        return
    try:
        file_handler = logging.handlers.RotatingFileHandler(
            wanted,
            maxBytes=env_positive_int("SOLVARA_LOG_MAX_BYTES", 5 * 1024 * 1024),
            backupCount=env_positive_int("SOLVARA_LOG_BACKUPS", 3),
            encoding="utf-8",
        )
    except OSError:
        return
    file_handler.setFormatter(_make_formatter())
    file_handler._solvara_log_file = wanted  # type: ignore[attr-defined]
    logger.addHandler(file_handler)


def _sanitize_event(
    _logger: Any, _method: str, event_dict: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    """structlog processor: every value strict-JSON safe.

    Same guarantee :class:`JsonFormatter` gives the fallback path:
    NaN, cycles, Paths and lone surrogates degrade instead of
    raising inside the logging call or emitting a line a strict
    parser rejects.
    """
    return {key: _json_safe(value) for key, value in event_dict.items()}


def _configure_structlog() -> bool:
    """Point structlog at the stdlib ``solvara`` handler transport.

    Returns whether structlog is available. The processor chain
    produces exactly the record shape the fallback formatter does
    (``ts``/``level``/``logger``/``event`` plus bound fields), so
    downstream parsers cannot tell which pipeline rendered a line.
    """
    if structlog is None:
        return False
    structlog.configure(
        processors=[
            structlog.stdlib.add_log_level,
            structlog.stdlib.add_logger_name,
            structlog.processors.TimeStamper(fmt="iso", utc=True, key="ts"),
            _sanitize_event,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=False,
    )
    return True


def _make_formatter() -> logging.Formatter:
    """The handler formatter for the active pipeline."""
    if _configure_structlog():
        return structlog.stdlib.ProcessorFormatter(
            processor=structlog.processors.JSONRenderer(sort_keys=True),
            foreign_pre_chain=[
                structlog.stdlib.add_log_level,
                structlog.stdlib.add_logger_name,
                structlog.processors.TimeStamper(fmt="iso", utc=True, key="ts"),
                _sanitize_event,
            ],
        )
    return JsonFormatter()


def _is_our_formatter(formatter: logging.Formatter | None) -> bool:
    """Whether a handler already carries one of our JSON formatters."""
    if isinstance(formatter, JsonFormatter):
        return True
    return structlog is not None and isinstance(formatter, structlog.stdlib.ProcessorFormatter)


def structured_logging_backend() -> str:
    """Which pipeline renders records: ``structlog`` or ``stdlib``."""
    return "structlog" if structlog is not None else "stdlib"


def configure_logging() -> bool:
    """Install the JSON handler when requested; return whether active.

    Idempotent: repeated calls (tests, embedded use) do not stack
    handlers. The handler writes to stderr so stdout stays reserved
    for command output; ``SOLVARA_LOG_FILE`` additionally mirrors
    records to a rotating file.
    """
    if not logging_enabled():
        return False
    logger = logging.getLogger(LOGGER_NAME)
    existing = [
        handler
        for handler in logger.handlers
        if _is_our_formatter(handler.formatter)
        and getattr(handler, "_solvara_log_file", None) is None
    ]
    if existing:
        # Rebind to the current stderr: embedders and test capture
        # replace sys.stderr after the handler was first installed,
        # and the previous stream may already be closed.
        for handler in existing:
            if isinstance(handler, logging.StreamHandler):
                try:
                    handler.setStream(sys.stderr)
                except ValueError:
                    handler.stream = sys.stderr
    else:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(_make_formatter())
        logger.addHandler(handler)
    _sync_file_handler(logger)
    logger.setLevel(_configured_level())
    logger.propagate = False
    return True


def _level_for_status(status: int) -> int:
    """Map the exit-code contract onto log severity.

    ``0`` answered is routine (info), ``1`` is a negative or partial
    answer an operator may want to notice (warning), and ``2`` is
    unusable input or environment (error). A wrapper can therefore
    alert on ``level`` alone without re-deriving the exit contract.
    """
    if status == 0:
        return logging.INFO
    if status == 1:
        return logging.WARNING
    return logging.ERROR


def get_logger(component: str = "") -> logging.Logger:
    """The logger for one subsystem: ``solvara.<component>``.

    Child loggers inherit the parent's JSON handler and level, so
    production code names its component once and every record it
    emits is filterable by subsystem without a second handler
    stack. An empty component is the root ``solvara`` logger the
    command lifecycle records use.
    """
    return logging.getLogger(f"{LOGGER_NAME}.{component}" if component else LOGGER_NAME)


def _emit(
    event: str,
    level: int,
    fields: dict[str, object],
    *,
    component: str = "",
    request_id: str | None = None,
) -> None:
    """One structured record through the component logger.

    The single emission path for lifecycle and in-command events:
    it attaches the correlation ids (explicit ``request_id`` wins,
    else the bound one) under both names and stays a no-op when
    structured logging is not enabled.
    """
    if not logging_enabled():
        return
    bound = request_id if request_id is not None else current_request_id()
    if bound:
        # The bound id wins over any caller-supplied field of the
        # same name, so request_id and command_id always agree.
        fields["request_id"] = bound
        # command_id is the lifecycle name for the same correlation
        # value: one invocation == one command execution.
        fields["command_id"] = bound
    # Reserved identity fields are minted by the pipeline; a caller
    # field of the same name must not spoof the record a wrapper
    # filters and alerts on.
    fields = {
        key: value for key, value in fields.items() if key not in {"ts", "level", "logger", "event"}
    }
    if structlog is not None:
        _configure_structlog()
        name = f"{LOGGER_NAME}.{component}" if component else LOGGER_NAME
        structlog.get_logger(name).bind(**fields).log(level, event)
    else:
        get_logger(component).log(level, event, extra={"fields": fields})


def log_event(
    event: str, *, level: int = logging.INFO, component: str = "", **fields: object
) -> None:
    """Emit one structured event inside the current command.

    The bound request id is attached automatically when present, so
    an event emitted deep in a command correlates with the command
    record that closes the invocation. ``component`` names the
    emitting subsystem (``store``, ``transfer``, ``health`` …) and
    becomes the record's ``solvara.<component>`` logger.
    """
    _emit(event, level, dict(fields), component=component)


def outcome_for_status(status: int) -> str:
    """Lifecycle outcome word for an exit status.

    ``success`` (0, answered), ``negative`` (1, a real answer that is
    no/partial/conflict) and ``error`` (2, unusable input or
    environment) let a wrapper aggregate outcomes without encoding
    the exit-code contract a second time.
    """
    if status == 0:
        return "success"
    if status == 1:
        return "negative"
    return "error"


def log_command_started(command: str, actor: str) -> None:
    """Emit the opening lifecycle record for a command.

    Paired with the closing ``command`` record from
    :func:`log_command` under the same ``command_id``: a start with
    no finish in a merged stream is a process that died mid-command
    (kill, OOM, power), which a finish-only log cannot distinguish
    from a command that never ran.
    """
    _emit(
        "command_started",
        logging.INFO,
        {"command": command, "actor": actor, "phase": "started"},
    )


def log_command(
    command: str,
    actor: str,
    status: int,
    started: float,
    *,
    error_code: str | None = None,
    request_id: str | None = None,
) -> None:
    """Emit the closing lifecycle record for a finished command."""
    fields: dict[str, object] = {
        "command": command,
        "actor": actor,
        "phase": "finished",
        "outcome": outcome_for_status(status),
        "status": status,
        "duration_ms": round((time.monotonic() - started) * 1000, 3),
    }
    if error_code is not None:
        fields["error"] = error_code
    _emit("command", _level_for_status(status), fields, request_id=request_id)
