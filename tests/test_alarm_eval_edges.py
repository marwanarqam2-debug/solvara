"""Alarm evaluation edges: zone boundaries and the delay clock.

``alarm_eval`` had no direct tests. The zone table pins the
hysteresis seams (at threshold clears, at threshold+deadband
holds, one milli past breaches -- mirrored for ``below``). The
delay clock computed ``pending_since + delay`` as a datetime, so
a breach pending near 9999-12-31 overflowed on the next reading
instead of reporting the seconds still to run; elapsed-seconds
arithmetic cannot overflow and keeps the boundary exact (a
reading at exactly ``pending_since + delay`` raises).
"""

from __future__ import annotations

import pytest

from solvara.alarm_eval import zone_of
from solvara.store import Row
from tests.conftest import Runner, command, ok

_RULE_DEFAULTS: dict[str, str | None] = {
    "--site": "SITE-01",
    "--name": "HotPanel",
    "--metric": "temperature",
    "--comparator": "above",
    "--threshold": "60",
    "--severity": "critical",
    "--deadband": "2",
    "--delay-seconds": "3600",
}


def _rule(comparator: str) -> Row:
    return {  # type: ignore[return-value]
        "comparator": comparator,
        "threshold_milli": 60_000,
        "deadband_milli": 2_000,
    }


@pytest.mark.parametrize(
    ("comparator", "value_milli", "zone"),
    [
        ("above", 59_999, "clear"),
        ("above", 60_000, "clear"),  # at threshold clears
        ("above", 60_001, "hold"),
        ("above", 62_000, "hold"),  # at threshold+deadband holds
        ("above", 62_001, "breach"),
        ("below", 60_001, "clear"),
        ("below", 60_000, "clear"),
        ("below", 59_999, "hold"),
        ("below", 58_000, "hold"),
        ("below", 57_999, "breach"),
    ],
)
def test_zone_boundaries(comparator: str, value_milli: int, zone: str) -> None:
    assert zone_of(_rule(comparator), value_milli) == zone


def _delayed_rule(run: Runner) -> None:
    status, _payload, text = command(
        run, ("alarm-rule", "add"), dict(_RULE_DEFAULTS), "TEMP-HI"
    )
    assert status == 0, text


def _evaluate(run: Runner, at: str) -> dict:  # type: ignore[type-arg]
    return ok(run, f"alarm evaluate --rule TEMP-HI --value 70 --at {at}")["evaluation"]


def test_delay_boundary_exact_second_raises(seeded: Runner) -> None:
    _delayed_rule(seeded)
    first = _evaluate(seeded, "2026-01-01T00:00:00Z")
    assert first["outcome"] == "pending"
    assert first["delay_remaining_seconds"] == 3600
    # One second short still waits, with exactly one second left.
    waiting = _evaluate(seeded, "2026-01-01T00:59:59Z")
    assert waiting["outcome"] == "pending"
    assert waiting["delay_remaining_seconds"] == 1
    raised = _evaluate(seeded, "2026-01-01T01:00:00Z")
    assert raised["outcome"] == "raised"
    assert raised["pending_since"] is None


def test_delay_pending_at_calendar_max(seeded: Runner) -> None:
    _delayed_rule(seeded)
    first = _evaluate(seeded, "9999-12-31T23:00:00Z")
    assert first["outcome"] == "pending"
    # pending_since + 3600s is past the representable calendar;
    # the remaining wait is still exact, not an OverflowError.
    waiting = _evaluate(seeded, "9999-12-31T23:59:59Z")
    assert waiting["outcome"] == "pending"
    assert waiting["delay_remaining_seconds"] == 3600 - 3599
