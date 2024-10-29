"""Weather-impact report: site-days, weather bands, peer underperformance.

Every scenario is built through the CLI entry point. The default
fixture is a 100 kW solar array with a generation meter and a combined
station declaring a daily sample interval, so one actual observation
and one midnight-to-midnight meter interval make a clean assessable
day: 480 kWh is exactly a 2000 bp capacity factor.
"""

from __future__ import annotations

from datetime import date, timedelta
from fractions import Fraction

import pytest

from tests.conftest import Runner, assert_cli_surface, err, err_status, ok, report_payload

START = date(2026, 6, 1)


def day(offset: int) -> str:
    return (START + timedelta(days=offset)).isoformat()


def make_site(
    run: Runner,
    code: str = "SITE-01",
    *,
    kind: str = "solar",
    asset_kind: str = "solar_array",
    rated_kw: str = "100",
    station_kind: str | None = "combined",
    interval: str = "86400",
    meter: bool = True,
    multiplier: str | None = None,
) -> dict[str, str]:
    """One site, one operating asset, optional meter and station."""
    suffix = code.removeprefix("SITE-")
    asset, meter_code, station = f"ASSET-{suffix}", f"M-{suffix}", f"WS-{suffix}"
    ok(run, f"site add {code} --name Site{suffix} --kind {kind} --grid-limit-kw 1000")
    extra = " --capacity-kwh 1000" if asset_kind == "battery" else ""
    ok(
        run,
        f"asset add {asset} --site {code} --kind {asset_kind} --name Asset{suffix}"
        f" --rated-kw {rated_kw}{extra}",
    )
    ok(run, f"asset status {asset} installed")
    ok(run, f"asset status {asset} operating")
    if meter:
        mult = f" --multiplier {multiplier}" if multiplier else ""
        ok(run, f"meter add {meter_code} --site {code} --kind generation --asset {asset}{mult}")
    if station_kind is not None:
        ok(
            run,
            f"weather station-add {station} --site {code} --kind {station_kind}"
            f" --interval-seconds {interval}",
        )
    return {"site": code, "asset": asset, "meter": meter_code, "station": station}


def observe(
    run: Runner,
    station: str,
    offset: int,
    *,
    code: str | None = None,
    at: str | None = None,
    irradiance: str | None = "400",
    wind: str | None = "5",
    temp: str | None = "20",
    module: str | None = None,
    quality: str = "actual",
) -> None:
    argv = [
        "weather",
        "observe",
        code or f"OBS-{station}-{offset}",
        "--station",
        station,
        "--at",
        at or f"{day(offset)}T12:00:00Z",
        "--quality",
        quality,
    ]
    for flag, value in (
        ("--irradiance-wm2", irradiance),
        ("--wind-speed-ms", wind),
        ("--ambient-temp-c", temp),
        ("--module-temp-c", module),
    ):
        if value is not None:
            argv += [flag, value]
    status, payload, _ = run(*argv)
    assert status == 0, payload


def readings(
    run: Runner,
    meter: str,
    points: list[tuple[int, str]],
    *,
    quality: str = "actual",
) -> None:
    """Cumulative kWh readings at midnight of each offset day."""
    for offset, cumulative in points:
        status, payload, _ = run(
            "reading",
            "add",
            meter,
            "--at",
            f"{day(offset)}T00:00:00Z",
            "--cumulative-kwh",
            cumulative,
            "--quality",
            quality,
        )
        assert status == 0, payload


def solar_days(
    run: Runner,
    specs: list[tuple[str, int]],
    *,
    site: dict[str, str] | None = None,
    wind: str = "5",
    temp: str = "20",
) -> dict[str, str]:
    """Clean solar days from (irradiance, generation kWh) pairs."""
    site = site or make_site(run)
    cumulative = 0
    points = [(0, "0")]
    for offset, (irradiance, generation) in enumerate(specs):
        observe(run, site["station"], offset, irradiance=irradiance, wind=wind, temp=temp)
        cumulative += generation
        points.append((offset + 1, str(cumulative)))
    readings(run, site["meter"], points)
    return site


def impact(run: Runner, start: int, end: int, *extra: str, expect: int = 0) -> dict:  # type: ignore[type-arg]
    return report_payload(
        run,
        "weather_impact",
        f"weather impact --from {day(start)} --to {day(end)}"
        + (" " + " ".join(extra) if extra else ""),
        expect=expect,
    )


def band(report: dict, covariate: str, label: str) -> dict:  # type: ignore[type-arg]
    return next(b for b in report["bands"] if b["covariate"] == covariate and b["band"] == label)


def covariate(report: dict, name: str) -> dict:  # type: ignore[type-arg]
    return next(c for c in report["covariates"] if c["covariate"] == name)


def test_cli_surface_is_a_documented_read() -> None:
    assert_cli_surface(set(), {"weather impact"})


def test_clean_single_day_exact_payload(run: Runner) -> None:
    solar_days(run, [("400", 480)])
    report = impact(run, 0, 0)
    assert report["from_date"] == "2026-06-01"
    assert report["to_date"] == "2026-06-01"
    assert report["from"] == "2026-06-01T00:00:00Z"
    assert report["to"] == "2026-06-02T00:00:00Z"
    assert report["period_days"] == 1
    assert report["site"] is None
    assert report["min_band_ratio_bp"] == 8000
    assert report["worst_days_limit"] == 5
    assert report["partial"] is False
    assert report["attention_required"] is False
    assert report["underperforming"] == []
    assert report["worst_days"] == []
    (entry,) = report["site_days"]
    assert entry["site"] == "SITE-01"
    assert entry["site_kind"] == "solar"
    assert entry["date"] == "2026-06-01"
    assert entry["primary_covariate"] == "irradiance"
    assert entry["band"] == "300-500"
    assert entry["metered_rated_w"] == 100_000
    assert entry["solar_metered_w"] == 100_000
    assert entry["wind_metered_w"] == 0
    assert entry["unmetered_w"] == 0
    assert entry["generation_wh"] == 480_000
    assert entry["capacity_factor_bp"] == 2000
    assert entry["intervals"] == 1
    assert entry["spanning_intervals"] == 0
    assert entry["generation_coverage_bp"] == 10_000
    assert entry["observations"] == 1
    assert entry["expected_observations"] == 1
    assert entry["weather_completeness_bp"] == 10_000
    assert entry["estimated_observations"] == 0
    assert entry["suspect_observations"] == 0
    assert entry["mean_irradiance_milli"] == 400_000
    assert entry["mean_wind_speed_milli"] == 5_000
    assert entry["mean_ambient_temp_milli"] == 20_000
    assert entry["mean_module_temp_milli"] is None
    assert entry["wind_max_ms_milli"] == 5_000
    assert entry["partial_reasons"] == []
    assert entry["partial"] is False
    assert entry["assessable"] is True
    assert entry["peer_days"] == 0
    assert entry["expected_capacity_factor_bp"] is None
    assert entry["band_ratio_bp"] is None
    assert entry["underperforming"] is False
    rollup = report["rollup"]
    assert rollup["sites"] == 1
    assert rollup["site_days"] == 1
    assert rollup["assessable_days"] == 1
    assert rollup["partial_days"] == 0
    assert rollup["underperforming_days"] == 0
    assert rollup["judged_days"] == 0
    assert rollup["generation_wh"] == 480_000
    assert rollup["assessable_generation_wh"] == 480_000
    assert rollup["metered_rated_w_days"] == 100_000
    assert rollup["capacity_factor_bp"] == 2000
    assert rollup["mean_capacity_factor_bp"] == 2000
    assert rollup["observations"] == 1
    assert rollup["intervals"] == 1
    assert rollup["spanning_intervals"] == 0
    (site_row,) = report["by_site"]
    assert site_row["site"] == "SITE-01"
    assert site_row["days"] == 1
    assert site_row["assessable_days"] == 1
    assert site_row["capacity_factor_bp"] == 2000
    assert site_row["mean_irradiance_milli"] == 400_000
    assert site_row["partial"] is False
    assert len(report["bands"]) == 17  # 5 irradiance + 6 wind + 6 temperature
    assert band(report, "irradiance", "300-500")["capacity_factor_bp"] == 2000
    assert band(report, "wind_speed", "3-6")["site_days"] == 1
    assert band(report, "ambient_temp", "20-30")["generation_wh"] == 480_000
    assert band(report, "irradiance", "<100")["site_days"] == 0
    assert band(report, "irradiance", "<100")["capacity_factor_bp"] is None
    for name in ("irradiance", "wind_speed", "ambient_temp"):
        assert covariate(report, name)["assessable_days"] == 1
        assert covariate(report, name)["correlation_bp"] is None


