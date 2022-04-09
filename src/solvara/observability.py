"""Structured operational logging.

Logging is opt-in through ``SOLVARA_LOG=json`` so normal CLI output
stays clean for piping. When enabled, every command — success,
negative answer, or error — emits one JSON object per line to stderr
with the command path, actor, exit status, duration, and, for errors,
the stable error code. That is the whole contract: one line per
command, machine-parseable, no free-text messages to scrape.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import time

LOGGER_NAME = "solvara"


class JsonFormatter(logging.Formatter):
    """Render a log record as one JSON object.

    Structured fields ride on the record as ``fields``; the formatter
    merges them with the level and logger name so callers never build
    JSON strings by hand.
    """

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "level": record.levelname.lower(),
            "logger": record.name,
            "event": record.getMessage(),
        }
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            payload.update(fields)
        return json.dumps(payload, sort_keys=True)


def logging_enabled() -> bool:
    return os.environ.get("SOLVARA_LOG") == "json"


def configure_logging() -> bool:
    """Install the JSON handler when requested; return whether active.

    Idempotent: repeated calls (tests, embedded use) do not stack
    handlers. The handler writes to stderr so stdout stays reserved
    for command output.
    """
    if not logging_enabled():
        return False
    logger = logging.getLogger(LOGGER_NAME)
    existing = [
        handler for handler in logger.handlers if isinstance(handler.formatter, JsonFormatter)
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
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    return True


def log_command(
    command: str,
    actor: str,
    status: int,
    started: float,
    *,
    error_code: str | None = None,
) -> None:
    """Emit the one-line structured record for a finished command."""
    if not logging_enabled():
        return
    fields: dict[str, object] = {
        "command": command,
        "actor": actor,
        "status": status,
        "duration_ms": round((time.monotonic() - started) * 1000, 3),
    }
    if error_code is not None:
        fields["error"] = error_code
    logging.getLogger(LOGGER_NAME).info("command", extra={"fields": fields})
