"""Flex dispatch notice/ramp compares at the calendar ends.

Dispatch eligibility added the load ramp to the dispatch instant
and subtracted the portfolio notice from the event start with raw
``timedelta`` arithmetic: a dispatch at 9999-12-31T23:00 with a
240-minute ramp, and an event starting 30 minutes into year 1
under a 60-minute notice, both raised ``OverflowError`` instead
of the intended capacity/notice conflict. Scheduling an event
under a contract ending 9999-12-31 also overflowed computing
``ends_on + 1 day``. All three are now elapsed/ordinal compares,
exact at the boundary: a ramp that fits exactly is eligible.
"""

from __future__ import annotations

from tests.conftest import Runner, err_status, ok
from tests.test_flexibility import add_contract, add_load, add_portfolio


def _activate(run: Runner, on: str) -> None:
    ok(run, "flexload status FL-01 active")
    ok(run, "flexportfolio status FP-01 active")
    status, payload, _ = run(
        "flexcontract", "status", "FC-01", "active", "--on", on, actor="second.lead"
    )
    assert status == 0, payload


def test_dispatch_ramp_at_calendar_maximum(seeded: Runner) -> None:
    add_portfolio(seeded, **{"--min-notice-minutes": "0"})
    add_load(seeded, **{"--ramp-minutes": "240", "--enrolled-on": "9999-01-01"})
    add_contract(
        seeded,
        **{
            "--starts-on": "9999-01-01",
            "--ends-on": "9999-12-31",
            "--committed-kw": "100",
        },
    )
    _activate(seeded, "9999-06-01")
    ok(
        seeded,
        "flexevent add EV-01 --contract FC-01 --direction reduce"
        " --starts-at 9999-12-31T23:00:00Z --ends-at 9999-12-31T23:30:00Z"
        " --target-kw 100",
    )
    # Dispatched at the start, the 240-minute ramp cannot fit.
    assert err_status(seeded, "flexevent status EV-01 dispatched --at 9999-12-31T23:00:00Z") == (
        1,
        "insufficient_flexible_capacity",
    )
    # Exactly one ramp before the start fits exactly.
    event = ok(seeded, "flexevent status EV-01 dispatched --at 9999-12-31T19:00:00Z")["flex_event"]
    assert event["status"] == "dispatched"
    assert ok(seeded, "flexdispatch list --event EV-01")["count"] == 1


def test_dispatch_notice_at_calendar_minimum(seeded: Runner) -> None:
    add_portfolio(seeded)  # 60-minute minimum notice
    add_load(seeded, **{"--enrolled-on": "0001-01-01"})
    add_contract(
        seeded,
        **{
            "--starts-on": "0001-01-01",
            "--ends-on": "0001-12-31",
            "--committed-kw": "100",
        },
    )
    _activate(seeded, "0001-01-01")
    ok(
        seeded,
        "flexevent add EV-01 --contract FC-01 --direction reduce"
        " --starts-at 0001-01-01T00:30:00Z --ends-at 0001-01-01T01:00:00Z"
        " --target-kw 100",
    )
    # Only 30 of the required 60 notice minutes are available.
    assert err_status(seeded, "flexevent status EV-01 dispatched --at 0001-01-01T00:00:00Z") == (
        1,
        "insufficient_notice",
    )