def test_text_rendering_names_bands_and_sites(run: Runner) -> None:
    solar_days(run, [("400", 480), ("400", 240), ("400", 480), ("400", 480), ("400", 480)])
    status, _, text = run("weather", "impact", "--from", day(0), "--to", day(4), as_json=False)
    assert status == 1  # the 240 kWh day underperforms its peers
    assert "weather impact 2026-06-01..2026-06-05" in text
    assert "5/5 assessable site-days" in text
    assert "1 underperforming" in text
    assert "SITE-01" in text
    assert "irradiance" in text
    assert "300-500" in text
    assert "wind_speed" in text
    assert "ambient_temp" in text


def test_underperformance_against_leave_one_out_peer_median(run: Runner) -> None:
    solar_days(run, [("400", 480)] * 4 + [("450", 240)])
    report = impact(run, 0, 4, expect=1)
    assert report["partial"] is False
    assert report["attention_required"] is True
    assert report["rollup"]["underperforming_days"] == 1
    assert report["rollup"]["judged_days"] == 5
    (flagged,) = report["underperforming"]
    assert flagged["date"] == day(4)
    assert flagged["capacity_factor_bp"] == 1000
    assert flagged["expected_capacity_factor_bp"] == 2000
    assert flagged["band_ratio_bp"] == 5000
    assert flagged["peer_days"] == 4
    assert flagged["underperforming"] is True
    for entry in report["site_days"][:4]:
        # Peers of a normal day are three 2000s and the 1000: median 2000.
        assert entry["expected_capacity_factor_bp"] == 2000
        assert entry["band_ratio_bp"] == 10_000
        assert entry["underperforming"] is False
    assert report["worst_days"][0]["date"] == day(4)
    assert report["worst_days"][0]["rank"] == 1
    assert len(report["worst_days"]) == 5
    assert report["by_site"][0]["underperforming_days"] == 1


@pytest.mark.parametrize(
    ("percent", "expect", "flagged"),
    [
        ("40", 0, 0),
        ("49.99", 0, 0),
        ("50", 0, 0),  # exactly at the threshold passes
        ("50.01", 1, 1),
        ("80", 1, 1),
        ("100", 1, 1),
    ],
)
def test_min_band_ratio_threshold_is_strict(
    run: Runner, percent: str, expect: int, flagged: int
) -> None:
    solar_days(run, [("400", 480)] * 4 + [("400", 240)])
    report = impact(run, 0, 4, "--min-band-ratio-percent", percent, expect=expect)
    assert report["rollup"]["underperforming_days"] == flagged
    assert report["min_band_ratio_bp"] == int(Fraction(percent) * 100)


def test_fewer_than_three_peers_cannot_judge(run: Runner) -> None:
    solar_days(run, [("400", 480), ("400", 480), ("400", 48)])
    report = impact(run, 0, 2)
    low = report["site_days"][2]
    assert low["capacity_factor_bp"] == 200
    assert low["peer_days"] == 2
    assert low["expected_capacity_factor_bp"] is None
    assert low["band_ratio_bp"] is None
    assert low["underperforming"] is False
    assert report["rollup"]["judged_days"] == 0
    assert report["worst_days"] == []


def test_exactly_three_peers_can_judge(run: Runner) -> None:
    solar_days(run, [("400", 480)] * 3 + [("400", 240)])
    report = impact(run, 0, 3, expect=1)
    low = report["site_days"][3]
    assert low["peer_days"] == 3
    assert low["expected_capacity_factor_bp"] == 2000
    assert low["underperforming"] is True


def test_zero_peer_median_cannot_judge(run: Runner) -> None:
    solar_days(run, [("400", 0)] * 5)
    report = impact(run, 0, 4)
    for entry in report["site_days"]:
        assert entry["generation_wh"] == 0
        assert entry["capacity_factor_bp"] == 0
        assert entry["expected_capacity_factor_bp"] == 0
        assert entry["band_ratio_bp"] is None
        assert entry["underperforming"] is False
        assert entry["assessable"] is True
    assert report["rollup"]["capacity_factor_bp"] == 0


def test_even_peer_median_rounds_half_up(run: Runner) -> None:
    # Peer capacity factors 1000, 1001, 2000, 2000 bp: median 1500.5 -> 1501.
    # 1001 bp of the 2400 kWh nameplate-day is 240.24 kWh, hence the
    # fractional cumulative readings.
    site = make_site(run)
    for offset in range(5):
        observe(run, site["station"], offset)
    readings(
        run,
        site["meter"],
        [(0, "0"), (1, "240"), (2, "480.24"), (3, "960.24"), (4, "1440.24"), (5, "1560.24")],
    )
    report = impact(run, 0, 4, expect=1)
    low = report["site_days"][4]
    assert low["capacity_factor_bp"] == 500
    assert low["expected_capacity_factor_bp"] == 1501
    assert low["underperforming"] is True


def test_peers_come_from_other_sites_too(run: Runner) -> None:
    first = make_site(run, "SITE-01")
    solar_days(run, [("400", 480)] * 4, site=first)
    second = make_site(run, "SITE-02")
    solar_days(run, [("400", 240)], site=second)
    report = impact(run, 0, 3, expect=1)
    flagged = report["underperforming"]
    assert [(f["site"], f["date"]) for f in flagged] == [("SITE-02", day(0))]
    assert flagged[0]["peer_days"] == 4
    # Restricting to the weak site alone leaves it unjudged but clean.
    alone = impact(run, 0, 0, "--site", "SITE-02")
    assert alone["site"] == "SITE-02"
    assert alone["rollup"]["sites"] == 1
    assert alone["site_days"][0]["peer_days"] == 0
    assert alone["underperforming"] == []


def test_partial_day_is_neither_flagged_nor_a_peer(run: Runner) -> None:
    site = make_site(run)
    cumulative = 0
    points = [(0, "0")]
    specs = [("400", 480, "actual")] * 4 + [("400", 48, "estimated"), ("400", 240, "actual")]
    for offset, (irradiance, generation, quality) in enumerate(specs):
        observe(run, site["station"], offset, irradiance=irradiance, quality=quality)
        cumulative += generation
        points.append((offset + 1, str(cumulative)))
    readings(run, site["meter"], points)
    report = impact(run, 0, 5, expect=1)
    partial_day, low = report["site_days"][4], report["site_days"][5]
    assert partial_day["partial_reasons"] == ["estimated_observations"]
    assert partial_day["assessable"] is False
    assert partial_day["underperforming"] is False
    assert partial_day["peer_days"] == 0
    # The clean low day is judged only against the four clean peers.
    assert low["peer_days"] == 4
    assert low["expected_capacity_factor_bp"] == 2000
    assert low["underperforming"] is True
    assert report["rollup"]["assessable_days"] == 5
    assert report["rollup"]["partial_days"] == 1
    band_row = band(report, "irradiance", "300-500")
    assert band_row["site_days"] == 6
    assert band_row["assessable_days"] == 5
    assert band_row["partial_days"] == 1
    assert band_row["median_assessable_capacity_factor_bp"] == 2000


def test_worst_days_limit_and_order(run: Runner) -> None:
    specs = [("400", 480)] * 6 + [("400", 360), ("400", 240), ("400", 120)]
    solar_days(run, specs)
    report = impact(run, 0, 8, "--worst-days", "2", expect=1)
    assert [w["date"] for w in report["worst_days"]] == [day(8), day(7)]
    assert [w["rank"] for w in report["worst_days"]] == [1, 2]
    assert report["worst_days_limit"] == 2
    assert report["rollup"]["judged_days"] == 9
    full = impact(run, 0, 8, "--worst-days", "366", expect=1)
    assert len(full["worst_days"]) == 9
    ratios = [w["band_ratio_bp"] for w in full["worst_days"]]
    assert ratios == sorted(ratios)


def test_irradiance_bands_carry_observed_capacity_factor(run: Runner) -> None:
    solar_days(
        run,
        [("50", 120), ("200", 240), ("400", 480), ("600", 720), ("800", 960), ("450", 240)],
    )
    report = impact(run, 0, 5)
    expected = {
        "<100": (1, 120_000, 500, 50_000),
        "100-300": (1, 240_000, 1000, 200_000),
        "300-500": (2, 720_000, 1500, 425_000),
        "500-700": (1, 720_000, 3000, 600_000),
        ">=700": (1, 960_000, 4000, 800_000),
    }
    for label, (days_count, generation, cf, mean) in expected.items():
        row = band(report, "irradiance", label)
        assert row["unit"] == "W/m2"
        assert row["site_days"] == days_count
        assert row["assessable_days"] == days_count
        assert row["partial_days"] == 0
        assert row["sites"] == 1
        assert row["generation_wh"] == generation
        assert row["mean_generation_wh"] == generation // days_count
        assert row["metered_rated_w_days"] == 100_000 * days_count
        assert row["capacity_factor_bp"] == cf
        assert row["mean_covariate_milli"] == mean
    # Band capacity factor is energy-weighted, the median is per-day:
    # 300-500 holds 2000 and 1000 bp days, median 1500 either way here,
    # so check the two fields are both present and consistent.
    assert band(report, "irradiance", "300-500")["median_assessable_capacity_factor_bp"] == 1500


