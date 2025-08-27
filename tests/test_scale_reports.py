"""Report aggregation at feed scale: telemetry, weather, performance.

Register tests aggregate a handful of samples; operators aggregate
a month of them. These suites bulk-load a month of quarter-hour
telemetry and a month of hourly weather, then prove the summary,
gap, quality, daily/monthly weather and performance-ratio reports
stay exact -- bucket counts, means, completeness and conservation
between bucket sums and report totals -- and complete quickly.
Timing bounds are generous regression guards, not benchmarks.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tests.conftest import Runner, add_generation_meter, ok

JUNE = datetime(2026, 6, 1, tzinfo=timezone.utc)
DAYS = 30


def stamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def bulk(run: Runner, kind: str, path: Path) -> tuple[dict, float]:  # type: ignore[type-arg]
    started = time.perf_counter()
    status, payload, _ = run("bulk-import", kind, str(path))
    elapsed = time.perf_counter() - started
    assert status == 0, payload
    return payload["bulk_import"], elapsed  # type: ignore[index,return-value]


def report(run: Runner, *argv: str) -> tuple[dict, float]:  # type: ignore[type-arg]
    started = time.perf_counter()
    status, payload, _ = run(*argv)
    elapsed = time.perf_counter() - started
    assert status == 0, (argv, payload)
    return payload, elapsed  # type: ignore[return-value]


def seed_telemetry_month(run: Runner, tmp_path: Path) -> tuple[dict, float]:  # type: ignore[type-arg]
    ok(run, "channel add CH-01 --asset PV-01 --kind power --interval-seconds 900")
    lines = ["channel,at,value"]
    slots = DAYS * 96
    for slot in range(slots):
        at = stamp(JUNE + timedelta(minutes=15 * slot))
        # A repeating 100/110/120/130 kW pattern: mean exactly 115.
        lines.append(f"CH-01,{at},{100 + (slot % 4) * 10}")
    path = tmp_path / "samples.csv"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return bulk(run, "samples", path)


def test_telemetry_month_summary_buckets_conserve(
    seeded: Runner, tmp_path: Path
) -> None:
    result, elapsed = seed_telemetry_month(seeded, tmp_path)
    assert result["imported"] == DAYS * 96 and result["failed"] == 0
    assert elapsed < 30.0
    payload, elapsed = report(
        seeded,
        "telemetry",
        "summary",
        "--channel",
        "CH-01",
        "--from",
        stamp(JUNE),
        "--to",
        stamp(JUNE + timedelta(days=DAYS)),
        "--bucket",
        "day",
    )
    assert elapsed < 10.0
    summary = payload["summary"]
    assert summary["samples"] == DAYS * 96
    assert summary["expected_samples"] == DAYS * 96
    assert summary["completeness_bp"] == 10_000
    assert len(summary["buckets"]) == DAYS
    assert all(bucket["samples"] == 96 for bucket in summary["buckets"])
    assert all(bucket["average_milli"] == 115_000 for bucket in summary["buckets"])
    assert sum(bucket["samples"] for bucket in summary["buckets"]) == summary["samples"]
    # Mean 115 kW over 720 hours integrates to 82,800 kWh.
    assert summary["estimated_energy_wh"] == 115 * DAYS * 24 * 1000


def test_telemetry_month_gaps_and_quality_clean(
    seeded: Runner, tmp_path: Path
) -> None:
    seed_telemetry_month(seeded, tmp_path)
    window = (
        "--channel",
        "CH-01",
        "--from",
        stamp(JUNE),
        "--to",
        stamp(JUNE + timedelta(days=DAYS)),
    )
    payload, elapsed = report(seeded, "telemetry", "gaps", *window)
    assert elapsed < 10.0
    assert payload["gaps"]["missing_samples"] == 0
    assert payload["gaps"]["completeness_bp"] == 10_000
    assert payload["gaps"]["gaps"] == []
    payload, elapsed = report(seeded, "telemetry", "quality", *window)
    assert elapsed < 10.0
    quality = payload["quality"]
    assert quality["samples"] == DAYS * 96
    # The repeating pattern is neither stuck nor spiking.
    assert quality["stuck_runs"] == []
    assert quality["spikes"] == []


def seed_weather_month(run: Runner, tmp_path: Path) -> tuple[dict, float]:  # type: ignore[type-arg]
    ok(
        run,
        "weather station-add WS-01 --site SITE-01 --kind combined"
        " --interval-seconds 3600",
    )
    lines = ["code,station,at,irradiance_wm2,ambient_temp_c,rainfall_mm"]
    for hour in range(DAYS * 24):
        at = stamp(JUNE + timedelta(hours=hour))
        lines.append(f"OBS-{hour:04d},WS-01,{at},500,20,0")
    path = tmp_path / "weather.csv"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return bulk(run, "weather", path)


def test_weather_month_daily_and_monthly_aggregates(
    seeded: Runner, tmp_path: Path
) -> None:
    result, elapsed = seed_weather_month(seeded, tmp_path)
    assert result["imported"] == DAYS * 24 and result["failed"] == 0
    assert elapsed < 30.0
    window = (
        "--station",
        "WS-01",
        "--from",
        stamp(JUNE),
        "--to",
        stamp(JUNE + timedelta(days=DAYS)),
    )
    payload, elapsed = report(seeded, "weather", "daily", *window)
    assert elapsed < 10.0
    daily = payload["weather"]
    assert len(daily["buckets"]) == DAYS
    assert all(bucket["observations"] == 24 for bucket in daily["buckets"])
    assert all(bucket["completeness_bp"] == 10_000 for bucket in daily["buckets"])
    assert all(
        bucket["mean_irradiance_wm2_milli"] == 500_000 for bucket in daily["buckets"]
    )
    assert daily["totals"]["observations"] == DAYS * 24
    assert daily["totals"]["mean_irradiance_wm2_milli"] == 500_000
    payload, elapsed = report(seeded, "weather", "monthly", *window)
    assert elapsed < 10.0
    (june,) = payload["weather"]["buckets"]
    assert june["period"] == "2026-06"
    assert (june["observations"], june["expected_observations"]) == (720, 720)
    assert june["completeness_bp"] == 10_000
    # A full month of 20 C days: no heating, 2 degree-days of
    # cooling per day against the 18 C base.
    assert june["heating_degree_days_milli"] == 0
    assert june["cooling_degree_days_milli"] == DAYS * 2000


def test_performance_ratio_over_weather_month(
    seeded: Runner, tmp_path: Path
) -> None:
    seed_weather_month(seeded, tmp_path)
    add_generation_meter(seeded)
    # 500 kWp at a steady 500 W/m2 for 720 h expects 180,000 kWh;
    # the meter records 144,000 kWh, a performance ratio of 80%.
    ok(seeded, f"reading add M-GEN-01 --at {stamp(JUNE)} --cumulative-kwh 0")
    ok(
        seeded,
        f"reading add M-GEN-01 --at {stamp(JUNE + timedelta(days=DAYS))}"
        " --cumulative-kwh 144000",
    )
    payload, elapsed = report(
        seeded,
        "performance",
        "ratio",
        "--site",
        "SITE-01",
        "--from",
        stamp(JUNE),
        "--to",
        stamp(JUNE + timedelta(days=DAYS)),
    )
    assert elapsed < 10.0
    ratio = payload["performance"]
    assert ratio["observations"] == DAYS * 24
    assert ratio["mean_irradiance_wm2_milli"] == 500_000
    assert ratio["expected_wh"] == 180_000_000
    assert ratio["actual_wh"] == 144_000_000
    assert ratio["performance_ratio_bp"] == 8000
    assert ratio["partial"] is False
