"""Weather aggregation arithmetic at the module seam.

The CLI-level daily bucket is covered in test_weather.py; these
tests pin the shared helpers and the monthly/clipped-window shapes
directly, including the suspect-exclusion and degree-day rules a
report reader relies on.
"""

from __future__ import annotations

from solvara import weather_agg
from solvara.store import Row
from tests.conftest import Runner, ok, report_payload


def _row(quality: str, irradiance: int, ambient: int, **over: int | None) -> Row:
    row: Row = {
        "quality": quality,
        "irradiance_wm2_milli": irradiance,
        "wind_speed_ms_milli": 5000,
        "ambient_temp_c_milli": ambient,
        "module_temp_c_milli": 30_000,
        "rainfall_mm_milli": 0,
    }
    row.update(over)
    return row


def test_expected_slots_floors_but_never_zero() -> None:
    assert weather_agg.expected_slots(3600, 86_400) == 24
    assert weather_agg.expected_slots(3600, 5400) == 1
    assert weather_agg.expected_slots(3600, 60) == 1


def test_metric_values_skip_nulls_and_quality_counts_cover_all() -> None:
    rows = [
        _row("actual", 100, 20_000),
        _row("estimated", 0, 18_000, irradiance_wm2_milli=None),
        _row("suspect", 999, 40_000),
    ]
    assert weather_agg.metric_values(rows, "irradiance_wm2_milli") == [100, 999]
    assert weather_agg.quality_counts(rows) == {
        "actual": 1,
        "estimated": 1,
        "suspect": 1,
    }
    assert weather_agg.quality_counts([]) == {
        "actual": 0,
        "estimated": 0,
        "suspect": 0,
    }


def test_summarize_excludes_suspects_from_metrics_not_counts() -> None:
    rows = [
        _row("actual", 500_000, 20_000, rainfall_mm_milli=100),
        _row(
            "actual",
            300_000,
            16_000,
            wind_speed_ms_milli=7000,
            module_temp_c_milli=28_000,
        ),
        _row(
            "estimated",
            100_000,
            18_000,
            wind_speed_ms_milli=6000,
            module_temp_c_milli=25_000,
            rainfall_mm_milli=200,
        ),
        # A suspect spike must not move any metric aggregate.
        _row(
            "suspect",
            999_000,
            40_000,
            wind_speed_ms_milli=99_000,
            module_temp_c_milli=99_000,
            rainfall_mm_milli=999,
        ),
    ]
    summary = weather_agg._summarize(rows, 3600, 4)
    assert summary["observations"] == 4
    assert summary["completeness_bp"] == 10_000
    assert summary["suspect_observations"] == 1
    assert summary["mean_irradiance_wm2_milli"] == 300_000
    assert summary["daylight_observations"] == 3
    assert summary["daylight_hours_milli"] == 3000
    assert summary["irradiation_wh_m2_milli"] == 900_000
    assert (summary["wind_mean_ms_milli"], summary["wind_max_ms_milli"]) == (6000, 7000)
    assert summary["ambient_mean_c_milli"] == 18_000
    assert (summary["ambient_min_c_milli"], summary["ambient_max_c_milli"]) == (
        16_000,
        20_000,
    )
    assert summary["module_mean_c_milli"] == 27_667
    assert summary["rainfall_total_mm_milli"] == 300
    # One hour 2 degC below and one hour 2 degC above the 18 degC
    # base: 2000 milli-degrees * 3600s / 86400s = 83 milli-degree-days.
    assert summary["heating_degree_days_milli"] == 83
    assert summary["cooling_degree_days_milli"] == 83
    assert summary["partial"] is True


def test_summarize_empty_bucket_is_partial_with_null_means() -> None:
    summary = weather_agg._summarize([], 3600, 24)
    assert summary["observations"] == 0
    assert summary["completeness_bp"] == 0
    assert summary["mean_irradiance_wm2_milli"] is None
    assert summary["wind_max_ms_milli"] is None
    assert summary["ambient_min_c_milli"] is None
    assert summary["rainfall_total_mm_milli"] == 0
    assert summary["partial"] is True


def test_monthly_bucket_clips_to_window_and_counts_expected(seeded: Runner) -> None:
    ok(
        seeded,
        "weather station-add WS-01 --site SITE-01 --kind combined" " --interval-seconds 86400",
    )
    for code, at, irradiance in (
        ("OBS-01", "2026-01-15T12:00:00Z", "400"),
        ("OBS-02", "2026-01-16T12:00:00Z", "600"),
        ("OBS-03", "2026-02-01T12:00:00Z", "900"),
    ):
        status, _, _ = seeded(
            "weather",
            "observe",
            code,
            "--station",
            "WS-01",
            "--at",
            at,
            "--irradiance-wm2",
            irradiance,
            "--ambient-temp-c",
            "20",
        )
        assert status == 0
    report = report_payload(
        seeded,
        "weather",
        "weather monthly --station WS-01" " --from 2026-01-15T00:00:00Z --to 2026-02-15T00:00:00Z",
        expect=1,  # far from complete at a daily interval
    )
    january, february = report["buckets"]
    # The January bucket is clipped to the window start, not the
    # calendar month start, and expects one slot per clipped day.
    assert january["period"] == "2026-01"
    assert january["starts_at"] == "2026-01-15T00:00:00Z"
    assert january["ends_at"] == "2026-02-01T00:00:00Z"
    assert (january["observations"], january["expected_observations"]) == (2, 17)
    assert january["mean_irradiance_wm2_milli"] == 500_000
    assert february["period"] == "2026-02"
    assert (february["observations"], february["expected_observations"]) == (1, 14)
    assert february["mean_irradiance_wm2_milli"] == 900_000