@pytest.mark.parametrize(
    ("irradiance", "label"),
    [
        ("0", "<100"),
        ("99.999", "<100"),
        ("100", "100-300"),
        ("299.999", "100-300"),
        ("300", "300-500"),
        ("499.999", "300-500"),
        ("500", "500-700"),
        ("699.999", "500-700"),
        ("700", ">=700"),
        ("1500", ">=700"),
    ],
)
def test_irradiance_band_boundaries(run: Runner, irradiance: str, label: str) -> None:
    solar_days(run, [(irradiance, 480)])
    report = impact(run, 0, 0)
    assert report["site_days"][0]["band"] == label
    assert band(report, "irradiance", label)["site_days"] == 1


@pytest.mark.parametrize(
    ("wind", "label"),
    [
        ("0", "<3"),
        ("2.999", "<3"),
        ("3", "3-6"),
        ("5.999", "3-6"),
        ("6", "6-9"),
        ("9", "9-12"),
        ("11.999", "9-12"),
        ("12", "12-25"),
        ("24.999", "12-25"),
        ("25", ">=25"),
        ("75", ">=25"),
    ],
)
def test_wind_band_boundaries(run: Runner, wind: str, label: str) -> None:
    solar_days(run, [("400", 480)], wind=wind)
    report = impact(run, 0, 0)
    assert band(report, "wind_speed", label)["site_days"] == 1
    assert band(report, "wind_speed", label)["unit"] == "m/s"
    assert report["site_days"][0]["mean_wind_speed_milli"] == int(Fraction(wind) * 1000)


@pytest.mark.parametrize(
    ("temp", "label"),
    [
        ("-60", "<-10"),
        ("-10.001", "<-10"),
        ("-10", "-10-0"),
        ("-0.001", "-10-0"),
        ("0", "0-10"),
        ("9.999", "0-10"),
        ("10", "10-20"),
        ("20", "20-30"),
        ("29.999", "20-30"),
        ("30", ">=30"),
        ("60", ">=30"),
    ],
)
def test_temperature_band_boundaries(run: Runner, temp: str, label: str) -> None:
    solar_days(run, [("400", 480)], temp=temp)
    report = impact(run, 0, 0)
    assert band(report, "ambient_temp", label)["site_days"] == 1
    assert band(report, "ambient_temp", label)["unit"] == "degC"
    assert report["site_days"][0]["mean_ambient_temp_milli"] == int(Fraction(temp) * 1000)


def test_correlations_are_exact_for_linear_days(run: Runner) -> None:
    site = make_site(run)
    cumulative = 0
    points = [(0, "0")]
    # Irradiance up, temperature down, wind constant; CF tracks irradiance.
    specs = [(100, 120, "30"), (200, 240, "25"), (300, 360, "20"), (400, 480, "15")]
    for offset, (irradiance, generation, temp) in enumerate(specs):
        observe(
            run,
            site["station"],
            offset,
            irradiance=str(irradiance),
            wind="5",
            temp=temp,
        )
        cumulative += generation
        points.append((offset + 1, str(cumulative)))
    readings(run, site["meter"], points)
    report = impact(run, 0, 3)
    assert covariate(report, "irradiance")["correlation_bp"] == 10_000
    assert covariate(report, "ambient_temp")["correlation_bp"] == -10_000
    # Constant wind has no variance: correlation is undefined, not zero.
    assert covariate(report, "wind_speed")["correlation_bp"] is None
    assert covariate(report, "wind_speed")["assessable_days"] == 4


def test_correlation_needs_three_days_and_variance(run: Runner) -> None:
    solar_days(run, [("100", 120), ("400", 480)])
    report = impact(run, 0, 1)
    assert covariate(report, "irradiance")["correlation_bp"] is None
    assert covariate(report, "irradiance")["assessable_days"] == 2


def test_wind_site_primary_covariate_is_wind(run: Runner) -> None:
    site = make_site(
        run,
        kind="wind",
        asset_kind="wind_turbine",
        station_kind="anemometer",
    )
    cumulative = 0
    points = [(0, "0")]
    for offset, (wind, generation) in enumerate(
        [("4", 480), ("4.5", 480), ("5", 480), ("5.5", 480), ("4.2", 120)]
    ):
        observe(run, site["station"], offset, irradiance=None, wind=wind, temp="10")
        cumulative += generation
        points.append((offset + 1, str(cumulative)))
    readings(run, site["meter"], points)
    report = impact(run, 0, 4, expect=1)
    for entry in report["site_days"]:
        assert entry["primary_covariate"] == "wind_speed"
        assert entry["band"] == "3-6"
        assert entry["mean_irradiance_milli"] is None
        assert entry["wind_metered_w"] == 100_000
        assert entry["solar_metered_w"] == 0
        assert entry["assessable"] is True
    (flagged,) = report["underperforming"]
    assert flagged["date"] == day(4)
    assert flagged["capacity_factor_bp"] == 500
    assert flagged["band_ratio_bp"] == 2500
    assert band(report, "wind_speed", "3-6")["site_days"] == 5
    assert band(report, "irradiance", "300-500")["site_days"] == 0
    assert covariate(report, "irradiance")["assessable_days"] == 0
    assert covariate(report, "irradiance")["correlation_bp"] is None


def test_hybrid_primary_follows_dominant_metered_capacity(run: Runner) -> None:
    solar_heavy = make_site(run, "SITE-01", kind="hybrid", rated_kw="300")
    ok(run, "asset add WT-01 --site SITE-01 --kind wind_turbine --name Turbine --rated-kw 100")
    ok(run, "asset status WT-01 installed")
    ok(run, "asset status WT-01 operating")
    ok(run, "meter add M-WT-01 --site SITE-01 --kind generation --asset WT-01")
    wind_heavy = make_site(run, "SITE-02", kind="hybrid", asset_kind="wind_turbine", rated_kw="300")
    ok(run, "asset add PV-02 --site SITE-02 --kind solar_array --name Array --rated-kw 100")
    ok(run, "asset status PV-02 installed")
    ok(run, "asset status PV-02 operating")
    ok(run, "meter add M-PV-02 --site SITE-02 --kind generation --asset PV-02")
    for site, meters in (
        (solar_heavy, [solar_heavy["meter"], "M-WT-01"]),
        (wind_heavy, [wind_heavy["meter"], "M-PV-02"]),
    ):
        observe(run, site["station"], 0)
        for meter in meters:
            readings(run, meter, [(0, "0"), (1, "480")])
    report = impact(run, 0, 0)
    by_site = {entry["site"]: entry for entry in report["site_days"]}
    assert by_site["SITE-01"]["primary_covariate"] == "irradiance"
    assert by_site["SITE-01"]["solar_metered_w"] == 300_000
    assert by_site["SITE-01"]["wind_metered_w"] == 100_000
    assert by_site["SITE-01"]["metered_rated_w"] == 400_000
    assert by_site["SITE-01"]["generation_wh"] == 960_000
    assert by_site["SITE-01"]["capacity_factor_bp"] == 1000
    assert by_site["SITE-02"]["primary_covariate"] == "wind_speed"
    assert by_site["SITE-02"]["band"] == "3-6"
    assert by_site["SITE-02"]["assessable"] is True


def test_equal_hybrid_capacity_prefers_irradiance(run: Runner) -> None:
    site = make_site(run, kind="hybrid", rated_kw="100")
    ok(run, "asset add WT-01 --site SITE-01 --kind wind_turbine --name Turbine --rated-kw 100")
    ok(run, "asset status WT-01 installed")
    ok(run, "asset status WT-01 operating")
    ok(run, "meter add M-WT-01 --site SITE-01 --kind generation --asset WT-01")
    observe(run, site["station"], 0)
    readings(run, site["meter"], [(0, "0"), (1, "480")])
    readings(run, "M-WT-01", [(0, "0"), (1, "480")])
    report = impact(run, 0, 0)
    assert report["site_days"][0]["primary_covariate"] == "irradiance"


def test_no_weather_station_is_partial(run: Runner) -> None:
    site = make_site(run, station_kind=None)
    readings(run, site["meter"], [(0, "0"), (1, "480")])
    report = impact(run, 0, 0, expect=1)
    entry = report["site_days"][0]
    assert entry["partial_reasons"] == [
        "no_weather_stations",
        "missing_primary_covariate",
    ]
    assert entry["expected_observations"] == 0
    assert entry["weather_completeness_bp"] is None
    assert entry["generation_wh"] == 480_000
    assert entry["capacity_factor_bp"] == 2000
    assert entry["assessable"] is False
    assert report["partial"] is True
    assert report["rollup"]["assessable_days"] == 0
    assert report["rollup"]["capacity_factor_bp"] is None


