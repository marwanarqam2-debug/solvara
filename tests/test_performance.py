"""Performance ratio, yield, wind curve, baseline and summary."""

from __future__ import annotations

from solvara.performance_checks import expected_turbine_milli_w
from tests.conftest import Runner, add_generation_meter, add_second_site, err, ok, report_payload
from tests.test_weather import observe, station

WINDOW = "--from 2026-06-01T10:00:00Z --to 2026-06-01T12:00:00Z"


def seed_ratio(run: Runner) -> None:
    """500 kWp array, mean irradiance 900 W/m2, 720 kWh over two hours."""
    station(run)
    assert observe(run, "OBS-10", at="2026-06-01T10:00:00Z", **{"--irradiance-wm2": "800"})[0] == 0
    assert observe(run, "OBS-11", at="2026-06-01T11:00:00Z", **{"--irradiance-wm2": "1000"})[0] == 0
    add_generation_meter(run)
    ok(run, "reading add M-GEN-01 --at 2026-06-01T10:00:00Z --cumulative-kwh 0")
    ok(run, "reading add M-GEN-01 --at 2026-06-01T12:00:00Z --cumulative-kwh 720")


def test_performance_ratio_exact(seeded: Runner) -> None:
    seed_ratio(seeded)
    report = report_payload(seeded, "performance", f"performance ratio --site SITE-01 {WINDOW}")
    assert report["mean_irradiance_wm2_milli"] == 900_000
    assert report["reference_yield_hours_milli"] == 1800
    assert report["expected_wh"] == 900_000
    assert report["actual_wh"] == 720_000
    assert report["performance_ratio_bp"] == 8000
    assert report["performance_ratio"] == "80.00%"
    assert report["specific_yield_wh_per_kwp"] == 1440
    assert report["capacity_factor_bp"] == 7200
    assert report["partial"] is False and report["below_min_pr"] is False
    # Minimum-PR gate: 85% fails, exactly 80% passes.
    below = report_payload(
        seeded,
        "performance",
        f"performance ratio --site SITE-01 {WINDOW} --min-pr-percent 85",
        expect=1,
    )
    assert below["below_min_pr"] is True
    report_payload(
        seeded,
        "performance",
        f"performance ratio --site SITE-01 {WINDOW} --min-pr-percent 80",
        expect=0,
    )
    status, _, text = seeded(
        "performance",
        "ratio",
        "--site",
        "SITE-01",
        "--from",
        "2026-06-01T10:00:00Z",
        "--to",
        "2026-06-01T12:00:00Z",
        as_json=False,
    )
    assert status == 0 and "80.00%" in text


def test_ratio_pooling_estimated_and_suspect(seeded: Runner) -> None:
    seed_ratio(seeded)
    station(seeded, "WS-02", "pyranometer")
    assert (
        observe(
            seeded, "OBS2-10", "WS-02", at="2026-06-01T10:00:00Z", **{"--irradiance-wm2": "600"}
        )[0]
        == 0
    )
    assert (
        observe(
            seeded, "OBS2-11", "WS-02", at="2026-06-01T11:00:00Z", **{"--irradiance-wm2": "800"}
        )[0]
        == 0
    )
    pooled = report_payload(seeded, "performance", f"performance ratio --site SITE-01 {WINDOW}")
    assert pooled["stations"] == 2 and pooled["observations"] == 4
    assert pooled["mean_irradiance_wm2_milli"] == 800_000
    assert pooled["expected_wh"] == 800_000
    assert pooled["performance_ratio_bp"] == 9000
    named = report_payload(
        seeded, "performance", f"performance ratio --site SITE-01 {WINDOW} --station WS-01"
    )
    assert named["performance_ratio_bp"] == 8000
    # Suspect samples are excluded from the mean but make it partial.
    assert (
        observe(
            seeded,
            "OBS-S",
            at="2026-06-01T11:30:00Z",
            **{"--irradiance-wm2": "1500", "--quality": "suspect"},
        )[0]
        == 0
    )
    suspect = report_payload(
        seeded,
        "performance",
        f"performance ratio --site SITE-01 {WINDOW} --station WS-01",
        expect=1,
    )
    assert suspect["mean_irradiance_wm2_milli"] == 900_000
    assert suspect["suspect_observations"] == 1 and suspect["partial"] is True
    # Estimated weather is included and partial.
    assert (
        observe(
            seeded,
            "OBS-E",
            "WS-02",
            at="2026-06-01T11:30:00Z",
            **{"--irradiance-wm2": "800", "--quality": "estimated"},
        )[0]
        == 0
    )
    estimated = report_payload(
        seeded, "performance", f"performance ratio --site SITE-01 {WINDOW}", expect=1
    )
    assert estimated["estimated_observations"] == 1 and estimated["partial"] is True


