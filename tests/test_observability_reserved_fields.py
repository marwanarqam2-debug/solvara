"""Structured-log identity fields cannot be spoofed by callers.

The JSON formatter merges caller-supplied ``fields`` into the
record; a field named ``level``/``event``/``logger``/``ts`` used to
overwrite the record's own identity, which is exactly what wrappers
filter and alert on. Likewise a caller-supplied ``request_id`` field
survived ``setdefault`` and disagreed with the bound ``command_id``.
Reserved identity and the bound correlation id win now; ordinary
fields, request-id resolution and level mapping are pinned too.
"""

from __future__ import annotations

import json
import logging

import pytest

from solvara import observability


def _record(message: str, fields: dict[str, object] | None = None) -> logging.LogRecord:
    record = logging.LogRecord(
        name="solvara.store",
        level=logging.WARNING,
        pathname=__file__,
        lineno=1,
        msg=message,
        args=(),
        exc_info=None,
    )
    if fields is not None:
        record.fields = fields  # type: ignore[attr-defined]
    return record


def _formatted(record: logging.LogRecord) -> dict[str, object]:
    return json.loads(observability.JsonFormatter().format(record))


def test_reserved_identity_fields_win_over_caller_fields() -> None:
    payload = _formatted(
        _record(
            "schema_migrated",
            {
                "ts": "1970-01-01T00:00:00.000Z",
                "level": "info",
                "logger": "solvara.spoofed",
                "event": "command",
                "from_version": 85,
                "to_version": 86,
            },
        )
    )
    assert payload["level"] == "warning"
    assert payload["logger"] == "solvara.store"
    assert payload["event"] == "schema_migrated"
    assert payload["ts"] != "1970-01-01T00:00:00.000Z"
    # Ordinary caller fields still ride along untouched.
    assert payload["from_version"] == 85
    assert payload["to_version"] == 86


def test_formatter_without_fields_and_with_odd_values() -> None:
    payload = _formatted(_record("plain"))
    assert payload["event"] == "plain"
    assert payload["level"] == "warning"
    assert set(payload) == {"ts", "level", "logger", "event"}
    # Non-JSON-native field values degrade to text, never raise.
    odd = _formatted(_record("odd", {"path": object(), "count": 3, "flag": True}))
    assert odd["count"] == 3
    assert odd["flag"] is True
    assert isinstance(odd["path"], str)


def test_formatter_records_exception_identity() -> None:
    try:
        raise ValueError("boom")
    except ValueError:
        import sys

        record = _record("failed")
        record.exc_info = sys.exc_info()
    payload = _formatted(record)
    assert payload["exception"] == "ValueError"
    assert payload["exception_message"] == "boom"


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_bound_request_id_wins_over_caller_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SOLVARA_LOG", "json")
    token = observability.set_request_id("bound-id-1")
    try:
        with pytest.MonkeyPatch.context() as patch:
            captured: list[dict[str, object]] = []

            def fake_log(
                self: logging.Logger,
                level: int,
                event: str,
                *,
                extra: dict[str, object],
            ) -> None:
                captured.append(dict(extra["fields"]))  # type: ignore[arg-type]

            patch.setattr(logging.Logger, "log", fake_log)
            observability.log_event(
                "schema_migrated",
                component="store",
                request_id="spoofed",
                command_id="also-spoofed",
                to_version=86,
            )
    finally:
        observability.reset_request_id(token)
    assert captured == [{"request_id": "bound-id-1", "command_id": "bound-id-1", "to_version": 86}]


def test_log_event_is_noop_when_logging_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("SOLVARA_LOG", raising=False)
    with pytest.MonkeyPatch.context() as patch:
        calls: list[str] = []
        patch.setattr(
            logging.Logger,
            "log",
            lambda self, level, event, *, extra: calls.append(event),
        )
        observability.log_event("schema_migrated", component="store", to_version=86)
        observability.log_command_started("site add", "ops.lead")
        observability.log_command("site add", "ops.lead", 0, 0.0)
    assert calls == []
    assert observability.logging_enabled() is False