def test_station_without_observations_is_partial(run: Runner) -> None:
    site = make_site(run)
    readings(run, site["meter"], [(0, "0"), (1, "480")])
    report = impact(run, 0, 0, expect=1)
    entry = report["site_days"][0]
    assert entry["partial_reasons"] == [
        "no_weather_observations",
        "weather_completeness_below_95pct",
        "missing_primary_covariate",
    ]
    assert entry["observations"] == 0
    assert entry["weather_completeness_bp"] == 0
    assert entry["mean_irradiance_milli"] is None
    assert entry["band"] is None


def test_suspect_observation_excluded_from_means(run: Runner) -> None:
    site = make_site(run, interval="43200")
    observe(run, site["station"], 0, code="OBS-A", at=f"{day(0)}T06:00:00Z", irradiance="400")
    observe(
        run,
        site["station"],
        0,
        code="OBS-B",
        at=f"{day(0)}T18:00:00Z",
        irradiance="1000",
        wind="70",
        temp="60",
        quality="suspect",
    )
    readings(run, site["meter"], [(0, "0"), (1, "480")])
    report = impact(run, 0, 0, expect=1)
    entry = report["site_days"][0]
    assert entry["partial_reasons"] == ["suspect_observations"]
    assert entry["observations"] == 2
    assert entry["suspect_observations"] == 1
    assert entry["mean_irradiance_milli"] == 400_000
    assert entry["mean_wind_speed_milli"] == 5_000
    assert entry["wind_max_ms_milli"] == 5_000
    assert entry["mean_ambient_temp_milli"] == 20_000
    assert report["rollup"]["suspect_observations"] == 1


def test_estimated_observation_included_but_partial(run: Runner) -> None:
    site = make_site(run)
    observe(run, site["station"], 0, quality="estimated")
    readings(run, site["meter"], [(0, "0"), (1, "480")])
    report = impact(run, 0, 0, expect=1)
    entry = report["site_days"][0]
    assert entry["partial_reasons"] == ["estimated_observations"]
    assert entry["estimated_observations"] == 1
    assert entry["mean_irradiance_milli"] == 400_000
    assert report["rollup"]["estimated_observations"] == 1


def test_weather_completeness_against_declared_interval(run: Runner) -> None:
    site = make_site(run, interval="3600")
    observe(run, site["station"], 0)
    readings(run, site["meter"], [(0, "0"), (1, "480")])
    report = impact(run, 0, 0, expect=1)
    entry = report["site_days"][0]
    assert entry["expected_observations"] == 24
    assert entry["observations"] == 1
    assert entry["weather_completeness_bp"] == 417  # 1/24, half-up
    assert entry["partial_reasons"] == ["weather_completeness_below_95pct"]


def test_weather_completeness_at_95_percent_passes(run: Runner) -> None:
    # 20 expected slots (4320s interval), 19 present is exactly 95%.
    site = make_site(run, interval="4320")
    for hour in range(19):
        observe(
            run,
            site["station"],
            0,
            code=f"OBS-{hour:02d}",
            at=f"{day(0)}T{hour:02d}:00:00Z",
        )
    readings(run, site["meter"], [(0, "0"), (1, "480")])
    report = impact(run, 0, 0)
    entry = report["site_days"][0]
    assert entry["expected_observations"] == 20
    assert entry["weather_completeness_bp"] == 9500
    assert entry["assessable"] is True


def test_extra_observations_above_expected_are_not_partial(run: Runner) -> None:
    site = make_site(run, interval="86400")
    observe(run, site["station"], 0, code="OBS-A", at=f"{day(0)}T06:00:00Z", irradiance="300")
    observe(run, site["station"], 0, code="OBS-B", at=f"{day(0)}T18:00:00Z", irradiance="500")
    readings(run, site["meter"], [(0, "0"), (1, "480")])
    report = impact(run, 0, 0)
    entry = report["site_days"][0]
    assert entry["weather_completeness_bp"] == 20_000
    assert entry["mean_irradiance_milli"] == 400_000
    assert entry["assessable"] is True


def test_no_generation_intervals_is_partial_not_zero(run: Runner) -> None:
    site = make_site(run)
    observe(run, site["station"], 0)
    readings(run, site["meter"], [(0, "100")])
    report = impact(run, 0, 0, expect=1)
    entry = report["site_days"][0]
    assert entry["generation_wh"] is None
    assert entry["capacity_factor_bp"] is None
    assert entry["intervals"] == 0
    assert entry["generation_coverage_bp"] == 0
    assert entry["partial_reasons"] == [
        "no_generation_intervals",
        "generation_coverage_below_95pct",
    ]
    assert report["rollup"]["generation_wh"] == 0
    assert band(report, "irradiance", "300-500")["site_days"] == 0


def test_spanning_interval_is_counted_never_prorated(run: Runner) -> None:
    site = make_site(run)
    observe(run, site["station"], 0)
    observe(run, site["station"], 1)
    # One interval from noon day 0 to noon day 1 spans the boundary.
    for at, cumulative in ((f"{day(0)}T12:00:00Z", "0"), (f"{day(1)}T12:00:00Z", "960")):
        status, payload, _ = run(
            "reading", "add", site["meter"], "--at", at, "--cumulative-kwh", cumulative
        )
        assert status == 0, payload
    report = impact(run, 0, 1, expect=1)
    first, second = report["site_days"]
    assert first["generation_wh"] is None
    assert first["spanning_intervals"] == 0
    assert second["generation_wh"] is None
    assert second["spanning_intervals"] == 1
    assert "spanning_intervals" in second["partial_reasons"]
    assert report["rollup"]["spanning_intervals"] == 1
    assert report["rollup"]["generation_wh"] == 0


def test_interval_ending_at_period_start_belongs_to_previous_day(run: Runner) -> None:
    site = make_site(run)
    observe(run, site["station"], 0)
    readings(run, site["meter"], [(-1, "0"), (0, "480"), (1, "960")])
    report = impact(run, 0, 0)
    entry = report["site_days"][0]
    assert entry["generation_wh"] == 480_000
    assert entry["intervals"] == 1
    assert entry["assessable"] is True


def test_half_day_generation_coverage_is_partial(run: Runner) -> None:
    site = make_site(run)
    observe(run, site["station"], 0)
    for at, cumulative in ((f"{day(0)}T12:00:00Z", "0"), (f"{day(1)}T00:00:00Z", "240")):
        status, payload, _ = run(
            "reading", "add", site["meter"], "--at", at, "--cumulative-kwh", cumulative
        )
        assert status == 0, payload
    report = impact(run, 0, 0, expect=1)
    entry = report["site_days"][0]
    assert entry["generation_wh"] == 240_000
    assert entry["generation_coverage_bp"] == 5000
    assert entry["partial_reasons"] == ["generation_coverage_below_95pct"]


def test_estimated_reading_makes_interval_partial(run: Runner) -> None:
    site = make_site(run)
    observe(run, site["station"], 0)
    readings(run, site["meter"], [(0, "0")])
    readings(run, site["meter"], [(1, "480")], quality="estimated")
    report = impact(run, 0, 0, expect=1)
    entry = report["site_days"][0]
    assert entry["generation_wh"] == 480_000
    assert entry["partial_reasons"] == ["estimated_or_reset_intervals"]


def test_reset_reading_makes_interval_partial(run: Runner) -> None:
    site = make_site(run)
    observe(run, site["station"], 0)
    readings(run, site["meter"], [(0, "1000")])
    status, payload, _ = run(
        "reading",
        "add",
        site["meter"],
        "--at",
        f"{day(1)}T00:00:00Z",
        "--cumulative-kwh",
        "480",
        "--reset",
        "--note",
        "MeterReplaced",
    )
    assert status == 0, payload
    report = impact(run, 0, 0, expect=1)
    entry = report["site_days"][0]
    assert entry["generation_wh"] == 480_000
    assert entry["partial_reasons"] == ["estimated_or_reset_intervals"]


def test_unmetered_capacity_is_partial_and_excluded(run: Runner) -> None:
    site = make_site(run)
    ok(run, "asset add PV-02 --site SITE-01 --kind solar_array --name Extra --rated-kw 50")
    ok(run, "asset status PV-02 installed")
    ok(run, "asset status PV-02 operating")
    observe(run, site["station"], 0)
    readings(run, site["meter"], [(0, "0"), (1, "480")])
    report = impact(run, 0, 0, expect=1)
    entry = report["site_days"][0]
    assert entry["partial_reasons"] == ["unmetered_capacity"]
    assert entry["unmetered_w"] == 50_000
    assert entry["metered_rated_w"] == 100_000
    assert entry["capacity_factor_bp"] == 2000
    assert report["by_site"][0]["unmetered_w"] == 50_000