def test_ratio_missing_data_and_errors(seeded: Runner) -> None:
    seed_ratio(seeded)
    empty = report_payload(
        seeded,
        "performance",
        "performance ratio --site SITE-01 --from 2026-06-02T10:00:00Z" " --to 2026-06-02T12:00:00Z",
        expect=1,
    )
    assert empty["expected_wh"] is None and empty["performance_ratio_bp"] is None
    assert empty["partial"] is True
    add_second_site(seeded)
    ok(seeded, "weather station-add WS-S2 --site SITE-02 --kind combined")
    assert (
        err(seeded, f"performance ratio --site SITE-01 {WINDOW} --station WS-S2")
        == "station_site_mismatch"
    )
    station(seeded, "WS-ANE", "anemometer")
    assert (
        err(seeded, f"performance ratio --site SITE-01 {WINDOW} --station WS-ANE")
        == "metric_not_measured"
    )
    # SITE-02 has no solar capacity: ratio/yield conflict, summary answers.
    assert err(seeded, f"performance ratio --site SITE-02 {WINDOW}") == "no_solar_capacity"
    assert err(seeded, f"performance yield --site SITE-02 {WINDOW}") == "no_solar_capacity"
    summary = report_payload(
        seeded, "performance", f"performance summary --site SITE-02 {WINDOW}", expect=1
    )
    assert summary["performance_ratio_bp"] is None and summary["partial"] is True


def test_specific_yield_per_asset(seeded: Runner) -> None:
    seed_ratio(seeded)
    ok(seeded, "asset add PV-02 --site SITE-01 --kind solar_array --name Array2 --rated-kw 250")
    ok(seeded, "asset status PV-02 installed")
    ok(seeded, "asset status PV-02 operating")
    report = report_payload(
        seeded, "performance", f"performance yield --site SITE-01 {WINDOW}", expect=1
    )
    assert report["rated_solar_w"] == 750_000
    assert report["generation_wh"] == 720_000
    assert report["specific_yield_wh_per_kwp"] == 960
    assert report["capacity_factor_bp"] == 4800
    first, second = report["assets"]
    assert first["asset"] == "PV-01"
    assert first["specific_yield_wh_per_kwp"] == 1440
    assert first["capacity_factor_bp"] == 7200 and first["partial"] is False
    assert second["asset"] == "PV-02" and second["partial"] is True  # unmetered
    status, _, text = seeded(
        "performance",
        "yield",
        "--site",
        "SITE-01",
        "--from",
        "2026-06-01T10:00:00Z",
        "--to",
        "2026-06-01T12:00:00Z",
        as_json=False,
    )
    assert status == 1 and "PV-02" in text


def test_power_curve_exact_values() -> None:
    rated = 1_000_000
    assert expected_turbine_milli_w(rated, 2_000) == 0
    assert expected_turbine_milli_w(rated, 3_000) == 0
    assert expected_turbine_milli_w(rated, 6_000) == 111_111_111
    assert expected_turbine_milli_w(rated, 9_000) == 412_698_413
    assert expected_turbine_milli_w(rated, 12_000) == 1_000_000_000
    assert expected_turbine_milli_w(rated, 20_000) == 1_000_000_000
    assert expected_turbine_milli_w(rated, 25_000) == 0


def seed_turbine(run: Runner) -> None:
    ok(run, "asset add WT-01 --site SITE-01 --kind wind_turbine --name Turbine --rated-kw 1000")
    ok(run, "asset status WT-01 installed")
    ok(run, "asset status WT-01 operating")
    station(run, "WS-W", "anemometer")
    for index, wind in enumerate(("2", "3", "6", "9", "12", "20", "25")):
        hour = 10 + index
        assert (
            observe(
                run,
                f"OBS-W{index}",
                "WS-W",
                at=f"2026-06-01T{hour}:00:00Z",
                **{"--wind-speed-ms": wind},
            )[0]
            == 0
        )
    add_generation_meter(run, "M-WT", "WT-01")
    ok(run, "reading add M-WT --at 2026-06-01T10:00:00Z --cumulative-kwh 0")
    ok(run, "reading add M-WT --at 2026-06-01T17:00:00Z --cumulative-kwh 2000")