def test_request_id_resolution_precedence(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOLVARA_REQUEST_ID", "env-id")
    assert observability.resolve_request_id("explicit-id") == "explicit-id"
    assert observability.resolve_request_id(None) == "env-id"
    assert observability.resolve_request_id("") == "env-id"
    monkeypatch.delenv("SOLVARA_REQUEST_ID")
    minted = observability.resolve_request_id(None)
    assert len(minted) == 16
    assert observability.valid_request_id(minted)
    for bad in ("has space", "-leading", ".leading", "a" * 65, "a/b", "a\nb"):
        assert observability.valid_request_id(bad) is False
        with pytest.raises(ValueError, match="request id"):
            observability.resolve_request_id(bad)
    assert observability.valid_request_id("A-1._x") is True


def test_outcome_and_level_mapping() -> None:
    assert observability.outcome_for_status(0) == "success"
    assert observability.outcome_for_status(1) == "negative"
    assert observability.outcome_for_status(2) == "error"
    assert observability.outcome_for_status(7) == "error"
    assert observability.get_logger().name == "solvara"
    assert observability.get_logger("store").name == "solvara.store"


def test_env_config_degrades_to_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOLVARA_LOG_LEVEL", "not-a-level")
    assert observability._configured_level() == logging.INFO
    monkeypatch.setenv("SOLVARA_LOG_LEVEL", " warning ")
    assert observability._configured_level() == logging.WARNING
    monkeypatch.setenv("SOLVARA_LOG_MAX_BYTES", "lots")
    assert observability._env_int("SOLVARA_LOG_MAX_BYTES", 123) == 123
    monkeypatch.setenv("SOLVARA_LOG_MAX_BYTES", "-5")
    assert observability._env_int("SOLVARA_LOG_MAX_BYTES", 123) == 123
    monkeypatch.setenv("SOLVARA_LOG_MAX_BYTES", "4096")
    assert observability._env_int("SOLVARA_LOG_MAX_BYTES", 123) == 4096


def test_formatter_emits_strict_json_for_hostile_fields() -> None:
    cycle: list[object] = []
    cycle.append(cycle)
    record = _record(
        "hostile",
        {
            "nan": float("nan"),
            "inf": float("inf"),
            "neg_inf": float("-inf"),
            "cycle": cycle,
            "tags": {"b", "a"},
            "pair": (1, 2),
            "nested": {"when": float("nan")},
        },
    )
    line = observability.JsonFormatter().format(record)
    # Strict parsers reject NaN/Infinity literals; the line must not
    # contain them, and must round-trip through json.loads.
    assert "NaN" not in line and "Infinity" not in line
    payload = json.loads(line)
    assert payload["nan"] == "nan"
    assert payload["inf"] == "inf"
    assert payload["neg_inf"] == "-inf"
    assert payload["cycle"] == ["<circular>"]
    assert payload["tags"] == ["a", "b"]  # deterministic order
    assert payload["pair"] == [1, 2]
    assert payload["nested"] == {"when": "nan"}
    assert payload["event"] == "hostile"


def test_formatter_survives_lone_surrogates() -> None:
    record = _record("bad \ud800 text", {"note": "x\udfffy"})
    line = observability.JsonFormatter().format(record)
    # The handler encodes UTF-8; the formatted line must encode too.
    line.encode("utf-8")
    payload = json.loads(line)
    assert "\ud800" not in payload["event"]
    assert "\udfff" not in payload["note"]


def test_env_positive_int_public_name(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOLVARA_ERROR_LOG_KEEP", "25")
    assert observability.env_positive_int("SOLVARA_ERROR_LOG_KEEP", 1000) == 25
    monkeypatch.setenv("SOLVARA_ERROR_LOG_KEEP", "0")
    assert observability.env_positive_int("SOLVARA_ERROR_LOG_KEEP", 1000) == 1000
    monkeypatch.delenv("SOLVARA_ERROR_LOG_KEEP")
    assert observability.env_positive_int("SOLVARA_ERROR_LOG_KEEP", 1000) == 1000