def test_planned_and_decommissioned_assets_are_ignored(run: Runner) -> None:
    site = make_site(run)
    ok(run, "asset add PV-02 --site SITE-01 --kind solar_array --name Planned --rated-kw 50")
    ok(run, "asset add PV-03 --site SITE-01 --kind solar_array --name Old --rated-kw 50")
    ok(run, "asset status PV-03 decommissioned")
    observe(run, site["station"], 0)
    readings(run, site["meter"], [(0, "0"), (1, "480")])
    report = impact(run, 0, 0)
    assert report["site_days"][0]["unmetered_w"] == 0
    assert report["site_days"][0]["assessable"] is True


def test_no_metered_capacity_is_partial(run: Runner) -> None:
    site = make_site(run, meter=False)
    observe(run, site["station"], 0)
    report = impact(run, 0, 0, expect=1)
    entry = report["site_days"][0]
    assert entry["metered_rated_w"] == 0
    assert entry["unmetered_w"] == 100_000
    assert entry["capacity_factor_bp"] is None
    assert entry["primary_covariate"] is None
    assert entry["partial_reasons"] == [
        "no_metered_capacity",
        "unmetered_capacity",
        "no_generation_intervals",
        "missing_primary_covariate",
    ]


def test_missing_primary_covariate_when_station_cannot_measure_it(run: Runner) -> None:
    site = make_site(run, kind="wind", asset_kind="wind_turbine", station_kind="pyranometer")
    observe(run, site["station"], 0, wind=None)
    readings(run, site["meter"], [(0, "0"), (1, "480")])
    report = impact(run, 0, 0, expect=1)
    entry = report["site_days"][0]
    assert entry["primary_covariate"] == "wind_speed"
    assert entry["mean_wind_speed_milli"] is None
    assert entry["mean_irradiance_milli"] == 400_000
    assert entry["partial_reasons"] == ["missing_primary_covariate"]
    assert entry["band"] is None


def test_retired_station_observations_are_excluded(run: Runner) -> None:
    site = make_site(run)
    observe(run, site["station"], 0)
    readings(run, site["meter"], [(0, "0"), (1, "480")])
    ok(run, f"weather station-status {site['station']} retired")
    report = impact(run, 0, 0, expect=1)
    entry = report["site_days"][0]
    assert entry["observations"] == 0
    assert entry["expected_observations"] == 0
    assert "no_weather_stations" in entry["partial_reasons"]


def test_battery_only_site_has_no_primary_covariate(run: Runner) -> None:
    site = make_site(run, kind="storage", asset_kind="battery")
    observe(run, site["station"], 0)
    readings(run, site["meter"], [(0, "0"), (1, "480")])
    report = impact(run, 0, 0, expect=1)
    entry = report["site_days"][0]
    assert entry["metered_rated_w"] == 100_000
    assert entry["solar_metered_w"] == 0
    assert entry["wind_metered_w"] == 0
    assert entry["primary_covariate"] is None
    assert entry["capacity_factor_bp"] == 2000
    assert entry["partial_reasons"] == ["missing_primary_covariate"]


def test_multiple_stations_pool_with_summed_expectation(run: Runner) -> None:
    site = make_site(run)
    ok(
        run,
        "weather station-add WS-02 --site SITE-01 --kind pyranometer" " --interval-seconds 86400",
    )
    observe(run, site["station"], 0, irradiance="300", wind="4", temp="10")
    observe(run, "WS-02", 0, irradiance="500", wind=None, temp="30")
    readings(run, site["meter"], [(0, "0"), (1, "480")])
    report = impact(run, 0, 0)
    entry = report["site_days"][0]
    assert entry["observations"] == 2
    assert entry["expected_observations"] == 2
    assert entry["weather_completeness_bp"] == 10_000
    assert entry["mean_irradiance_milli"] == 400_000
    assert entry["mean_wind_speed_milli"] == 4_000
    assert entry["mean_ambient_temp_milli"] == 20_000
    assert entry["assessable"] is True


def test_mean_rounds_half_up_in_milliunits(run: Runner) -> None:
    site = make_site(run, interval="43200")
    observe(run, site["station"], 0, code="OBS-A", at=f"{day(0)}T06:00:00Z", irradiance="100.001")
    observe(run, site["station"], 0, code="OBS-B", at=f"{day(0)}T18:00:00Z", irradiance="100.002")
    readings(run, site["meter"], [(0, "0"), (1, "480")])
    report = impact(run, 0, 0)
    # (100001 + 100002) / 2 = 100001.5 milli, half-up to 100002.
    assert report["site_days"][0]["mean_irradiance_milli"] == 100_002


def test_module_temperature_and_wind_max_are_reported(run: Runner) -> None:
    site = make_site(run, interval="43200")
    observe(
        run,
        site["station"],
        0,
        code="OBS-A",
        at=f"{day(0)}T06:00:00Z",
        wind="3",
        module="30",
    )
    observe(
        run,
        site["station"],
        0,
        code="OBS-B",
        at=f"{day(0)}T18:00:00Z",
        wind="9",
        module="40",
    )
    readings(run, site["meter"], [(0, "0"), (1, "480")])
    report = impact(run, 0, 0)
    entry = report["site_days"][0]
    assert entry["mean_module_temp_milli"] == 35_000
    assert entry["mean_wind_speed_milli"] == 6_000
    assert entry["wind_max_ms_milli"] == 9_000
    assert report["by_site"][0]["mean_module_temp_milli"] == 35_000


def test_multiple_metered_assets_sum_capacity_and_generation(run: Runner) -> None:
    site = make_site(run)
    ok(run, "asset add PV-02 --site SITE-01 --kind solar_array --name Big --rated-kw 300")
    ok(run, "asset status PV-02 installed")
    ok(run, "asset status PV-02 operating")
    ok(run, "meter add M-02 --site SITE-01 --kind generation --asset PV-02")
    observe(run, site["station"], 0)
    readings(run, site["meter"], [(0, "0"), (1, "480")])
    readings(run, "M-02", [(0, "0"), (1, "1440")])
    report = impact(run, 0, 0)
    entry = report["site_days"][0]
    assert entry["metered_rated_w"] == 400_000
    assert entry["generation_wh"] == 1_920_000
    assert entry["capacity_factor_bp"] == 2000
    assert entry["intervals"] == 2
    assert entry["generation_coverage_bp"] == 10_000
    assert entry["assessable"] is True


def test_coverage_is_capacity_weighted_across_assets(run: Runner) -> None:
    site = make_site(run)
    ok(run, "asset add PV-02 --site SITE-01 --kind solar_array --name Big --rated-kw 300")
    ok(run, "asset status PV-02 installed")
    ok(run, "asset status PV-02 operating")
    ok(run, "meter add M-02 --site SITE-01 --kind generation --asset PV-02")
    observe(run, site["station"], 0)
    # Small array metered half the day, big array the whole day:
    # coverage (100*0.5 + 300) / 400 = 87.5%.
    for at, cumulative in ((f"{day(0)}T12:00:00Z", "0"), (f"{day(1)}T00:00:00Z", "240")):
        status, payload, _ = run(
            "reading", "add", site["meter"], "--at", at, "--cumulative-kwh", cumulative
        )
        assert status == 0, payload
    readings(run, "M-02", [(0, "0"), (1, "1440")])
    report = impact(run, 0, 0, expect=1)
    entry = report["site_days"][0]
    assert entry["generation_coverage_bp"] == 8750
    assert entry["partial_reasons"] == ["generation_coverage_below_95pct"]


def test_hourly_intervals_sum_and_cover(run: Runner) -> None:
    site = make_site(run)
    observe(run, site["station"], 0)
    for hour in range(25):
        at = f"{day(0)}T{hour:02d}:00:00Z" if hour < 24 else f"{day(1)}T00:00:00Z"
        status, payload, _ = run(
            "reading", "add", site["meter"], "--at", at, "--cumulative-kwh", str(hour * 20)
        )
        assert status == 0, payload
    report = impact(run, 0, 0)
    entry = report["site_days"][0]
    assert entry["intervals"] == 24
    assert entry["generation_wh"] == 480_000
    assert entry["generation_coverage_bp"] == 10_000
    assert entry["assessable"] is True


def test_meter_multiplier_applies_to_generation(run: Runner) -> None:
    site = make_site(run, multiplier="10")
    observe(run, site["station"], 0)
    readings(run, site["meter"], [(0, "0"), (1, "48")])
    report = impact(run, 0, 0)
    assert report["site_days"][0]["generation_wh"] == 480_000
    assert report["site_days"][0]["capacity_factor_bp"] == 2000


def test_export_and_import_meters_are_not_generation(run: Runner) -> None:
    site = make_site(run)
    ok(run, "meter add M-EXP --site SITE-01 --kind export")
    ok(run, "meter add M-IMP --site SITE-01 --kind import")
    observe(run, site["station"], 0)
    readings(run, site["meter"], [(0, "0"), (1, "480")])
    readings(run, "M-EXP", [(0, "0"), (1, "9999")])
    readings(run, "M-IMP", [(0, "0"), (1, "8888")])
    report = impact(run, 0, 0)
    entry = report["site_days"][0]
    assert entry["generation_wh"] == 480_000
    assert entry["intervals"] == 1
    assert entry["assessable"] is True


