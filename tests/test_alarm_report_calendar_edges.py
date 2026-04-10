"""Alarm report instants and stored-stamp formatting at the calendar ends.

Three verified crashes/gaps: the escalation check added the
severity limit to ``raised_at`` (unrepresentable for an alarm
raised minutes before 9999-12-31T23:59:59Z), the stale and KPI
reports subtracted their age window from an instant near year 1,
and ``format_instant`` relied on ``strftime("%Y")``, which does
not zero-pad years below 1000 on this platform -- a stamp like
``999-01-01T00:00:00Z`` sorts after ``1000-01-01T00:00:00Z`` and
breaks every lexicographic stored-stamp comparison. Escalation is
now an elapsed compare, stale cutoffs use
``timeutil.trailing_instant_bound``, and stamps/month labels are
formatted field by field.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from solvara.timeutil import (
    format_instant,
    format_month,
    parse_instant,
    trailing_instant_bound,
)
from tests.conftest import Runner, ok
from tests.test_alarms import raise_alarm, rule_ok

UTC = timezone.utc


@pytest.mark.parametrize(
    ("moment", "expected"),
    [
        (datetime(1, 1, 1, tzinfo=UTC), "0001-01-01T00:00:00Z"),
        (datetime(999, 12, 31, 23, 59, 59, tzinfo=UTC), "0999-12-31T23:59:59Z"),
        (datetime(1000, 1, 1, tzinfo=UTC), "1000-01-01T00:00:00Z"),
        (datetime(2026, 2, 3, 4, 5, 6, tzinfo=UTC), "2026-02-03T04:05:06Z"),
        (datetime(9999, 12, 31, 23, 59, 59, tzinfo=UTC), "9999-12-31T23:59:59Z"),
    ],
)
def test_format_instant_zero_pads_year(moment: datetime, expected: str) -> None:
    assert format_instant(moment) == expected
    assert parse_instant(expected) == moment


def test_stamps_sort_chronologically_across_year_1000() -> None:
    stamps = [
        format_instant(datetime(year, 6, 1, tzinfo=UTC))
        for year in (1, 99, 999, 1000, 2026, 9999)
    ]
    assert stamps == sorted(stamps)


@pytest.mark.parametrize(
    ("day", "expected"),
    [(date(1, 1, 1), "0001-01"), (date(999, 12, 1), "0999-12"), (date(2026, 2, 1), "2026-02")],
)
def test_format_month_zero_pads_year(day: date, expected: str) -> None:
    assert format_month(day) == expected


@pytest.mark.parametrize(
    ("moment", "seconds", "expected"),
    [
        (datetime(2026, 1, 2, tzinfo=UTC), 86_400, "2026-01-01T00:00:00Z"),
        (datetime(1, 1, 2, tzinfo=UTC), 86_400, "0001-01-01T00:00:00Z"),
        (datetime(1, 1, 1, 0, 0, 1, tzinfo=UTC), 1, "0001-01-01T00:00:00Z"),
        (datetime(1, 1, 1, tzinfo=UTC), 1, ""),
        (datetime(1, 1, 1, tzinfo=UTC), 86_400, ""),
        (datetime(2026, 1, 1, tzinfo=UTC), 10**18, ""),
        (datetime(9999, 12, 31, 23, 59, 59, tzinfo=UTC), 59, "9999-12-31T23:59:00Z"),
    ],
)
def test_trailing_instant_bound_table(moment: datetime, seconds: int, expected: str) -> None:
    assert trailing_instant_bound(moment, seconds) == expected


def test_escalation_near_calendar_maximum(seeded: Runner) -> None:
    rule_ok(seeded)  # critical, 15-minute limit
    raise_alarm(seeded, "ALM-LATE", "70", "9999-12-31T23:50:00Z")
    # Age 599s is inside the limit; raised + limit is unrepresentable.
    status, payload, _ = seeded(
        "alarm-report", "escalations", "--at", "9999-12-31T23:59:59Z"
    )
    assert status == 0
    assert payload["report"]["count"] == 0  # type: ignore[index]
    rule_ok(seeded, "TEMP-HI-2", **{"--metric": "power"})
    raise_alarm(seeded, "ALM-OLD", "70", "9999-12-31T23:40:00Z", "TEMP-HI-2")
    status, payload, _ = seeded(
        "alarm-report", "escalations", "--at", "9999-12-31T23:59:59Z"
    )
    assert status == 1
    report = payload["report"]  # type: ignore[index]
    assert [item["code"] for item in report["escalations"]] == ["ALM-OLD"]
    assert report["escalations"][0]["age_seconds"] == 1199


def test_stale_and_kpis_near_calendar_minimum(seeded: Runner) -> None:
    status, payload, _ = seeded(
        "alarm-report", "stale", "--at", "0001-01-01T00:00:00Z", "--site", "SITE-01"
    )
    assert status == 0
    assert payload["report"]["count"] == 0  # type: ignore[index]
    # A minimum age larger than the calendar matches nothing.
    status, payload, _ = seeded(
        "alarm-report",
        "stale",
        "--at",
        "2026-01-01T00:00:00Z",
        "--min-age-seconds=1000000000000000000",
    )
    assert status == 0
    assert payload["report"]["count"] == 0  # type: ignore[index]
    kpis = ok(
        seeded,
        "alarm-report kpis --site SITE-01"
        " --from 0001-01-01T00:00:00Z --to 0001-01-01T01:00:00Z",
    )["report"]
    assert kpis["raised"] == 0 and kpis["stale_active"] == []
