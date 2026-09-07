"""Optional Sentry error tracking and the structlog pipeline."""

from __future__ import annotations

import json
import sys
import types
from typing import Any

import pytest

from solvara import error_tracking, observability
from tests.conftest import Runner


class _FakeScope:
    def __init__(self) -> None:
        self.tags: dict[str, str] = {}
        self.contexts: dict[str, dict[str, object]] = {}

    def __enter__(self) -> _FakeScope:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def set_tag(self, key: str, value: str) -> None:
        self.tags[key] = value

    def set_context(self, key: str, value: dict[str, object]) -> None:
        self.contexts[key] = value


class _FakeSdk(types.ModuleType):
    def __init__(self) -> None:
        super().__init__("sentry_sdk")
        self.init_kwargs: dict[str, Any] = {}
        self.captured: list[BaseException] = []
        self.scope = _FakeScope()

    def init(self, **kwargs: Any) -> None:
        self.init_kwargs = kwargs

    def push_scope(self) -> _FakeScope:
        return self.scope

    def capture_exception(self, exc: BaseException) -> str:
        self.captured.append(exc)
        return "event-123"


@pytest.fixture(autouse=True)
def _reset_tracking(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SOLVARA_SENTRY_DSN", raising=False)
    monkeypatch.delenv("SENTRY_DSN", raising=False)
    error_tracking._configured_dsn = ""
    error_tracking._active = False


def test_tracking_inactive_without_dsn() -> None:
    assert error_tracking.configure_error_tracking() is False
    status = error_tracking.tracking_status()
    assert status["error_tracking_configured"] is False
    assert status["error_tracking_active"] is False
    assert (
        error_tracking.capture_error(
            RuntimeError("boom"), code="internal_error", command="site list"
        )
        is None
    )


def test_tracking_captures_only_bug_codes(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeSdk()
    monkeypatch.setitem(sys.modules, "sentry_sdk", fake)
    monkeypatch.setenv("SOLVARA_SENTRY_DSN", "https://public@example.invalid/1")
    monkeypatch.setenv("SOLVARA_ENV", "staging")
    assert error_tracking.configure_error_tracking() is True
    assert fake.init_kwargs["send_default_pii"] is False
    assert fake.init_kwargs["traces_sample_rate"] == 0.0
    assert fake.init_kwargs["environment"] == "staging"
    assert fake.init_kwargs["release"].startswith("solvara@")
    # Idempotent for the same DSN.
    fake.init_kwargs = {}
    assert error_tracking.configure_error_tracking() is True
    assert fake.init_kwargs == {}
    # Typed domain answers are never reported.
    assert (
        error_tracking.capture_error(
            RuntimeError("nope"), code="site_not_found", command="site show"
        )
        is None
    )
    assert fake.captured == []
    event_id = error_tracking.capture_error(
        RuntimeError("boom"),
        code="internal_error",
        command="site list",
        request_id="req-1",
    )
    assert event_id == "event-123"
    assert fake.scope.tags["error_code"] == "internal_error"
    assert fake.scope.tags["command"] == "site list"
    assert fake.scope.tags["request_id"] == "req-1"
    assert "actor" not in fake.scope.tags


def test_tracking_degrades_on_bad_sdk(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeSdk()

    def broken_init(**kwargs: Any) -> None:
        raise ValueError("bad dsn")

    fake.init = broken_init  # type: ignore[method-assign]
    monkeypatch.setitem(sys.modules, "sentry_sdk", fake)
    monkeypatch.setenv("SOLVARA_SENTRY_DSN", "not-a-dsn")
    assert error_tracking.configure_error_tracking() is False
    assert error_tracking.tracking_status()["error_tracking_active"] is False


def test_before_send_scrubs_secrets_and_locals() -> None:
    event: dict[str, Any] = {
        "environ": {"HOME": "/home/ops"},
        "exception": {
            "values": [
                {"stacktrace": {"frames": [{"filename": "cli.py", "vars": {"password": "x"}}]}}
            ]
        },
        "extra": {"api_key": "abc", "command": "site list", "nested": {"token": "t"}},
    }
    scrubbed = error_tracking._before_send(event, {})
    assert "environ" not in scrubbed
    frame = scrubbed["exception"]["values"][0]["stacktrace"]["frames"][0]
    assert frame == {"filename": "cli.py"}
    assert scrubbed["extra"] == {"command": "site list", "nested": {}}


def test_health_reports_tracking_state(seeded: Runner) -> None:
    status, payload, _ = seeded("health")
    assert status == 0
    health = payload["health"]  # type: ignore[index]
    assert health["error_tracking_configured"] is False
    assert health["error_tracking_active"] is False
    assert health["structured_logging"] in {"structlog", "stdlib"}
    status, payload, _ = seeded("metrics")
    assert status == 0
    metrics = payload["metrics"]  # type: ignore[index]
    assert metrics["error_tracking_active"] is False


def test_structlog_pipeline_record_shape(seeded: Runner, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOLVARA_LOG", "json")
    status, _, out = seeded("site", "list", as_json=False)
    assert status == 0
    records = [json.loads(line) for line in out.splitlines() if line.startswith("{")]
    finished = [r for r in records if r.get("event") == "command"]
    assert finished, out
    record = finished[-1]
    assert record["ts"].endswith("Z")
    assert record["level"] == "info"
    assert record["logger"] == "solvara"
    assert record["command"] == "site list"
    assert observability.structured_logging_backend() in {"structlog", "stdlib"}