def test_capacity_factor_can_exceed_nameplate(run: Runner) -> None:
    solar_days(run, [("800", 3000)])
    report = impact(run, 0, 0)
    # 3000 kWh against 2400 kWh nameplate-day is 125%.
    assert report["site_days"][0]["capacity_factor_bp"] == 12_500
    assert report["site_days"][0]["assessable"] is True


def test_observations_outside_period_are_ignored(run: Runner) -> None:
    site = make_site(run)
    observe(run, site["station"], -1, irradiance="1000")
    observe(run, site["station"], 0, irradiance="400")
    observe(run, site["station"], 1, irradiance="1000")
    readings(run, site["meter"], [(0, "0"), (1, "480")])
    report = impact(run, 0, 0)
    entry = report["site_days"][0]
    assert entry["observations"] == 1
    assert entry["mean_irradiance_milli"] == 400_000


def test_observation_at_midnight_belongs_to_that_day(run: Runner) -> None:
    site = make_site(run)
    observe(run, site["station"], 0, at=f"{day(0)}T00:00:00Z", irradiance="400")
    observe(run, site["station"], 1, at=f"{day(1)}T00:00:00Z", irradiance="900")
    readings(run, site["meter"], [(0, "0"), (1, "480"), (2, "960")])
    report = impact(run, 0, 1)
    assert report["site_days"][0]["mean_irradiance_milli"] == 400_000
    assert report["site_days"][1]["mean_irradiance_milli"] == 900_000


def test_empty_fleet_is_partial_with_empty_bands(run: Runner) -> None:
    report = impact(run, 0, 2, expect=1)
    assert report["partial"] is True
    assert report["attention_required"] is True
    assert report["site_days"] == []
    assert report["by_site"] == []
    assert report["rollup"]["sites"] == 0
    assert report["rollup"]["site_days"] == 0
    assert report["rollup"]["generation_wh"] == 0
    assert report["rollup"]["capacity_factor_bp"] is None
    assert len(report["bands"]) == 17
    assert all(row["site_days"] == 0 for row in report["bands"])
    assert all(row["capacity_factor_bp"] is None for row in report["bands"])


def test_site_without_data_is_listed_partial(run: Runner) -> None:
    make_site(run, "SITE-01")
    solar_days(run, [("400", 480)], site=make_site(run, "SITE-02"))
    report = impact(run, 0, 0, expect=1)
    assert [row["site"] for row in report["by_site"]] == ["SITE-01", "SITE-02"]
    empty, full = report["by_site"]
    assert empty["days"] == 1
    assert empty["assessable_days"] == 0
    assert empty["partial_days"] == 1
    assert empty["generation_wh"] == 0
    assert empty["capacity_factor_bp"] is None
    assert empty["partial"] is True
    assert full["partial"] is False
    assert report["rollup"]["sites"] == 2
    assert report["rollup"]["site_days"] == 2
    assert report["rollup"]["assessable_days"] == 1


def test_multi_site_rollup_is_capacity_weighted(run: Runner) -> None:
    small = make_site(run, "SITE-01", rated_kw="100")
    solar_days(run, [("400", 480)], site=small)
    big = make_site(run, "SITE-02", rated_kw="300")
    solar_days(run, [("400", 720)], site=big)
    report = impact(run, 0, 0)
    # (480 + 720) kWh over (100 + 300) kW-days: 1200/9600 = 12.5%.
    assert report["rollup"]["capacity_factor_bp"] == 1250
    # Mean of per-day factors (2000 and 1000) is a different figure.
    assert report["rollup"]["mean_capacity_factor_bp"] == 1500
    assert report["rollup"]["metered_rated_w_days"] == 400_000
    assert band(report, "irradiance", "300-500")["sites"] == 2
    assert band(report, "irradiance", "300-500")["capacity_factor_bp"] == 1250


def test_site_filter_scopes_bands_and_rollup(run: Runner) -> None:
    solar_days(run, [("400", 480)], site=make_site(run, "SITE-01"))
    solar_days(run, [("800", 960)], site=make_site(run, "SITE-02"))
    report = impact(run, 0, 0, "--site", "SITE-02")
    assert report["rollup"]["sites"] == 1
    assert report["rollup"]["generation_wh"] == 960_000
    assert band(report, "irradiance", "300-500")["site_days"] == 0
    assert band(report, "irradiance", ">=700")["site_days"] == 1
    assert [row["site"] for row in report["by_site"]] == ["SITE-02"]


@pytest.mark.parametrize(
    ("argv", "code"),
    [
        ("weather impact --from 2026-06-02 --to 2026-06-01", "bad_period"),
        ("weather impact --from 2026-13-01 --to 2026-06-01", "bad_date"),
        ("weather impact --from 2026-06-01 --to not-a-date", "bad_date"),
        ("weather impact --from 2026-06-01T00:00:00Z --to 2026-06-01", "bad_date"),
        ("weather impact --from 2026-06-01 --to 2026-06-01 --site NOPE-01", "site_not_found"),
        (
            "weather impact --from 2026-06-01 --to 2026-06-01 --min-band-ratio-percent 0",
            "bad_threshold",
        ),
        (
            "weather impact --from 2026-06-01 --to 2026-06-01 --min-band-ratio-percent 100.01",
            "bad_threshold",
        ),
        (
            "weather impact --from 2026-06-01 --to 2026-06-01 --min-band-ratio-percent -5",
            "bad_threshold",
        ),
        (
            "weather impact --from 2026-06-01 --to 2026-06-01 --worst-days 0",
            "worst_days_out_of_range",
        ),
        (
            "weather impact --from 2026-06-01 --to 2026-06-01 --worst-days 367",
            "worst_days_out_of_range",
        ),
        ("weather impact --from 2020-01-01 --to 2031-01-01", "period_too_long"),
    ],
)
def test_validation_errors(run: Runner, argv: str, code: str) -> None:
    status, found = err_status(run, argv)
    assert found == code
    assert status in (1, 2)


def test_unknown_site_error_status(run: Runner) -> None:
    assert err(run, "weather impact --from 2026-06-01 --to 2026-06-01 --site NOPE-01") == (
        "site_not_found"
    )


def test_leap_day_and_month_boundary(run: Runner) -> None:
    site = make_site(run)
    for offset, stamp in enumerate(("2028-02-28", "2028-02-29", "2028-03-01")):
        observe(run, site["station"], offset, at=f"{stamp}T12:00:00Z")
    for stamp, cumulative in (
        ("2028-02-28", "0"),
        ("2028-02-29", "480"),
        ("2028-03-01", "960"),
        ("2028-03-02", "1440"),
    ):
        status, payload, _ = run(
            "reading",
            "add",
            site["meter"],
            "--at",
            f"{stamp}T00:00:00Z",
            "--cumulative-kwh",
            cumulative,
        )
        assert status == 0, payload
    report = report_payload(
        run, "weather_impact", "weather impact --from 2028-02-28 --to 2028-03-01"
    )
    assert report["period_days"] == 3
    assert [entry["date"] for entry in report["site_days"]] == [
        "2028-02-28",
        "2028-02-29",
        "2028-03-01",
    ]
    assert report["rollup"]["assessable_days"] == 3


def _half_up(value: Fraction) -> int:
    return int(value + Fraction(1, 2)) if value >= 0 else -int(-value + Fraction(1, 2))


def _median(values: list[int]) -> int:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return _half_up(Fraction(ordered[middle - 1] + ordered[middle], 2))


def _irradiance_band(irradiance: int) -> str:
    for label, low, high in (
        ("<100", None, 100),
        ("100-300", 100, 300),
        ("300-500", 300, 500),
        ("500-700", 500, 700),
        (">=700", 700, None),
    ):
        if (low is None or irradiance >= low) and (high is None or irradiance < high):
            return label
    raise AssertionError(irradiance)


