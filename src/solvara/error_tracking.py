"""Optional Sentry error tracking for unexpected failures.

Solvara's local error reports and ``errors.jsonl`` log remain the
record of truth: they work offline, beside the database, with no
account. This module adds the hosted half an operator running a
fleet of Solvara installs actually wants — crashes grouped across
machines in Sentry — without making it a runtime requirement.

Tracking is strictly opt-in and doubly gated: the ``observability``
extra must be installed (``pip install 'solvara[observability]'``)
*and* a DSN must be supplied through ``SOLVARA_SENTRY_DSN`` (or the
conventional ``SENTRY_DSN``). With either missing, every function
here is a no-op and the CLI behaves exactly as before.

Only failures that indicate a bug or a broken environment are
reported — unexpected exceptions (``internal_error``) and database
errors (``database_error``). Typed domain refusals (a site that
does not exist, a permit already active) are answers, not defects;
sending them would bury real crashes in operator noise.

Privacy is conservative by construction: ``send_default_pii`` is
off, tracing is off (a local CLI has no request spans to sample),
the actor identity is never attached, and a ``before_send`` scrub
strips environment variables, local variable values and any field
whose name looks like a credential before an event leaves the
machine. What does leave is the exception type and frames, the
stable error code, the command path, the request id, and the
Solvara/schema versions — enough to group and reproduce, nothing
about the fleet data itself.

A misconfigured DSN or an unreachable Sentry must never fail the
command being observed, so initialisation and capture swallow
their own errors and report failure through the return value.
"""

from __future__ import annotations

import os
import re
from types import ModuleType
from typing import Any

from solvara import __version__

# Error codes that mean "bug or broken environment", as opposed to
# a typed domain answer. Kept as a closed set so a new domain code
# is never reported by accident.
TRACKED_CODES = frozenset({"internal_error", "database_error"})

# Field names that must never leave the machine, wherever they
# appear in an event payload.
_SENSITIVE = re.compile(
    r"(?i)(password|passwd|secret|token|api[_-]?key|authorization|cookie|dsn|credential)"
)

_configured_dsn = ""
_active = False


def _dsn() -> str:
    """The configured DSN, Solvara-specific name winning."""
    return (
        os.environ.get("SOLVARA_SENTRY_DSN", "").strip() or os.environ.get("SENTRY_DSN", "").strip()
    )


def _scrub(value: Any) -> Any:
    """Recursively drop credential-shaped fields from an event."""
    if isinstance(value, dict):
        return {key: _scrub(item) for key, item in value.items() if not _SENSITIVE.search(str(key))}
    if isinstance(value, list):
        return [_scrub(item) for item in value]
    return value


def _before_send(event: dict[str, Any], _hint: dict[str, Any]) -> dict[str, Any]:
    """Last line of defence before an event leaves the machine.

    Removes the process environment and local-variable values
    (frames keep file/function/line, which is what grouping needs),
    then scrubs credential-shaped keys anywhere else in the event.
    """
    event.pop("environ", None)
    exception = event.get("exception")
    if isinstance(exception, dict):
        for entry in exception.get("values", []):
            if isinstance(entry, dict):
                stacktrace = entry.get("stacktrace")
                if isinstance(stacktrace, dict):
                    for frame in stacktrace.get("frames", []):
                        if isinstance(frame, dict):
                            frame.pop("vars", None)
    scrubbed = _scrub(event)
    return scrubbed if isinstance(scrubbed, dict) else event


def _load_sdk() -> ModuleType | None:
    """The installed Sentry SDK module, or ``None`` without the extra."""
    try:
        import sentry_sdk
    except ImportError:
        return None
    return sentry_sdk


def configure_error_tracking() -> bool:
    """Initialise Sentry when a DSN is configured; return active.

    Idempotent for a given DSN: repeated calls in one process (the
    test suite, embedded use) do not re-initialise the SDK. A
    changed DSN re-initialises, so an embedder rotating credentials
    is honoured. Any SDK failure degrades to inactive.
    """
    global _configured_dsn, _active
    dsn = _dsn()
    if not dsn:
        _configured_dsn = ""
        _active = False
        return False
    if _active and dsn == _configured_dsn:
        return True
    sdk = _load_sdk()
    if sdk is None:
        _configured_dsn = dsn
        _active = False
        return False
    try:
        sdk.init(
            dsn=dsn,
            release=f"solvara@{__version__}",
            environment=os.environ.get("SOLVARA_ENV", "production").strip() or "production",
            send_default_pii=False,
            traces_sample_rate=0.0,
            before_send=_before_send,
        )
    except Exception:  # a bad DSN must not fail the command
        _configured_dsn = dsn
        _active = False
        return False
    _configured_dsn = dsn
    _active = True
    return True


def tracking_status() -> dict[str, object]:
    """Operator-facing state for ``health``/``metrics`` payloads.

    Reports whether a DSN is configured, whether the SDK is
    installed, and whether tracking is actually active — the three
    ways "I set the DSN but nothing arrives" can happen, without
    ever echoing the DSN itself.
    """
    return {
        "error_tracking_configured": bool(_dsn()),
        "error_tracking_installed": _load_sdk() is not None,
        "error_tracking_active": _active,
    }


def capture_error(
    exc: BaseException | None,
    *,
    code: str,
    command: str,
    request_id: str = "",
    exit_status: int = 2,
) -> str | None:
    """Report one tracked failure to Sentry; return the event id.

    Returns ``None`` when tracking is inactive, the code is a
    typed domain answer, or capture itself fails — callers treat
    the id as optional payload decoration, never as a gate.
    """
    if code not in TRACKED_CODES or exc is None:
        return None
    if not configure_error_tracking():
        return None
    sdk = _load_sdk()
    if sdk is None:  # pragma: no cover - configure already checked
        return None
    try:
        with sdk.push_scope() as scope:
            scope.set_tag("error_code", code)
            scope.set_tag("command", command)
            scope.set_tag("solvara_version", __version__)
            if request_id:
                scope.set_tag("request_id", request_id)
            scope.set_context(
                "solvara",
                {"exit_status": exit_status, "command": command},
            )
            event_id = sdk.capture_exception(exc)
    except Exception:  # capture must never mask the real failure
        return None
    return str(event_id) if event_id else None
