"""Weather/telemetry bucket walks at the calendar ceiling.

Bucket bounds and cursors advanced with raw ``timedelta``
arithmetic: a daily weather bucket on 9999-12-31, a monthly
bucket for December 9999, an hourly telemetry bucket starting
23:00 on the final day, and a telemetry gap slot ending past
the maximum all raised ``OverflowError``. Bounds now cap at the
calendar maximum (the caller clips to the window end), cursors
advance by elapsed compare, and a gap range ending past the
maximum carries the lexicographic ``T24`` end bound.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from solvara import weather_agg
from tests.conftest import Runner, ok, report_payload
from tests.test_telemetry import add_channel

UTC = timezone.utc
MAX_STAMP = "9999-12-31T23:59:59Z"


@pytest.mark.parametrize(
    ("moment", "bucket", "label"),
    [
        (datetime(9999, 12, 31, 12, tzinfo=UTC), "daily", "9999-12-31"),
        (datetime(9999, 12, 15, tzinfo=UTC), "monthly", "9999-12"),
        (datetime(1, 1, 15, tzinfo=UTC), "monthly", "0001-01"),
        (datetime(2026, 2, 15, tzinfo=UTC), "monthly", "2026-02"),
    ],
)
def test_bucket_bounds_at_calendar_ends(moment: datetime, bucket: str, label: str) -> None:
    start, end, period = weather_agg._bucket_bounds(moment, bucket)
    assert period == label
    assert start <= moment < end or end == datetime.max.replace(tzinfo=UTC)


def test_weather_buckets_on_final_day(seeded: Runner) -> None:
    ok(
        seeded,
        "weather station-add WS-01 --site SITE-01 --kind combined --interval-seconds 86400",
    )
    daily = report_payload(
        seeded,
        "weather",
        "weather daily --station WS-01"
        " --from 9999-12-31T00:00:00Z --to 9999-12-31T23:59:59Z",
        expect=1,  # no observations: partial
    )
    assert [bucket["period"] for bucket in daily["buckets"]] == ["9999-12-31"]
    assert daily["buckets"][0]["ends_at"] == MAX_STAMP
    monthly = report_payload(
        seeded,
        "weather",
        "weather monthly --station WS-01"
        " --from 9999-12-01T00:00:00Z --to 9999-12-31T23:59:59Z",
        expect=1,
    )
    assert [bucket["period"] for bucket in monthly["buckets"]] == ["9999-12"]
    assert monthly["buckets"][0]["ends_at"] == MAX_STAMP


def test_telemetry_summary_and_gaps_on_final_day(seeded: Runner) -> None:
    assert add_channel(seeded)[0] == 0  # 900-second interval
    status, payload, _ = seeded(
        "telemetry",
        "summary",
        "--channel",
        "CH-01",
        "--from",
        "9999-12-31T23:00:00Z",
        "--to",
        MAX_STAMP,
    )
    assert status == 1  # partial: no samples
    summary = payload["summary"]  # type: ignore[index]
    assert [bucket["starts_at"] for bucket in summary["buckets"]] == [
        "9999-12-31T23:00:00Z"
    ]
    status, payload, _ = seeded(
        "telemetry",
        "gaps",
        "--channel",
        "CH-01",
        "--from",
        "9999-12-31T23:45:00Z",
        "--to",
        MAX_STAMP,
    )
    assert status == 1
    gaps = payload["gaps"]  # type: ignore[index]
    assert gaps["missing_samples"] == 1
    assert gaps["gaps"] == [
        {
            "starts_at": "9999-12-31T23:45:00Z",
            "ends_at": "9999-12-31T24:00:00Z",
            "missing_samples": 1,
        }
    ]