def test_generated_fleet_matches_independent_arithmetic(run: Runner) -> None:
    """Three sites, forty days: every figure recomputed from the inputs."""
    days_count = 40
    expected: list[dict] = []  # type: ignore[type-arg]
    for site_index in range(3):
        site = make_site(run, f"SITE-0{site_index + 1}")
        cumulative = 0
        points = [(0, "0")]
        for offset in range(days_count):
            irradiance = 120 + ((offset * 37 + site_index * 91) % 560)
            wind = 2 + ((offset * 13 + site_index * 7) % 14)
            temp = -5 + ((offset * 11 + site_index * 5) % 38)
            # Generation tracks irradiance with a deterministic wobble,
            # and every seventeenth day is a genuine shortfall.
            generation = irradiance * 12 // 10 + ((offset * 29 + site_index) % 41) - 20
            if offset % 17 == 16:
                generation //= 3
            observe(
                run,
                site["station"],
                offset,
                irradiance=str(irradiance),
                wind=str(wind),
                temp=str(temp),
            )
            cumulative += generation
            points.append((offset + 1, str(cumulative)))
            expected.append(
                {
                    "site": site["site"],
                    "date": day(offset),
                    "irradiance": irradiance,
                    "generation_kwh": generation,
                    "cf_bp": _half_up(Fraction(generation * 10_000, 2400)),
                    "band": _irradiance_band(irradiance),
                }
            )
        readings(run, site["meter"], points)
    for entry in expected:
        peers = [
            other["cf_bp"]
            for other in expected
            if other is not entry and other["band"] == entry["band"]
        ]
        entry["peer_days"] = len(peers)
        entry["expected_cf"] = _median(peers) if len(peers) >= 3 else None
        entry["ratio"] = (
            _half_up(Fraction(entry["cf_bp"] * 10_000, entry["expected_cf"]))
            if entry["expected_cf"]
            else None
        )
        entry["under"] = entry["ratio"] is not None and entry["ratio"] < 8000
    flagged = [entry for entry in expected if entry["under"]]
    report = impact(run, 0, days_count - 1, "--worst-days", "366", expect=1 if flagged else 0)
    assert report["partial"] is False
    assert report["rollup"]["sites"] == 3
    assert report["rollup"]["site_days"] == 3 * days_count
    assert report["rollup"]["assessable_days"] == 3 * days_count
    assert report["rollup"]["generation_wh"] == sum(
        entry["generation_kwh"] * 1000 for entry in expected
    )
    assert report["rollup"]["underperforming_days"] == len(flagged)
    got = {(entry["site"], entry["date"]): entry for entry in report["site_days"]}
    for entry in expected:
        row = got[(entry["site"], entry["date"])]
        assert row["generation_wh"] == entry["generation_kwh"] * 1000
        assert row["capacity_factor_bp"] == entry["cf_bp"]
        assert row["band"] == entry["band"]
        assert row["mean_irradiance_milli"] == entry["irradiance"] * 1000
        assert row["peer_days"] == entry["peer_days"]
        assert row["expected_capacity_factor_bp"] == entry["expected_cf"]
        assert row["band_ratio_bp"] == entry["ratio"]
        assert row["underperforming"] == entry["under"]
        assert row["assessable"] is True
    assert {(f["site"], f["date"]) for f in report["underperforming"]} == {
        (entry["site"], entry["date"]) for entry in flagged
    }
    for label in ("<100", "100-300", "300-500", "500-700", ">=700"):
        members = [entry for entry in expected if entry["band"] == label]
        row = band(report, "irradiance", label)
        assert row["site_days"] == len(members)
        assert row["generation_wh"] == sum(m["generation_kwh"] * 1000 for m in members)
        if members:
            assert row["capacity_factor_bp"] == _half_up(
                Fraction(sum(m["generation_kwh"] for m in members) * 10_000, 2400 * len(members))
            )
            assert row["median_assessable_capacity_factor_bp"] == _median(
                [m["cf_bp"] for m in members]
            )
            assert row["mean_covariate_milli"] == _half_up(
                Fraction(sum(m["irradiance"] * 1000 for m in members), len(members))
            )
    # Generation was built to track irradiance, so correlation is strong.
    assert covariate(report, "irradiance")["correlation_bp"] > 8000
    worst = report["worst_days"]
    assert [w["band_ratio_bp"] for w in worst] == sorted(w["band_ratio_bp"] for w in worst)
    assert worst[0]["band_ratio_bp"] == min(
        entry["ratio"] for entry in expected if entry["ratio"] is not None
    )