def test_wind_curve_underperformance(seeded: Runner) -> None:
    seed_turbine(seeded)
    window = "--from 2026-06-01T10:00:00Z --to 2026-06-01T17:00:00Z"
    report = report_payload(
        seeded,
        "performance",
        f"performance wind-curve --asset WT-01 --station WS-W {window}",
        expect=1,
    )
    assert report["expected_wh"] == 2_523_810
    assert report["actual_wh"] == 2_000_000
    assert report["ratio_bp"] == 7925
    assert report["underperforming"] is True and report["partial"] is False
    assert [band["observations"] for band in report["bands"]] == [1, 1, 1, 1, 2, 1]
    assert report["bands"][4]["expected_wh"] == 2_000_000
    assert report["mean_wind_ms_milli"] == 11_000
    report_payload(
        seeded,
        "performance",
        f"performance wind-curve --asset WT-01 --station WS-W {window}" " --threshold-percent 70",
        expect=0,
    )
    status, _, text = seeded(
        "performance",
        "wind-curve",
        "--asset",
        "WT-01",
        "--station",
        "WS-W",
        "--from",
        "2026-06-01T10:00:00Z",
        "--to",
        "2026-06-01T17:00:00Z",
        as_json=False,
    )
    assert status == 1 and "underperforming True" in text
    # Error paths: wrong asset kind, wrong station kind, foreign station.
    assert (
        err(seeded, f"performance wind-curve --asset PV-01 --station WS-W {window}")
        == "asset_kind_mismatch"
    )
    station(seeded, "WS-PYR", "pyranometer")
    assert (
        err(seeded, f"performance wind-curve --asset WT-01 --station WS-PYR {window}")
        == "metric_not_measured"
    )
    add_second_site(seeded)
    ok(seeded, "weather station-add WS-S2 --site SITE-02 --kind anemometer")
    assert (
        err(seeded, f"performance wind-curve --asset WT-01 --station WS-S2 {window}")
        == "station_site_mismatch"
    )


def test_forecast_baseline_and_summary(seeded: Runner) -> None:
    seed_ratio(seeded)
    ok(
        seeded,
        "forecast add FC-01 --site SITE-01 --source model"
        " --issued-at 2026-05-31T00:00:00Z --valid-from 2026-06-01T10:00:00Z"
        " --valid-to 2026-06-01T12:00:00Z --expected-kwh 800",
    )
    baseline = report_payload(
        seeded, "performance", f"performance baseline --site SITE-01 {WINDOW}"
    )
    assert baseline["forecasts"] == 1
    assert baseline["expected_wh"] == 800_000
    assert baseline["actual_wh"] == 720_000
    assert baseline["ratio_bp"] == 9000 and baseline["partial"] is False
    below = report_payload(
        seeded,
        "performance",
        f"performance baseline --site SITE-01 {WINDOW} --min-ratio-percent 95",
        expect=1,
    )
    assert below["below_min_ratio"] is True
    empty = report_payload(
        seeded,
        "performance",
        "performance baseline --site SITE-01 --from 2026-06-02T10:00:00Z"
        " --to 2026-06-02T12:00:00Z",
        expect=1,
    )
    assert empty["forecasts"] == 0 and empty["ratio_bp"] is None
    summary = report_payload(seeded, "performance", f"performance summary --site SITE-01 {WINDOW}")
    assert summary["performance_ratio_bp"] == 8000
    assert summary["weather_completeness_bp"] == 10_000
    assert summary["below_threshold_stations"] == 0
    assert summary["forecast_ratio_bp"] == 9000
    assert summary["partial"] is False
    status, _, text = seeded(
        "performance",
        "summary",
        "--site",
        "SITE-01",
        "--from",
        "2026-06-01T10:00:00Z",
        "--to",
        "2026-06-01T12:00:00Z",
        as_json=False,
    )
    assert status == 0 and "weather_completeness_bp" in text
    status, _, text = seeded(
        "performance",
        "baseline",
        "--site",
        "SITE-01",
        "--from",
        "2026-06-01T10:00:00Z",
        "--to",
        "2026-06-01T12:00:00Z",
        as_json=False,
    )
    assert status == 0 and "90.00%" in text


def test_ratio_ignores_non_irradiance_and_wind_curve_empty(seeded: Runner) -> None:
    seed_ratio(seeded)
    assert observe(seeded, "OBS-T", at="2026-06-01T11:30:00Z", **{"--ambient-temp-c": "26"})[0] == 0
    report = report_payload(seeded, "performance", f"performance ratio --site SITE-01 {WINDOW}")
    assert report["observations"] == 2
    assert report["performance_ratio_bp"] == 8000
    seed_turbine(seeded)
    empty = report_payload(
        seeded,
        "performance",
        "performance wind-curve --asset WT-01 --station WS-W"
        " --from 2026-06-02T10:00:00Z --to 2026-06-02T17:00:00Z",
        expect=1,
    )
    assert empty["observations"] == 0 and empty["expected_wh"] == 0
    assert empty["ratio_bp"] is None and empty["underperforming"] is False
    assert empty["partial"] is True