@pytest.mark.parametrize("seed", [1, 7, 13, 42, 99])
def test_generated_single_site_seeds(run: Runner, seed: int) -> None:
    """Deterministic pseudo-random months, checked day by day."""
    site = make_site(run)
    cumulative = 0
    points = [(0, "0")]
    specs: list[tuple[int, int]] = []
    state = seed
    for offset in range(30):
        state = (state * 1103515245 + 12345) % (2**31)
        irradiance = 50 + state % 800
        state = (state * 1103515245 + 12345) % (2**31)
        generation = max(0, irradiance * 12 // 10 + state % 121 - 60)
        specs.append((irradiance, generation))
        observe(run, site["station"], offset, irradiance=str(irradiance))
        cumulative += generation
        points.append((offset + 1, str(cumulative)))
    readings(run, site["meter"], points)
    report = impact(
        run,
        0,
        29,
        expect=1 if report_has_underperformance(specs) else 0,
    )
    assert report["rollup"]["assessable_days"] == 30
    assert report["rollup"]["generation_wh"] == sum(g * 1000 for _, g in specs)
    for entry, (irradiance, generation) in zip(report["site_days"], specs, strict=True):
        assert entry["mean_irradiance_milli"] == irradiance * 1000
        assert entry["generation_wh"] == generation * 1000
        assert entry["capacity_factor_bp"] == _half_up(Fraction(generation * 10_000, 2400))
        assert entry["band"] == _irradiance_band(irradiance)


def report_has_underperformance(specs: list[tuple[int, int]]) -> bool:
    entries = [
        {
            "cf": _half_up(Fraction(generation * 10_000, 2400)),
            "band": _irradiance_band(irradiance),
        }
        for irradiance, generation in specs
    ]
    for entry in entries:
        peers = [o["cf"] for o in entries if o is not entry and o["band"] == entry["band"]]
        if len(peers) >= 3:
            expected = _median(peers)
            if expected and _half_up(Fraction(entry["cf"] * 10_000, expected)) < 8000:
                return True
    return False


@pytest.mark.parametrize(
    ("status", "counts"),
    [
        ("operating", True),
        ("maintenance", True),
        ("faulted", True),
        ("curtailed", True),
    ],
)
def test_installed_asset_statuses_count_toward_capacity(
    run: Runner, status: str, counts: bool
) -> None:
    site = make_site(run)
    if status != "operating":
        ok(run, f"asset status {site['asset']} {status}")
    observe(run, site["station"], 0)
    readings(run, site["meter"], [(0, "0"), (1, "480")])
    report = impact(run, 0, 0)
    assert (report["site_days"][0]["metered_rated_w"] == 100_000) is counts
    assert report["site_days"][0]["assessable"] is True


def test_installed_not_yet_operating_asset_counts(run: Runner) -> None:
    ok(run, "site add SITE-01 --name North --kind solar --grid-limit-kw 1000")
    ok(run, "asset add PV-01 --site SITE-01 --kind solar_array --name Array --rated-kw 100")
    ok(run, "asset status PV-01 installed")
    ok(run, "meter add M-01 --site SITE-01 --kind generation --asset PV-01")
    ok(
        run,
        "weather station-add WS-01 --site SITE-01 --kind combined --interval-seconds 86400",
    )
    observe(run, "WS-01", 0)
    readings(run, "M-01", [(0, "0"), (1, "480")])
    report = impact(run, 0, 0)
    assert report["site_days"][0]["metered_rated_w"] == 100_000
    assert report["site_days"][0]["assessable"] is True


def test_unmetered_inverter_is_not_generation_capacity(run: Runner) -> None:
    site = make_site(run)
    ok(run, "asset add INV-01 --site SITE-01 --kind inverter --name Inverter --rated-kw 100")
    ok(run, "asset status INV-01 installed")
    ok(run, "asset status INV-01 operating")
    observe(run, site["station"], 0)
    readings(run, site["meter"], [(0, "0"), (1, "480")])
    report = impact(run, 0, 0)
    assert report["site_days"][0]["unmetered_w"] == 0
    assert report["site_days"][0]["assessable"] is True


def test_two_meters_on_one_asset_union_coverage(run: Runner) -> None:
    site = make_site(run)
    ok(run, f"meter add M-EXTRA --site SITE-01 --kind generation --asset {site['asset']}")
    observe(run, site["station"], 0)
    readings(run, site["meter"], [(0, "0"), (1, "240")])
    readings(run, "M-EXTRA", [(0, "0"), (1, "240")])
    report = impact(run, 0, 0)
    entry = report["site_days"][0]
    # Generation sums both meters; coverage unions their spans, so it
    # stays at 100% instead of double-counting the same asset-day.
    assert entry["generation_wh"] == 480_000
    assert entry["intervals"] == 2
    assert entry["generation_coverage_bp"] == 10_000
    assert entry["metered_rated_w"] == 100_000


def test_interval_ending_after_period_leaves_last_day_partial(run: Runner) -> None:
    site = make_site(run)
    observe(run, site["station"], 0)
    observe(run, site["station"], 1)
    readings(run, site["meter"], [(0, "0"), (2, "960")])
    report = impact(run, 0, 1, expect=1)
    first, second = report["site_days"]
    # The two-day interval ends at the period end but starts before
    # day 1, so it spans day 1 and day 0 has no contained interval.
    assert first["generation_wh"] is None
    assert second["generation_wh"] is None
    assert second["spanning_intervals"] == 1
    assert report["rollup"]["generation_wh"] == 0


def test_by_site_covariate_means_average_daily_means(run: Runner) -> None:
    site = make_site(run)
    specs = [("100", 120, "2", "0"), ("300", 360, "6", "10"), ("500", 600, "10", "20")]
    cumulative = 0
    points = [(0, "0")]
    for offset, (irradiance, generation, wind, temp) in enumerate(specs):
        observe(run, site["station"], offset, irradiance=irradiance, wind=wind, temp=temp)
        cumulative += generation
        points.append((offset + 1, str(cumulative)))
    readings(run, site["meter"], points)
    report = impact(run, 0, 2)
    row = report["by_site"][0]
    assert row["mean_irradiance_milli"] == 300_000
    assert row["mean_wind_speed_milli"] == 6_000
    assert row["mean_ambient_temp_milli"] == 10_000
    assert row["generation_wh"] == 1_080_000
    assert row["assessable_generation_wh"] == 1_080_000
    assert row["capacity_factor_bp"] == 1500
    assert row["mean_capacity_factor_bp"] == 1500
    assert row["observations"] == 3


def test_partial_days_excluded_from_site_capacity_factor(run: Runner) -> None:
    site = make_site(run)
    observe(run, site["station"], 0)
    observe(run, site["station"], 1, quality="estimated")
    readings(run, site["meter"], [(0, "0"), (1, "480"), (2, "528")])
    report = impact(run, 0, 1, expect=1)
    row = report["by_site"][0]
    assert row["generation_wh"] == 528_000
    assert row["assessable_generation_wh"] == 480_000
    assert row["capacity_factor_bp"] == 2000
    assert row["assessable_days"] == 1
    assert row["partial_days"] == 1
    assert report["rollup"]["capacity_factor_bp"] == 2000
    assert report["rollup"]["generation_wh"] == 528_000


def test_long_clean_period_stays_clean(run: Runner) -> None:
    solar_days(run, [("400", 480)] * 90)
    report = impact(run, 0, 89)
    assert report["period_days"] == 90
    assert report["rollup"]["assessable_days"] == 90
    assert report["rollup"]["generation_wh"] == 90 * 480_000
    assert report["rollup"]["capacity_factor_bp"] == 2000
    assert report["rollup"]["judged_days"] == 90
    assert report["underperforming"] == []
    assert len(report["worst_days"]) == 5
    assert all(w["band_ratio_bp"] == 10_000 for w in report["worst_days"])


def test_generated_wind_fleet_bands_and_peers(run: Runner) -> None:
    """Two wind sites over a month, judged in wind bands."""
    expected: list[dict] = []  # type: ignore[type-arg]
    for site_index in range(2):
        site = make_site(
            run,
            f"SITE-0{site_index + 1}",
            kind="wind",
            asset_kind="wind_turbine",
            station_kind="anemometer",
        )
        cumulative = 0
        points = [(0, "0")]
        for offset in range(30):
            wind = 1 + ((offset * 7 + site_index * 5) % 20)
            # Cubic-ish response below rated wind, capped above it.
            generation = min(2000, wind * wind * 6)
            if offset % 11 == 10:
                generation //= 4
            observe(run, site["station"], offset, irradiance=None, wind=str(wind), temp="8")
            cumulative += generation
            points.append((offset + 1, str(cumulative)))
            label = (
                "<3"
                if wind < 3
                else "3-6"
                if wind < 6
                else "6-9"
                if wind < 9
                else "9-12"
                if wind < 12
                else "12-25"
            )
            expected.append(
                {
                    "site": site["site"],
                    "date": day(offset),
                    "wind": wind,
                    "generation": generation,
                    "cf": _half_up(Fraction(generation * 10_000, 2400)),
                    "band": label,
                }
            )
        readings(run, site["meter"], points)
    for entry in expected:
        peers = [
            other["cf"]
            for other in expected
            if other is not entry and other["band"] == entry["band"]
        ]
        entry["peers"] = len(peers)
        entry["expected"] = _median(peers) if len(peers) >= 3 else None
        entry["ratio"] = (
            _half_up(Fraction(entry["cf"] * 10_000, entry["expected"]))
            if entry["expected"]
            else None
        )
        entry["under"] = entry["ratio"] is not None and entry["ratio"] < 8000
    flagged = [entry for entry in expected if entry["under"]]
    report = impact(run, 0, 29, expect=1 if flagged else 0)
    assert report["rollup"]["assessable_days"] == 60
    assert report["rollup"]["underperforming_days"] == len(flagged)
    got = {(entry["site"], entry["date"]): entry for entry in report["site_days"]}
    for entry in expected:
        row = got[(entry["site"], entry["date"])]
        assert row["primary_covariate"] == "wind_speed"
        assert row["band"] == entry["band"]
        assert row["mean_wind_speed_milli"] == entry["wind"] * 1000
        assert row["capacity_factor_bp"] == entry["cf"]
        assert row["peer_days"] == entry["peers"]
        assert row["band_ratio_bp"] == entry["ratio"]
        assert row["underperforming"] == entry["under"]
    for label in ("<3", "3-6", "6-9", "9-12", "12-25", ">=25"):
        members = [entry for entry in expected if entry["band"] == label]
        row = band(report, "wind_speed", label)
        assert row["site_days"] == len(members)
        assert row["generation_wh"] == sum(m["generation"] * 1000 for m in members)
    assert covariate(report, "wind_speed")["correlation_bp"] > 5000


def test_temperature_bands_across_a_season(run: Runner) -> None:
    site = make_site(run)
    cumulative = 0
    points = [(0, "0")]
    temps = [-20, -5, 5, 15, 25, 35, -15, 0, 10, 20, 30, 40]
    for offset, temp in enumerate(temps):
        observe(run, site["station"], offset, temp=str(temp))
        cumulative += 480
        points.append((offset + 1, str(cumulative)))
    readings(run, site["meter"], points)
    report = impact(run, 0, len(temps) - 1)
    expected_counts = {
        "<-10": 2,
        "-10-0": 1,
        "0-10": 2,
        "10-20": 2,
        "20-30": 2,
        ">=30": 3,
    }
    for label, count in expected_counts.items():
        row = band(report, "ambient_temp", label)
        assert row["site_days"] == count
        assert row["capacity_factor_bp"] == 2000
        assert row["generation_wh"] == count * 480_000
    # Constant generation against varying temperature: no correlation.
    assert covariate(report, "ambient_temp")["correlation_bp"] is None


@pytest.mark.parametrize("percent", ["10", "25", "50", "75", "90", "100"])
def test_threshold_sweep_is_monotonic(run: Runner, percent: str) -> None:
    solar_days(run, [("400", 480)] * 5 + [("400", 384), ("400", 288), ("400", 192)])
    report = impact(
        run,
        0,
        7,
        "--min-band-ratio-percent",
        percent,
        expect=1 if int(percent) > 40 else 0,
    )
    ratios = {"10": 0, "25": 0, "50": 1, "75": 2, "90": 3, "100": 3}
    assert report["rollup"]["underperforming_days"] == ratios[percent]


def test_combined_partial_reasons_are_all_reported(run: Runner) -> None:
    site = make_site(run, interval="3600")
    ok(run, "asset add PV-02 --site SITE-01 --kind solar_array --name Extra --rated-kw 50")
    ok(run, "asset status PV-02 installed")
    ok(run, "asset status PV-02 operating")
    observe(run, site["station"], 0, quality="estimated")
    readings(run, site["meter"], [(0, "0")])
    readings(run, site["meter"], [(1, "480")], quality="estimated")
    report = impact(run, 0, 0, expect=1)
    entry = report["site_days"][0]
    assert entry["partial_reasons"] == [
        "unmetered_capacity",
        "estimated_or_reset_intervals",
        "estimated_observations",
        "weather_completeness_below_95pct",
    ]
    assert entry["assessable"] is False


def test_report_is_read_only_and_repeatable(run: Runner) -> None:
    solar_days(run, [("400", 480)] * 5)
    first = impact(run, 0, 4)
    second = impact(run, 0, 4)
    assert first == second
    status, payload, _ = run("weather", "observations", "--site", "SITE-01")
    assert status == 0
    assert payload["count"] == 5  # type: ignore[index]
    status, payload, _ = run("meter", "list", "--site", "SITE-01")
    assert status == 0
    assert payload["count"] == 1  # type: ignore[index]


def test_suspended_site_still_reports_its_history(run: Runner) -> None:
    site = make_site(run)
    solar_days(run, [("400", 480)], site=site)
    ok(run, "site status SITE-01 commissioning")
    ok(run, "site status SITE-01 operating")
    ok(run, "site status SITE-01 suspended")
    report = impact(run, 0, 0)
    assert report["by_site"][0]["site_status"] == "suspended"
    assert report["site_days"][0]["assessable"] is True
