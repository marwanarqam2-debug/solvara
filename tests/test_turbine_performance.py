"""Turbine performance report: capacity factor by wind band, peers.

Every scenario is built through the CLI entry point. The default
fixture is 100 kW turbines at a wind site with an anemometer
declaring a daily sample interval, so one actual wind observation
and one midnight-to-midnight meter interval make a clean assessable
turbine-day: 240 kWh is exactly a 1000 bp capacity factor, and each
24 kWh step is exactly 100 bp, which keeps peer arithmetic exact.
"""

from __future__ import annotations

from datetime import date, timedelta
from fractions import Fraction

import pytest

from tests.conftest import Runner, assert_cli_surface, err, err_status, ok, report_payload

START = date(2026, 6, 1)


def day(offset: int) -> str:
    return (START + timedelta(days=offset)).isoformat()


def add_site(
    run: Runner,
    code: str = "WIND-01",
    *,
    kind: str = "wind",
    station_kind: str | None = "anemometer",
    interval: str = "86400",
) -> str:
    """One site plus an optional weather station; returns station code."""
    suffix = code.rsplit("-", 1)[-1]
    station = f"WS-{code}"
    ok(run, f"site add {code} --name Site{suffix} --kind {kind} --grid-limit-kw 10000")
    if station_kind is not None:
        ok(
            run,
            f"weather station-add {station} --site {code} --kind {station_kind}"
            f" --interval-seconds {interval}",
        )
    return station


def add_turbine(
    run: Runner,
    site: str,
    code: str,
    *,
    rated_kw: str = "100",
    kind: str = "wind_turbine",
    meter: bool = True,
    multiplier: str | None = None,
    status: str = "operating",
) -> str:
    """One asset walked to ``status``, optional generation meter."""
    extra = " --capacity-kwh 1000" if kind == "battery" else ""
    ok(
        run,
        f"asset add {code} --site {site} --kind {kind} --name {code}"
        f" --rated-kw {rated_kw}{extra}",
    )
    path = {
        "planned": [],
        "installed": ["installed"],
        "operating": ["installed", "operating"],
        "maintenance": ["installed", "operating", "maintenance"],
        "faulted": ["installed", "operating", "faulted"],
        "curtailed": ["installed", "operating", "curtailed"],
        "decommissioned": ["decommissioned"],
    }[status]
    for step in path:
        ok(run, f"asset status {code} {step}")
    meter_code = f"M-{code}"
    if meter:
        mult = f" --multiplier {multiplier}" if multiplier else ""
        ok(
            run,
            f"meter add {meter_code} --site {site} --kind generation --asset {code}{mult}",
        )
    return meter_code


def observe(
    run: Runner,
    station: str,
    offset: int,
    *,
    wind: str | None = "8",
    temp: str | None = None,
    quality: str = "actual",
    code: str | None = None,
    at: str | None = None,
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
    if wind is not None:
        argv += ["--wind-speed-ms", wind]
    if temp is not None:
        argv += ["--ambient-temp-c", temp]
    status, payload, _ = run(*argv)
    assert status == 0, payload


def reading_at(
    run: Runner,
    meter: str,
    at: str,
    cumulative_kwh: str,
    *,
    quality: str = "actual",
    reset: bool = False,
) -> None:
    argv = [
        "reading",
        "add",
        meter,
        "--at",
        at,
        "--cumulative-kwh",
        cumulative_kwh,
        "--quality",
        quality,
    ]
    if reset:
        argv += ["--reset", "--note", "counter replaced"]
    status, payload, _ = run(*argv)
    assert status == 0, payload


def readings(
    run: Runner,
    meter: str,
    points: list[tuple[int, int]],
    *,
    quality: str = "actual",
) -> None:
    """Cumulative kWh readings at midnight of each offset day."""
    for offset, cumulative in points:
        reading_at(run, meter, f"{day(offset)}T00:00:00Z", str(cumulative), quality=quality)


def fleet(
    run: Runner,
    generations: list[int | list[int]],
    *,
    winds: list[str] | None = None,
    site_code: str = "WIND-01",
    rated_kws: list[str] | None = None,
    station_kind: str | None = "anemometer",
) -> list[str]:
    """Clean turbines: per-turbine daily kWh under shared daily wind."""
    station = add_site(run, site_code, station_kind=station_kind)
    series = [[g] if isinstance(g, int) else g for g in generations]
    days = len(series[0]) if series else 0
    assert all(len(s) == days for s in series)
    for offset in range(days):
        if station_kind is not None:
            observe(run, station, offset, wind=(winds or ["8"] * days)[offset])
    codes: list[str] = []
    for index, daily in enumerate(series):
        code = f"WT-{index + 1:02d}"
        if site_code != "WIND-01":
            code = f"WT-{site_code.rsplit('-', 1)[-1]}-{index + 1:02d}"
        meter = add_turbine(
            run, site_code, code, rated_kw=(rated_kws or ["100"] * len(series))[index]
        )
        cumulative = 0
        points = [(0, 0)]
        for offset, generation in enumerate(daily):
            cumulative += generation
            points.append((offset + 1, cumulative))
        readings(run, meter, points)
        codes.append(code)
    return codes


def perf(run: Runner, start: int, end: int, *extra: str, expect: int = 0) -> dict:  # type: ignore[type-arg]
    return report_payload(
        run,
        "turbine_performance",
        f"turbine performance --from {day(start)} --to {day(end)}"
        + (" " + " ".join(extra) if extra else ""),
        expect=expect,
    )


def turbine(report: dict, code: str) -> dict:  # type: ignore[type-arg]
    return next(t for t in report["turbines"] if t["turbine"] == code)


def tband(report: dict, code: str, label: str) -> dict:  # type: ignore[type-arg]
    return next(r for r in report["turbine_bands"] if r["turbine"] == code and r["band"] == label)


def band(report: dict, label: str) -> dict:  # type: ignore[type-arg]
    return next(b for b in report["bands"] if b["band"] == label)


def tday(report: dict, code: str, offset: int) -> dict:  # type: ignore[type-arg]
    return next(
        d for d in report["turbine_days"] if d["turbine"] == code and d["date"] == day(offset)
    )


def site_row(report: dict, code: str) -> dict:  # type: ignore[type-arg]
    return next(s for s in report["by_site"] if s["site"] == code)


def _half_up(value: Fraction) -> int:
    return (value.numerator * 2 + value.denominator) // (2 * value.denominator)


def _median(values: list[int]) -> int:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return _half_up(Fraction(ordered[middle - 1] + ordered[middle], 2))


def test_cli_surface_is_a_documented_read() -> None:
    assert_cli_surface(set(), {"turbine performance"})


def test_clean_single_turbine_exact_payload(run: Runner) -> None:
    fleet(run, [240])
    report = perf(run, 0, 0)
    assert report["from_date"] == "2026-06-01"
    assert report["to_date"] == "2026-06-01"
    assert report["from"] == "2026-06-01T00:00:00Z"
    assert report["to"] == "2026-06-02T00:00:00Z"
    assert report["period_days"] == 1
    assert report["site"] is None
    assert report["min_peer_ratio_bp"] == 8000
    assert report["min_peers"] == 3
    assert report["worst_bands_limit"] == 5
    assert report["partial"] is False
    assert report["attention_required"] is False
    assert report["underperformers"] == []
    assert report["worst"] == []
    (entry,) = report["turbine_days"]
    assert entry["turbine"] == "WT-01"
    assert entry["site"] == "WIND-01"
    assert entry["date"] == "2026-06-01"
    assert entry["rated_w"] == 100_000
    assert entry["metered"] is True
    assert entry["generation_wh"] == 240_000
    assert entry["capacity_factor_bp"] == 1000
    assert entry["mean_wind_ms_milli"] == 8000
    assert entry["wind_max_ms_milli"] == 8000
    assert entry["wind_band"] == "6-9"
    assert entry["intervals"] == 1
    assert entry["spanning_intervals"] == 0
    assert entry["generation_coverage_bp"] == 10_000
    assert entry["observations"] == 1
    assert entry["expected_observations"] == 1
    assert entry["weather_completeness_bp"] == 10_000
    assert entry["estimated_observations"] == 0
    assert entry["suspect_observations"] == 0
    assert entry["partial_reasons"] == []
    assert entry["partial"] is False
    assert entry["assessable"] is True
    (row,) = report["turbines"]
    assert row["site_kind"] == "wind"
    assert row["status"] == "operating"
    assert row["meters"] == 1
    assert row["days"] == 1
    assert row["assessable_days"] == 1
    assert row["partial_days"] == 0
    assert row["generation_wh"] == 240_000
    assert row["assessable_generation_wh"] == 240_000
    assert row["capacity_factor_bp"] == 1000
    assert row["mean_wind_ms_milli"] == 8000
    assert row["bands"] == 1
    assert row["judged_bands"] == 0
    assert row["underperforming_bands"] == 0
    assert row["worst_peer_ratio_bp"] is None
    assert row["shortfall_wh"] == 0
    assert row["underperforming"] is False
    assert row["partial"] is False
    (trow,) = report["turbine_bands"]
    assert trow["band"] == "6-9"
    assert trow["band_low_ms_milli"] == 6000
    assert trow["band_high_ms_milli"] == 9000
    assert trow["days"] == 1
    assert trow["assessable_days"] == 1
    assert trow["generation_wh"] == 240_000
    assert trow["total_generation_wh"] == 240_000
    assert trow["capacity_factor_bp"] == 1000
    assert trow["peer_turbines"] == 0
    assert trow["peer_median_capacity_factor_bp"] is None
    assert trow["peer_ratio_bp"] is None
    assert trow["expected_generation_wh"] is None
    assert trow["shortfall_wh"] is None
    assert trow["judged"] is False
    assert trow["underperforming"] is False
    rollup = report["rollup"]
    assert rollup["sites"] == 1
    assert rollup["turbines"] == 1
    assert rollup["metered_turbines"] == 1
    assert rollup["unmetered_turbines"] == 0
    assert rollup["rated_w"] == 100_000
    assert rollup["turbine_days"] == 1
    assert rollup["assessable_turbine_days"] == 1
    assert rollup["partial_turbine_days"] == 0
    assert rollup["judged_turbine_bands"] == 0
    assert rollup["underperforming_turbine_bands"] == 0
    assert rollup["underperforming_turbines"] == 0
    assert rollup["generation_wh"] == 240_000
    assert rollup["assessable_generation_wh"] == 240_000
    assert rollup["rated_w_days"] == 100_000
    assert rollup["capacity_factor_bp"] == 1000
    assert rollup["mean_capacity_factor_bp"] == 1000
    assert rollup["mean_wind_ms_milli"] == 8000
    assert rollup["shortfall_wh"] == 0
    assert rollup["observations"] == 1
    assert rollup["intervals"] == 1
    assert rollup["spanning_intervals"] == 0
    assert [b["band"] for b in report["bands"]] == ["<3", "3-6", "6-9", "9-12", "12-25", ">=25"]
    assert band(report, "6-9")["turbines"] == 1
    assert band(report, "6-9")["capacity_factor_bp"] == 1000
    assert band(report, "<3")["turbines"] == 0
    assert band(report, "<3")["generation_wh"] is None
    assert band(report, "<3")["capacity_factor_bp"] is None
    assert band(report, "<3")["median_turbine_capacity_factor_bp"] is None
    srow = site_row(report, "WIND-01")
    assert srow["turbines"] == 1
    assert srow["rated_w"] == 100_000
    assert srow["metered_rated_w"] == 100_000
    assert srow["capacity_factor_bp"] == 1000
    assert srow["partial"] is False


def test_one_underperformer_against_four_peers(run: Runner) -> None:
    fleet(run, [240, 240, 240, 240, 120])
    report = perf(run, 0, 0, expect=1)
    assert report["partial"] is False
    assert report["attention_required"] is True
    (flagged,) = report["underperformers"]
    assert flagged["turbine"] == "WT-05"
    assert flagged["band"] == "6-9"
    assert flagged["capacity_factor_bp"] == 500
    assert flagged["peer_turbines"] == 4
    assert flagged["peer_median_capacity_factor_bp"] == 1000
    assert flagged["peer_ratio_bp"] == 5000
    assert flagged["expected_generation_wh"] == 240_000
    assert flagged["shortfall_wh"] == 120_000
    assert flagged["judged"] is True
    assert flagged["underperforming"] is True
    for code in ("WT-01", "WT-02", "WT-03", "WT-04"):
        row = tband(report, code, "6-9")
        assert row["peer_median_capacity_factor_bp"] == 1000
        assert row["peer_ratio_bp"] == 10_000
        assert row["shortfall_wh"] == 0
        assert row["underperforming"] is False
    assert [w["turbine"] for w in report["worst"]] == [
        "WT-05",
        "WT-01",
        "WT-02",
        "WT-03",
        "WT-04",
    ]
    assert [w["rank"] for w in report["worst"]] == [1, 2, 3, 4, 5]
    weak = turbine(report, "WT-05")
    assert weak["underperforming"] is True
    assert weak["underperforming_bands"] == 1
    assert weak["judged_bands"] == 1
    assert weak["worst_peer_ratio_bp"] == 5000
    assert weak["shortfall_wh"] == 120_000
    rollup = report["rollup"]
    assert rollup["turbines"] == 5
    assert rollup["assessable_turbine_days"] == 5
    assert rollup["judged_turbine_bands"] == 5
    assert rollup["underperforming_turbine_bands"] == 1
    assert rollup["underperforming_turbines"] == 1
    assert rollup["generation_wh"] == 1_080_000
    assert rollup["rated_w_days"] == 500_000
    assert rollup["capacity_factor_bp"] == 900
    assert rollup["mean_capacity_factor_bp"] == 900
    assert rollup["shortfall_wh"] == 120_000
    # One site wind observation serves five turbines; counted once.
    assert rollup["observations"] == 1
    assert rollup["intervals"] == 5
    brow = band(report, "6-9")
    assert brow["turbines"] == 5
    assert brow["turbine_days"] == 5
    assert brow["assessable_turbine_days"] == 5
    assert brow["generation_wh"] == 1_080_000
    assert brow["rated_w_days"] == 500_000
    assert brow["capacity_factor_bp"] == 900
    assert brow["median_turbine_capacity_factor_bp"] == 1000
    assert brow["mean_wind_ms_milli"] == 8000
    assert brow["underperforming_turbines"] == 1
    srow = site_row(report, "WIND-01")
    assert srow["turbines"] == 5
    assert srow["underperforming_turbines"] == 1
    assert srow["shortfall_wh"] == 120_000
    assert srow["capacity_factor_bp"] == 900


def test_equal_peers_all_judged_none_flagged(run: Runner) -> None:
    fleet(run, [240, 240, 240, 240])
    report = perf(run, 0, 0)
    assert report["rollup"]["judged_turbine_bands"] == 4
    assert all(r["peer_turbines"] == 3 for r in report["turbine_bands"])
    assert all(r["peer_ratio_bp"] == 10_000 for r in report["turbine_bands"])
    assert report["underperformers"] == []
    assert len(report["worst"]) == 4


@pytest.mark.parametrize(
    ("generation", "ratio", "flagged"),
    [(216, 9000, False), (192, 8000, False), (191, 7960, True), (120, 5000, True), (0, 0, True)],
)
def test_peer_ratio_threshold_boundary(
    run: Runner, generation: int, ratio: int, flagged: bool
) -> None:
    fleet(run, [240, 240, 240, 240, generation])
    report = perf(run, 0, 0, expect=1 if flagged else 0)
    row = tband(report, "WT-05", "6-9")
    assert row["peer_ratio_bp"] == ratio
    assert row["underperforming"] is flagged
    assert row["shortfall_wh"] == max(0, 240_000 - generation * 1000)


@pytest.mark.parametrize(
    ("percent", "flagged"),
    [("10", False), ("50", False), ("50.01", True), ("80", True), ("100", True)],
)
def test_min_peer_ratio_percent_is_exact_decimal(run: Runner, percent: str, flagged: bool) -> None:
    fleet(run, [240, 240, 240, 240, 120])
    report = perf(run, 0, 0, "--min-peer-ratio-percent", percent, expect=1 if flagged else 0)
    assert report["min_peer_ratio_bp"] == int(Fraction(percent) * 100)
    assert tband(report, "WT-05", "6-9")["underperforming"] is flagged


def test_min_peers_gates_judgement(run: Runner) -> None:
    fleet(run, [240, 240, 60])
    report = perf(run, 0, 0)
    row = tband(report, "WT-03", "6-9")
    assert row["peer_turbines"] == 2
    assert row["judged"] is False
    assert row["peer_median_capacity_factor_bp"] is None
    assert row["peer_ratio_bp"] is None
    assert report["worst"] == []
    lowered = perf(run, 0, 0, "--min-peers", "2", expect=1)
    row = tband(lowered, "WT-03", "6-9")
    assert row["judged"] is True
    assert row["peer_median_capacity_factor_bp"] == 1000
    assert row["peer_ratio_bp"] == 2500
    assert row["shortfall_wh"] == 180_000
    raised = perf(run, 0, 0, "--min-peers", "1", expect=1)
    assert raised["rollup"]["judged_turbine_bands"] == 3
    assert raised["rollup"]["underperforming_turbines"] == 1


@pytest.mark.parametrize(
    ("wind", "label", "low", "high"),
    [
        ("0", "<3", None, 3000),
        ("2.999", "<3", None, 3000),
        ("3", "3-6", 3000, 6000),
        ("5.999", "3-6", 3000, 6000),
        ("6", "6-9", 6000, 9000),
        ("8.999", "6-9", 6000, 9000),
        ("9", "9-12", 9000, 12000),
        ("11.999", "9-12", 9000, 12000),
        ("12", "12-25", 12000, 25000),
        ("24.999", "12-25", 12000, 25000),
        ("25", ">=25", 25000, None),
        ("75", ">=25", 25000, None),
    ],
)
def test_wind_band_boundaries(
    run: Runner, wind: str, label: str, low: int | None, high: int | None
) -> None:
    fleet(run, [240], winds=[wind])
    report = perf(run, 0, 0)
    entry = tday(report, "WT-01", 0)
    assert entry["wind_band"] == label
    assert entry["mean_wind_ms_milli"] == int(Fraction(wind) * 1000)
    row = tband(report, "WT-01", label)
    assert row["band_low_ms_milli"] == low
    assert row["band_high_ms_milli"] == high
    assert band(report, label)["assessable_turbine_days"] == 1
    assert sum(b["assessable_turbine_days"] for b in report["bands"]) == 1


def test_capacity_factor_by_band_over_days(run: Runner) -> None:
    # One turbine, four wind regimes: CF rises then falls past cut-out.
    fleet(run, [[24, 240, 720, 0]], winds=["2", "8", "15", "30"])
    report = perf(run, 0, 3)
    expected = {"<3": 100, "6-9": 1000, "12-25": 3000, ">=25": 0}
    for label, cf in expected.items():
        assert tband(report, "WT-01", label)["capacity_factor_bp"] == cf
        assert band(report, label)["capacity_factor_bp"] == cf
        assert band(report, label)["median_turbine_capacity_factor_bp"] == cf
    row = turbine(report, "WT-01")
    assert row["days"] == 4
    assert row["assessable_days"] == 4
    assert row["bands"] == 4
    assert row["generation_wh"] == 984_000
    # 984 kWh over 4 rated-days of 2400 kWh: 1025 bp.
    assert row["capacity_factor_bp"] == 1025
    assert row["mean_wind_ms_milli"] == 13_750
    assert report["rollup"]["capacity_factor_bp"] == 1025
    assert report["rollup"]["mean_capacity_factor_bp"] == 1025


def test_band_capacity_factor_aggregates_days_not_daily_ratios(run: Runner) -> None:
    # WT-05 is weak one day and strong the next in the same band; the
    # band figure aggregates both days before judging against peers.
    fleet(
        run,
        [[240, 240]] * 4 + [[60, 420]],
        winds=["8", "8"],
    )
    report = perf(run, 0, 1)
    row = tband(report, "WT-05", "6-9")
    assert row["days"] == 2
    assert row["assessable_days"] == 2
    assert row["generation_wh"] == 480_000
    assert row["capacity_factor_bp"] == 1000
    assert row["peer_ratio_bp"] == 10_000
    assert row["underperforming"] is False
    assert report["underperformers"] == []
    assert tday(report, "WT-05", 0)["capacity_factor_bp"] == 250
    assert tday(report, "WT-05", 1)["capacity_factor_bp"] == 1750


def test_peers_are_only_compared_within_the_same_band(run: Runner) -> None:
    # Two sites see different wind; the calm site's low CF is not
    # judged against the windy site's turbines.
    fleet(run, [720, 720, 720, 720], winds=["15"], site_code="WIND-01")
    fleet(run, [48], winds=["2"], site_code="WIND-02")
    report = perf(run, 0, 0)
    calm = tband(report, "WT-02-01", "<3")
    assert calm["capacity_factor_bp"] == 200
    assert calm["peer_turbines"] == 0
    assert calm["judged"] is False
    assert report["underperformers"] == []
    assert band(report, "<3")["turbines"] == 1
    assert band(report, "12-25")["turbines"] == 4
    assert report["rollup"]["judged_turbine_bands"] == 4


def test_rated_power_scales_peer_expectation(run: Runner) -> None:
    # Same absolute generation, different ratings: the 200 kW machine
    # runs at half the peers' capacity factor and owes double energy.
    fleet(
        run,
        [240, 240, 240, 240, 240],
        rated_kws=["100", "100", "100", "100", "200"],
    )
    report = perf(run, 0, 0, expect=1)
    row = tband(report, "WT-05", "6-9")
    assert row["rated_w"] == 200_000
    assert row["capacity_factor_bp"] == 500
    assert row["peer_median_capacity_factor_bp"] == 1000
    assert row["peer_ratio_bp"] == 5000
    assert row["expected_generation_wh"] == 480_000
    assert row["shortfall_wh"] == 240_000
    assert band(report, "6-9")["rated_w_days"] == 600_000
    assert band(report, "6-9")["capacity_factor_bp"] == 833
    assert turbine(report, "WT-05")["rated_w"] == 200_000
    assert report["rollup"]["rated_w"] == 600_000


def test_peer_median_of_even_cohort_is_half_up(run: Runner) -> None:
    # Peer CFs 1000/1100/1200/1300 bp: median 1150, target at 1000.
    fleet(run, [240, 264, 288, 312, 240])
    report = perf(run, 0, 0)
    row = tband(report, "WT-05", "6-9")
    assert row["peer_median_capacity_factor_bp"] == 1150
    assert row["peer_ratio_bp"] == 8696
    assert row["expected_generation_wh"] == 276_000
    assert row["shortfall_wh"] == 36_000
    assert row["underperforming"] is False
    # The strongest peer is judged against the rest, itself excluded.
    strong = tband(report, "WT-04", "6-9")
    assert strong["peer_median_capacity_factor_bp"] == 1050
    assert strong["peer_ratio_bp"] == 12381
    assert strong["shortfall_wh"] == 0


def test_site_filter_scopes_peers_and_rows(run: Runner) -> None:
    fleet(run, [240, 240, 240, 240], site_code="WIND-01")
    fleet(run, [120], site_code="WIND-02")
    fleet_report = perf(run, 0, 0, expect=1)
    assert fleet_report["rollup"]["sites"] == 2
    assert fleet_report["rollup"]["turbines"] == 5
    assert tband(fleet_report, "WT-02-01", "6-9")["peer_turbines"] == 4
    assert fleet_report["underperformers"][0]["turbine"] == "WT-02-01"
    scoped = perf(run, 0, 0, "--site", "WIND-02")
    assert scoped["site"] == "WIND-02"
    assert scoped["rollup"]["sites"] == 1
    assert scoped["rollup"]["turbines"] == 1
    assert [t["turbine"] for t in scoped["turbines"]] == ["WT-02-01"]
    assert [s["site"] for s in scoped["by_site"]] == ["WIND-02"]
    assert tband(scoped, "WT-02-01", "6-9")["peer_turbines"] == 0
    assert scoped["underperformers"] == []
    other = perf(run, 0, 0, "--site", "WIND-01")
    assert other["rollup"]["judged_turbine_bands"] == 4
    assert other["rollup"]["generation_wh"] == 960_000


def test_by_site_rollup_weights_by_rated_days(run: Runner) -> None:
    fleet(run, [240, 240], site_code="WIND-01")
    fleet(run, [[480, 480]], winds=["8", "8"], site_code="WIND-02", rated_kws=["200"])
    report = perf(run, 0, 1, expect=1)
    first = site_row(report, "WIND-01")
    assert first["turbine_days"] == 4
    assert first["assessable_turbine_days"] == 2
    assert first["partial_turbine_days"] == 2
    assert first["generation_wh"] == 480_000
    assert first["capacity_factor_bp"] == 1000
    second = site_row(report, "WIND-02")
    assert second["turbines"] == 1
    assert second["rated_w"] == 200_000
    assert second["assessable_turbine_days"] == 2
    assert second["generation_wh"] == 960_000
    assert second["capacity_factor_bp"] == 1000
    assert report["rollup"]["capacity_factor_bp"] == 1000
    assert report["partial"] is True


def test_solar_site_without_turbines_is_quiet_in_fleet(run: Runner) -> None:
    fleet(run, [240])
    add_site(run, "SOL-01", kind="solar", station_kind="pyranometer")
    report = perf(run, 0, 0)
    assert report["partial"] is False
    assert report["rollup"]["sites"] == 2
    assert report["rollup"]["turbines"] == 1
    solar = site_row(report, "SOL-01")
    assert solar["site_kind"] == "solar"
    assert solar["turbines"] == 0
    assert solar["rated_w"] == 0
    assert solar["generation_wh"] is None
    assert solar["capacity_factor_bp"] is None
    assert solar["partial"] is False


def test_site_filter_without_turbines_is_partial(run: Runner) -> None:
    add_site(run, "SOL-01", kind="solar", station_kind="pyranometer")
    report = perf(run, 0, 2, "--site", "SOL-01", expect=1)
    assert report["partial"] is True
    assert report["attention_required"] is True
    assert report["turbines"] == []
    assert report["turbine_days"] == []
    assert report["turbine_bands"] == []
    rollup = report["rollup"]
    assert rollup["turbines"] == 0
    assert rollup["turbine_days"] == 0
    assert rollup["generation_wh"] is None
    assert rollup["assessable_generation_wh"] is None
    assert rollup["capacity_factor_bp"] is None
    assert rollup["mean_capacity_factor_bp"] is None
    assert rollup["mean_wind_ms_milli"] is None
    assert all(b["turbines"] == 0 for b in report["bands"])


def test_empty_fleet_is_partial(run: Runner) -> None:
    report = perf(run, 0, 0, expect=1)
    assert report["partial"] is True
    assert report["rollup"]["sites"] == 0
    assert report["by_site"] == []
    assert report["worst"] == []


@pytest.mark.parametrize(
    ("status", "included"),
    [
        ("planned", False),
        ("installed", True),
        ("operating", True),
        ("maintenance", True),
        ("faulted", True),
        ("curtailed", True),
        ("decommissioned", False),
    ],
)
def test_turbine_status_scope(run: Runner, status: str, included: bool) -> None:
    station = add_site(run)
    meter = add_turbine(run, "WIND-01", "WT-01", status=status)
    observe(run, station, 0)
    readings(run, meter, [(0, 0), (1, 240)])
    report = perf(run, 0, 0, expect=0 if included else 1)
    assert report["rollup"]["turbines"] == (1 if included else 0)
    if included:
        assert turbine(report, "WT-01")["status"] == status
        assert tday(report, "WT-01", 0)["assessable"] is True
    else:
        assert report["turbines"] == []
        assert report["partial"] is True


def test_non_turbine_assets_are_ignored(run: Runner) -> None:
    station = add_site(run, kind="hybrid", station_kind="combined")
    meter = add_turbine(run, "WIND-01", "WT-01")
    solar_meter = add_turbine(run, "WIND-01", "PV-01", kind="solar_array")
    add_turbine(run, "WIND-01", "BAT-01", kind="battery", meter=False)
    observe(run, station, 0)
    readings(run, meter, [(0, 0), (1, 240)])
    readings(run, solar_meter, [(0, 0), (1, 960)])
    report = perf(run, 0, 0)
    assert [t["turbine"] for t in report["turbines"]] == ["WT-01"]
    assert report["rollup"]["generation_wh"] == 240_000
    assert report["rollup"]["intervals"] == 1
    assert site_row(report, "WIND-01")["site_kind"] == "hybrid"


def test_unmetered_turbine_is_partial_and_not_a_peer(run: Runner) -> None:
    station = add_site(run)
    observe(run, station, 0)
    for index in range(1, 6):
        code = f"WT-{index:02d}"
        meter = add_turbine(run, "WIND-01", code, meter=index < 5)
        if index < 5:
            readings(run, meter, [(0, 0), (1, 120 if index == 4 else 240)])
    report = perf(run, 0, 0, expect=1)
    entry = tday(report, "WT-05", 0)
    assert entry["metered"] is False
    assert entry["generation_wh"] is None
    assert entry["capacity_factor_bp"] is None
    assert entry["generation_coverage_bp"] is None
    assert entry["partial_reasons"] == ["unmetered_turbine"]
    assert entry["assessable"] is False
    row = turbine(report, "WT-05")
    assert row["meters"] == 0
    assert row["generation_wh"] is None
    assert row["assessable_generation_wh"] is None
    assert row["capacity_factor_bp"] is None
    assert row["partial"] is True
    # The unmetered machine still has a wind band row, but no CF and
    # no place in the peer cohort judging WT-04.
    brow = tband(report, "WT-05", "6-9")
    assert brow["days"] == 1
    assert brow["assessable_days"] == 0
    assert brow["partial_days"] == 1
    assert brow["generation_wh"] is None
    assert brow["capacity_factor_bp"] is None
    assert brow["peer_turbines"] == 0
    weak = tband(report, "WT-04", "6-9")
    assert weak["peer_turbines"] == 3
    assert weak["underperforming"] is True
    assert report["rollup"]["unmetered_turbines"] == 1
    assert report["rollup"]["metered_turbines"] == 4
    assert site_row(report, "WIND-01")["unmetered_turbines"] == 1
    assert site_row(report, "WIND-01")["metered_rated_w"] == 400_000


def test_no_generation_intervals_is_partial(run: Runner) -> None:
    station = add_site(run)
    meter = add_turbine(run, "WIND-01", "WT-01")
    observe(run, station, 0)
    readings(run, meter, [(0, 0)])
    report = perf(run, 0, 0, expect=1)
    entry = tday(report, "WT-01", 0)
    assert entry["generation_wh"] is None
    assert entry["intervals"] == 0
    assert entry["generation_coverage_bp"] == 0
    assert entry["partial_reasons"] == [
        "no_generation_intervals",
        "generation_coverage_below_95pct",
    ]
    assert turbine(report, "WT-01")["generation_wh"] is None
    assert report["rollup"]["generation_wh"] is None
    assert report["rollup"]["intervals"] == 0


def test_spanning_interval_is_counted_never_prorated(run: Runner) -> None:
    station = add_site(run)
    meter = add_turbine(run, "WIND-01", "WT-01")
    observe(run, station, 0)
    observe(run, station, 1)
    # One 48-hour interval crossing the midnight between the days.
    readings(run, meter, [(0, 0), (2, 480)])
    report = perf(run, 0, 1, expect=1)
    first = tday(report, "WT-01", 0)
    assert first["generation_wh"] is None
    assert first["spanning_intervals"] == 0
    assert "no_generation_intervals" in first["partial_reasons"]
    second = tday(report, "WT-01", 1)
    assert second["generation_wh"] is None
    assert second["intervals"] == 0
    assert second["spanning_intervals"] == 1
    assert second["partial_reasons"] == [
        "no_generation_intervals",
        "spanning_intervals",
        "generation_coverage_below_95pct",
    ]
    assert report["rollup"]["spanning_intervals"] == 1
    assert report["rollup"]["generation_wh"] is None
    assert turbine(report, "WT-01")["assessable_days"] == 0


def test_interval_ending_at_midnight_closes_the_day(run: Runner) -> None:
    fleet(run, [[240, 240]], winds=["8", "8"])
    report = perf(run, 0, 1)
    assert [d["generation_wh"] for d in report["turbine_days"]] == [240_000, 240_000]
    assert all(d["assessable"] for d in report["turbine_days"])
    # The closing reading is not also an interval of the next day.
    assert report["rollup"]["intervals"] == 2
    assert report["rollup"]["spanning_intervals"] == 0


def test_estimated_reading_makes_interval_partial(run: Runner) -> None:
    station = add_site(run)
    meter = add_turbine(run, "WIND-01", "WT-01")
    observe(run, station, 0)
    observe(run, station, 1)
    readings(run, meter, [(0, 0)])
    readings(run, meter, [(1, 240)], quality="estimated")
    readings(run, meter, [(2, 480)])
    report = perf(run, 0, 1, expect=1)
    for offset in (0, 1):
        entry = tday(report, "WT-01", offset)
        assert entry["generation_wh"] == 240_000
        assert entry["partial_reasons"] == ["estimated_or_reset_intervals"]
        assert entry["assessable"] is False
    # Estimated generation is reported, never assessable.
    assert report["rollup"]["generation_wh"] == 480_000
    assert report["rollup"]["assessable_generation_wh"] is None
    assert band(report, "6-9")["generation_wh"] is None
    assert tband(report, "WT-01", "6-9")["total_generation_wh"] == 480_000


def test_reset_reading_makes_interval_partial(run: Runner) -> None:
    station = add_site(run)
    meter = add_turbine(run, "WIND-01", "WT-01")
    observe(run, station, 0)
    readings(run, meter, [(0, 5000)])
    reading_at(run, meter, f"{day(1)}T00:00:00Z", "240", reset=True)
    report = perf(run, 0, 0, expect=1)
    entry = tday(report, "WT-01", 0)
    assert entry["generation_wh"] == 240_000
    assert entry["partial_reasons"] == ["estimated_or_reset_intervals"]
    assert entry["assessable"] is False


@pytest.mark.parametrize(
    ("end_time", "coverage", "assessable"),
    [
        ("12:00:00", 5000, False),
        ("22:47:00", 9493, False),
        ("22:48:00", 9500, True),
        ("23:59:00", 9993, True),
    ],
)
def test_generation_coverage_threshold(
    run: Runner, end_time: str, coverage: int, assessable: bool
) -> None:
    station = add_site(run)
    meter = add_turbine(run, "WIND-01", "WT-01")
    observe(run, station, 0)
    readings(run, meter, [(0, 0)])
    reading_at(run, meter, f"{day(0)}T{end_time}Z", "240")
    report = perf(run, 0, 0, expect=0 if assessable else 1)
    entry = tday(report, "WT-01", 0)
    assert entry["generation_coverage_bp"] == coverage
    assert entry["assessable"] is assessable
    assert entry["generation_wh"] == 240_000
    if not assessable:
        assert entry["partial_reasons"] == ["generation_coverage_below_95pct"]


def test_multiple_meters_sum_and_union_coverage(run: Runner) -> None:
    station = add_site(run)
    meter = add_turbine(run, "WIND-01", "WT-01")
    ok(run, "meter add M-WT-01B --site WIND-01 --kind generation --asset WT-01")
    observe(run, station, 0)
    readings(run, meter, [(0, 0), (1, 120)])
    readings(run, "M-WT-01B", [(0, 0), (1, 120)])
    report = perf(run, 0, 0)
    entry = tday(report, "WT-01", 0)
    assert entry["generation_wh"] == 240_000
    assert entry["intervals"] == 2
    # Overlapping spans union to one day, not two.
    assert entry["generation_coverage_bp"] == 10_000
    assert entry["assessable"] is True
    assert turbine(report, "WT-01")["meters"] == 2


def test_meter_multiplier_scales_generation(run: Runner) -> None:
    station = add_site(run)
    meter = add_turbine(run, "WIND-01", "WT-01", multiplier="10")
    observe(run, station, 0)
    readings(run, meter, [(0, 0), (1, 24)])
    report = perf(run, 0, 0)
    assert tday(report, "WT-01", 0)["generation_wh"] == 240_000
    assert tday(report, "WT-01", 0)["capacity_factor_bp"] == 1000


def test_intervals_outside_period_are_ignored(run: Runner) -> None:
    station = add_site(run)
    meter = add_turbine(run, "WIND-01", "WT-01")
    for offset in (-1, 0, 1, 2):
        observe(run, station, offset)
    readings(run, meter, [(-1, 0), (0, 960), (1, 1200), (2, 2160), (3, 3120)])
    report = perf(run, 0, 1)
    assert [d["generation_wh"] for d in report["turbine_days"]] == [240_000, 960_000]
    assert report["rollup"]["generation_wh"] == 1_200_000
    assert report["rollup"]["intervals"] == 2
    assert report["rollup"]["observations"] == 2


def test_no_wind_station_is_partial(run: Runner) -> None:
    fleet(run, [240], station_kind=None)
    report = perf(run, 0, 0, expect=1)
    entry = tday(report, "WT-01", 0)
    assert entry["mean_wind_ms_milli"] is None
    assert entry["wind_band"] is None
    assert entry["observations"] == 0
    assert entry["expected_observations"] == 0
    assert entry["weather_completeness_bp"] is None
    assert entry["partial_reasons"] == ["no_wind_stations"]
    assert report["turbine_bands"] == []
    assert turbine(report, "WT-01")["bands"] == 0
    assert turbine(report, "WT-01")["mean_wind_ms_milli"] is None
    assert turbine(report, "WT-01")["generation_wh"] == 240_000


def test_station_without_observations_is_partial(run: Runner) -> None:
    station = add_site(run)
    meter = add_turbine(run, "WIND-01", "WT-01")
    readings(run, meter, [(0, 0), (1, 240)])
    report = perf(run, 0, 0, expect=1)
    entry = tday(report, "WT-01", 0)
    assert entry["observations"] == 0
    assert entry["expected_observations"] == 1
    assert entry["weather_completeness_bp"] == 0
    assert entry["partial_reasons"] == [
        "no_wind_observations",
        "weather_completeness_below_95pct",
    ]
    assert station == "WS-WIND-01"


@pytest.mark.parametrize("kind", ["met_mast", "anemometer", "combined"])
def test_wind_station_kinds_are_clean(run: Runner, kind: str) -> None:
    fleet(run, [240], station_kind=kind)
    report = perf(run, 0, 0)
    assert tday(report, "WT-01", 0)["assessable"] is True


def test_pyranometer_station_does_not_measure_wind(run: Runner) -> None:
    station = add_site(run, kind="hybrid", station_kind="pyranometer")
    meter = add_turbine(run, "WIND-01", "WT-01")
    status, payload, _ = run(
        "weather",
        "observe",
        "OBS-PYR-0",
        "--station",
        station,
        "--at",
        f"{day(0)}T12:00:00Z",
        "--irradiance-wm2",
        "400",
    )
    assert status == 0, payload
    readings(run, meter, [(0, 0), (1, 240)])
    report = perf(run, 0, 0, expect=1)
    entry = tday(report, "WT-01", 0)
    assert entry["partial_reasons"] == ["no_wind_stations"]
    assert entry["observations"] == 0
    assert report["rollup"]["observations"] == 0


def test_retired_station_is_excluded(run: Runner) -> None:
    station = add_site(run)
    meter = add_turbine(run, "WIND-01", "WT-01")
    observe(run, station, 0)
    readings(run, meter, [(0, 0), (1, 240)])
    ok(run, f"weather station-status {station} retired")
    report = perf(run, 0, 0, expect=1)
    entry = tday(report, "WT-01", 0)
    assert entry["partial_reasons"] == ["no_wind_stations"]
    assert entry["observations"] == 0


def test_suspect_wind_is_excluded_and_partial(run: Runner) -> None:
    station = add_site(run, interval="43200")
    meter = add_turbine(run, "WIND-01", "WT-01")
    observe(run, station, 0, wind="8", code="OBS-A", at=f"{day(0)}T06:00:00Z")
    observe(run, station, 0, wind="40", quality="suspect", code="OBS-B", at=f"{day(0)}T18:00:00Z")
    readings(run, meter, [(0, 0), (1, 240)])
    report = perf(run, 0, 0, expect=1)
    entry = tday(report, "WT-01", 0)
    assert entry["mean_wind_ms_milli"] == 8000
    assert entry["wind_max_ms_milli"] == 8000
    assert entry["wind_band"] == "6-9"
    assert entry["observations"] == 2
    assert entry["suspect_observations"] == 1
    assert entry["partial_reasons"] == ["suspect_observations"]
    assert report["rollup"]["suspect_observations"] == 1


def test_suspect_only_wind_has_no_band(run: Runner) -> None:
    station = add_site(run)
    meter = add_turbine(run, "WIND-01", "WT-01")
    observe(run, station, 0, wind="8", quality="suspect")
    readings(run, meter, [(0, 0), (1, 240)])
    report = perf(run, 0, 0, expect=1)
    entry = tday(report, "WT-01", 0)
    assert entry["mean_wind_ms_milli"] is None
    assert entry["wind_band"] is None
    assert entry["partial_reasons"] == ["suspect_observations", "missing_wind_speed"]
    assert report["turbine_bands"] == []


def test_estimated_wind_is_included_and_partial(run: Runner) -> None:
    station = add_site(run)
    meter = add_turbine(run, "WIND-01", "WT-01")
    observe(run, station, 0, wind="8", quality="estimated")
    readings(run, meter, [(0, 0), (1, 240)])
    report = perf(run, 0, 0, expect=1)
    entry = tday(report, "WT-01", 0)
    assert entry["mean_wind_ms_milli"] == 8000
    assert entry["estimated_observations"] == 1
    assert entry["partial_reasons"] == ["estimated_observations"]
    assert tband(report, "WT-01", "6-9")["assessable_days"] == 0
    assert report["rollup"]["estimated_observations"] == 1


def test_weather_completeness_threshold(run: Runner) -> None:
    # 4320-second interval expects 20 samples; 19 is exactly 95%.
    station = add_site(run, interval="4320")
    meter = add_turbine(run, "WIND-01", "WT-01")
    for index in range(19):
        hour, minute = divmod(index * 72, 60)
        observe(
            run,
            station,
            0,
            wind="8",
            code=f"OBS-{index:02d}",
            at=f"{day(0)}T{hour:02d}:{minute:02d}:00Z",
        )
    readings(run, meter, [(0, 0), (1, 240)])
    report = perf(run, 0, 0)
    entry = tday(report, "WT-01", 0)
    assert entry["observations"] == 19
    assert entry["expected_observations"] == 20
    assert entry["weather_completeness_bp"] == 9500
    assert entry["assessable"] is True


def test_weather_completeness_below_threshold(run: Runner) -> None:
    station = add_site(run, interval="3600")
    meter = add_turbine(run, "WIND-01", "WT-01")
    observe(run, station, 0, wind="8")
    readings(run, meter, [(0, 0), (1, 240)])
    report = perf(run, 0, 0, expect=1)
    entry = tday(report, "WT-01", 0)
    assert entry["expected_observations"] == 24
    assert entry["weather_completeness_bp"] == 417
    assert entry["partial_reasons"] == ["weather_completeness_below_95pct"]
    assert entry["mean_wind_ms_milli"] == 8000


def test_multiple_stations_pool_wind(run: Runner) -> None:
    station = add_site(run)
    ok(
        run,
        "weather station-add WS-01B --site WIND-01 --kind met_mast" " --interval-seconds 86400",
    )
    meter = add_turbine(run, "WIND-01", "WT-01")
    observe(run, station, 0, wind="6")
    observe(run, "WS-01B", 0, wind="10")
    readings(run, meter, [(0, 0), (1, 240)])
    report = perf(run, 0, 0)
    entry = tday(report, "WT-01", 0)
    assert entry["mean_wind_ms_milli"] == 8000
    assert entry["wind_max_ms_milli"] == 10_000
    assert entry["observations"] == 2
    assert entry["expected_observations"] == 2
    assert entry["assessable"] is True


def test_one_silent_station_halves_completeness(run: Runner) -> None:
    station = add_site(run)
    ok(
        run,
        "weather station-add WS-01B --site WIND-01 --kind met_mast" " --interval-seconds 86400",
    )
    meter = add_turbine(run, "WIND-01", "WT-01")
    observe(run, station, 0, wind="8")
    readings(run, meter, [(0, 0), (1, 240)])
    report = perf(run, 0, 0, expect=1)
    entry = tday(report, "WT-01", 0)
    assert entry["observations"] == 1
    assert entry["expected_observations"] == 2
    assert entry["weather_completeness_bp"] == 5000
    assert entry["mean_wind_ms_milli"] == 8000
    assert entry["partial_reasons"] == ["weather_completeness_below_95pct"]


def test_non_wind_observations_do_not_count(run: Runner) -> None:
    station = add_site(run, station_kind="combined")
    meter = add_turbine(run, "WIND-01", "WT-01")
    observe(run, station, 0, wind="8", code="OBS-WIND", at=f"{day(0)}T06:00:00Z")
    observe(
        run,
        station,
        0,
        wind=None,
        temp="20",
        quality="suspect",
        code="OBS-TEMP",
        at=f"{day(0)}T18:00:00Z",
    )
    readings(run, meter, [(0, 0), (1, 240)])
    report = perf(run, 0, 0)
    entry = tday(report, "WT-01", 0)
    assert entry["observations"] == 1
    assert entry["suspect_observations"] == 0
    assert entry["assessable"] is True
    assert report["rollup"]["observations"] == 1


def test_underperformer_in_two_bands_summarises(run: Runner) -> None:
    fleet(
        run,
        [[240, 480]] * 4 + [[120, 120]],
        winds=["8", "15"],
    )
    report = perf(run, 0, 1, expect=1)
    assert [r["band"] for r in report["underperformers"]] == ["12-25", "6-9"]
    ratios = [r["peer_ratio_bp"] for r in report["underperformers"]]
    assert ratios == [2500, 5000]
    row = turbine(report, "WT-05")
    assert row["underperforming_bands"] == 2
    assert row["judged_bands"] == 2
    assert row["worst_peer_ratio_bp"] == 2500
    assert row["shortfall_wh"] == 360_000 + 120_000
    assert row["capacity_factor_bp"] == 500
    assert report["rollup"]["underperforming_turbine_bands"] == 2
    assert report["rollup"]["underperforming_turbines"] == 1
    assert report["rollup"]["shortfall_wh"] == 480_000
    assert band(report, "12-25")["underperforming_turbines"] == 1
    assert band(report, "6-9")["underperforming_turbines"] == 1


def test_worst_bands_limit_and_tie_order(run: Runner) -> None:
    fleet(run, [240, 240, 240, 240, 120, 60])
    report = perf(run, 0, 0, "--worst-bands", "3", expect=1)
    assert report["worst_bands_limit"] == 3
    assert [(w["rank"], w["turbine"]) for w in report["worst"]] == [
        (1, "WT-06"),
        (2, "WT-05"),
        (3, "WT-01"),
    ]
    assert [r["turbine"] for r in report["underperformers"]] == ["WT-06", "WT-05"]
    full = perf(run, 0, 0, "--worst-bands", "366", expect=1)
    assert len(full["worst"]) == 6
    assert [w["turbine"] for w in full["worst"][2:]] == [
        "WT-01",
        "WT-02",
        "WT-03",
        "WT-04",
    ]


def test_partial_day_excluded_from_band_and_turbine_figures(run: Runner) -> None:
    station = add_site(run)
    meter = add_turbine(run, "WIND-01", "WT-01")
    observe(run, station, 0, wind="8")
    observe(run, station, 1, wind="8", quality="estimated")
    readings(run, meter, [(0, 0), (1, 240), (2, 720)])
    report = perf(run, 0, 1, expect=1)
    brow = tband(report, "WT-01", "6-9")
    assert brow["days"] == 2
    assert brow["assessable_days"] == 1
    assert brow["partial_days"] == 1
    assert brow["generation_wh"] == 240_000
    assert brow["total_generation_wh"] == 720_000
    assert brow["capacity_factor_bp"] == 1000
    assert brow["mean_wind_ms_milli"] == 8000
    row = turbine(report, "WT-01")
    assert row["generation_wh"] == 720_000
    assert row["assessable_generation_wh"] == 240_000
    assert row["capacity_factor_bp"] == 1000
    assert row["partial"] is True
    assert band(report, "6-9")["turbine_days"] == 2
    assert band(report, "6-9")["partial_turbine_days"] == 1
    assert band(report, "6-9")["generation_wh"] == 240_000
    assert site_row(report, "WIND-01")["generation_wh"] == 720_000
    assert site_row(report, "WIND-01")["assessable_generation_wh"] == 240_000
    assert report["rollup"]["generation_wh"] == 720_000
    assert report["rollup"]["assessable_generation_wh"] == 240_000


def test_zero_generation_fleet_is_not_judged(run: Runner) -> None:
    fleet(run, [0, 0, 0, 0])
    report = perf(run, 0, 0)
    assert report["partial"] is False
    assert report["rollup"]["capacity_factor_bp"] == 0
    assert report["rollup"]["judged_turbine_bands"] == 0
    for row in report["turbine_bands"]:
        assert row["capacity_factor_bp"] == 0
        assert row["peer_turbines"] == 3
        assert row["peer_median_capacity_factor_bp"] == 0
        assert row["peer_ratio_bp"] is None
        assert row["judged"] is False
        assert row["underperforming"] is False
    assert report["worst"] == []


def test_generation_above_rated_capacity_factor(run: Runner) -> None:
    fleet(run, [3000, 3000, 3000, 3000, 2400])
    report = perf(run, 0, 0)
    assert tday(report, "WT-01", 0)["capacity_factor_bp"] == 12_500
    row = tband(report, "WT-05", "6-9")
    assert row["capacity_factor_bp"] == 10_000
    assert row["peer_median_capacity_factor_bp"] == 12_500
    assert row["peer_ratio_bp"] == 8000
    assert row["underperforming"] is False
    assert row["expected_generation_wh"] == 3_000_000
    assert row["shortfall_wh"] == 600_000


def test_combined_partial_reasons_are_all_reported(run: Runner) -> None:
    station = add_site(run, interval="3600")
    meter = add_turbine(run, "WIND-01", "WT-01")
    observe(run, station, 0, wind="8", quality="estimated")
    readings(run, meter, [(0, 0)])
    readings(run, meter, [(1, 240)], quality="estimated")
    report = perf(run, 0, 0, expect=1)
    entry = tday(report, "WT-01", 0)
    assert entry["partial_reasons"] == [
        "estimated_or_reset_intervals",
        "estimated_observations",
        "weather_completeness_below_95pct",
    ]
    assert entry["assessable"] is False
    assert report["attention_required"] is True


def test_long_clean_period_stays_clean(run: Runner) -> None:
    fleet(run, [[240] * 60] * 4, winds=["8"] * 60)
    report = perf(run, 0, 59)
    assert report["period_days"] == 60
    assert report["rollup"]["assessable_turbine_days"] == 240
    assert report["rollup"]["generation_wh"] == 240 * 240_000
    assert report["rollup"]["capacity_factor_bp"] == 1000
    assert report["rollup"]["judged_turbine_bands"] == 4
    assert report["underperformers"] == []
    assert all(w["peer_ratio_bp"] == 10_000 for w in report["worst"])


def test_leap_day_and_month_boundary(run: Runner) -> None:
    station = add_site(run)
    meter = add_turbine(run, "WIND-01", "WT-01")
    for offset, stamp in enumerate(("2028-02-28", "2028-02-29", "2028-03-01")):
        observe(run, station, offset, at=f"{stamp}T12:00:00Z")
    for stamp, cumulative in (
        ("2028-02-28", "0"),
        ("2028-02-29", "240"),
        ("2028-03-01", "480"),
        ("2028-03-02", "720"),
    ):
        reading_at(run, meter, f"{stamp}T00:00:00Z", cumulative)
    report = report_payload(
        run, "turbine_performance", "turbine performance --from 2028-02-28 --to 2028-03-01"
    )
    assert report["period_days"] == 3
    assert [d["date"] for d in report["turbine_days"]] == [
        "2028-02-28",
        "2028-02-29",
        "2028-03-01",
    ]
    assert report["rollup"]["assessable_turbine_days"] == 3


@pytest.mark.parametrize(
    ("argv", "code"),
    [
        ("turbine performance --from 2026-06-02 --to 2026-06-01", "bad_period"),
        ("turbine performance --from 2026-13-01 --to 2026-06-01", "bad_date"),
        ("turbine performance --from 2026-06-01 --to not-a-date", "bad_date"),
        ("turbine performance --from 2026-06-01T00:00:00Z --to 2026-06-01", "bad_date"),
        (
            "turbine performance --from 2026-06-01 --to 2026-06-01 --site NOPE-01",
            "site_not_found",
        ),
        (
            "turbine performance --from 2026-06-01 --to 2026-06-01" " --min-peer-ratio-percent 0",
            "bad_threshold",
        ),
        (
            "turbine performance --from 2026-06-01 --to 2026-06-01"
            " --min-peer-ratio-percent 100.01",
            "bad_threshold",
        ),
        (
            "turbine performance --from 2026-06-01 --to 2026-06-01" " --min-peer-ratio-percent -5",
            "bad_threshold",
        ),
        (
            "turbine performance --from 2026-06-01 --to 2026-06-01 --min-peers 0",
            "min_peers_out_of_range",
        ),
        (
            "turbine performance --from 2026-06-01 --to 2026-06-01 --min-peers 1001",
            "min_peers_out_of_range",
        ),
        (
            "turbine performance --from 2026-06-01 --to 2026-06-01 --worst-bands 0",
            "worst_bands_out_of_range",
        ),
        (
            "turbine performance --from 2026-06-01 --to 2026-06-01 --worst-bands 367",
            "worst_bands_out_of_range",
        ),
        ("turbine performance --from 2020-01-01 --to 2031-01-01", "period_too_long"),
        (
            "turbine performance --from 2026-06-01 --to 2026-06-01"
            " --min-peer-ratio-percent eighty",
            "not_a_number",
        ),
        (
            "turbine performance --from 2026-06-01 --to 2026-06-01"
            " --min-peer-ratio-percent 80.123",
            "fractional_unit",
        ),
    ],
)
def test_validation_errors(run: Runner, argv: str, code: str) -> None:
    status, found = err_status(run, argv)
    assert found == code
    assert status in (1, 2)


def test_unknown_site_error_code(run: Runner) -> None:
    assert (
        err(run, "turbine performance --from 2026-06-01 --to 2026-06-01 --site NOPE-01")
        == "site_not_found"
    )


@pytest.mark.parametrize(
    "argv",
    [
        ("turbine", "performance", "--to", "2026-06-01"),
        ("turbine", "performance", "--from", "2026-06-01"),
        (
            "turbine",
            "performance",
            "--from",
            "2026-06-01",
            "--to",
            "2026-06-01",
            "--min-peers",
            "three",
        ),
        (
            "turbine",
            "performance",
            "--from",
            "2026-06-01",
            "--to",
            "2026-06-01",
            "--worst-bands",
            "1.5",
        ),
    ],
)
def test_malformed_arguments_are_refused(run: Runner, argv: tuple[str, ...]) -> None:
    with pytest.raises(SystemExit):
        run(*argv)


def test_invalid_site_code_is_refused(run: Runner) -> None:
    status, payload, _ = run(
        "turbine",
        "performance",
        "--from",
        "2026-06-01",
        "--to",
        "2026-06-01",
        "--site",
        "bad code!",
    )
    assert status in (1, 2)
    assert payload["error"] == "bad_code"  # type: ignore[index]


def test_text_output_names_underperformer(run: Runner) -> None:
    fleet(run, [240, 240, 240, 240, 120])
    status, _payload, text = run(
        "turbine",
        "performance",
        "--from",
        "2026-06-01",
        "--to",
        "2026-06-01",
        as_json=False,
    )
    assert status == 1
    assert "turbine performance 2026-06-01..2026-06-01" in text
    assert "5/5 assessable turbine-days" in text
    assert "1 underperforming turbines" in text
    assert "WT-05" in text
    assert "6-9" in text
    assert "120000" in text


def test_text_output_clean_fleet(run: Runner) -> None:
    fleet(run, [240, 240, 240, 240])
    status, _payload, text = run(
        "turbine",
        "performance",
        "--from",
        "2026-06-01",
        "--to",
        "2026-06-01",
        as_json=False,
    )
    assert status == 0
    assert "0 underperforming turbines" in text
    assert "partial False" in text


def test_report_is_read_only_and_repeatable(run: Runner) -> None:
    fleet(run, [[240, 240]] * 4 + [[120, 120]], winds=["8", "8"])
    first = perf(run, 0, 1, expect=1)
    second = perf(run, 0, 1, expect=1)
    assert first == second
    status, payload, _ = run("weather", "observations", "--site", "WIND-01")
    assert status == 0
    assert payload["count"] == 2  # type: ignore[index]
    status, payload, _ = run("meter", "list", "--site", "WIND-01")
    assert status == 0
    assert payload["count"] == 5  # type: ignore[index]
    status, payload, _ = run("asset", "list", "--site", "WIND-01")
    assert status == 0
    assert payload["count"] == 5  # type: ignore[index]


def test_read_needs_no_writer_actor(run: Runner) -> None:
    fleet(run, [240])
    status, payload, _ = run(
        "turbine",
        "performance",
        "--from",
        "2026-06-01",
        "--to",
        "2026-06-01",
        actor="viewer",
    )
    assert status == 0
    assert payload["turbine_performance"]["rollup"]["turbines"] == 1  # type: ignore[index]


@pytest.mark.parametrize(
    ("generation", "cf_bp"),
    [(12, 50), (13, 54), (15, 63), (240, 1000), (241, 1004), (243, 1013)],
)
def test_capacity_factor_rounding_is_half_up(run: Runner, generation: int, cf_bp: int) -> None:
    fleet(run, [generation])
    report = perf(run, 0, 0)
    assert tday(report, "WT-01", 0)["capacity_factor_bp"] == cf_bp
    assert turbine(report, "WT-01")["capacity_factor_bp"] == cf_bp


def test_mean_wind_rounding_is_half_up(run: Runner) -> None:
    station = add_site(run)
    ok(
        run,
        "weather station-add WS-01B --site WIND-01 --kind met_mast" " --interval-seconds 86400",
    )
    meter = add_turbine(run, "WIND-01", "WT-01")
    observe(run, station, 0, wind="8.001")
    observe(run, "WS-01B", 0, wind="8.002")
    readings(run, meter, [(0, 0), (1, 240)])
    report = perf(run, 0, 0)
    entry = tday(report, "WT-01", 0)
    assert entry["mean_wind_ms_milli"] == 8002
    assert entry["wind_max_ms_milli"] == 8002
    assert entry["wind_band"] == "6-9"


def test_suspended_site_still_reports_its_turbines(run: Runner) -> None:
    fleet(run, [240])
    ok(run, "site status WIND-01 commissioning")
    ok(run, "site status WIND-01 operating")
    ok(run, "site status WIND-01 suspended")
    report = perf(run, 0, 0)
    assert site_row(report, "WIND-01")["site_status"] == "suspended"
    assert tday(report, "WT-01", 0)["assessable"] is True


@pytest.mark.parametrize(
    ("percent", "flagged"),
    [("10", 0), ("25", 0), ("50", 1), ("75", 2), ("90", 3), ("100", 4)],
)
def test_threshold_sweep_is_monotonic(run: Runner, percent: str, flagged: int) -> None:
    # Peer ratios 11111 (x4), 9000, 8000, 6000, 4000 bp.
    fleet(run, [240, 240, 240, 240, 216, 192, 144, 96])
    report = perf(
        run,
        0,
        0,
        "--min-peer-ratio-percent",
        percent,
        expect=1 if flagged else 0,
    )
    assert report["rollup"]["underperforming_turbine_bands"] == flagged
    assert report["rollup"]["underperforming_turbines"] == flagged
    assert len(report["underperformers"]) == flagged


def test_generated_fleet_peer_arithmetic(run: Runner) -> None:
    """Two sites, eight turbines, a fortnight of generated wind.

    Expected turbine-band capacity factors, peer medians, ratios,
    expected generation and shortfalls are recomputed here from the
    generated inputs with exact fractions, independently of the
    report's own arithmetic.
    """
    factors = [100, 95, 90, 50]
    expected_days: list[dict] = []  # type: ignore[type-arg]
    for site_index in range(2):
        site_code = f"WIND-0{site_index + 1}"
        winds: list[str] = []
        generations: list[list[int]] = [[] for _ in factors]
        for offset in range(14):
            wind = 1 + ((offset * 7 + site_index * 5) % 20)
            winds.append(str(wind))
            base = min(2000, wind * wind * 6)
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
            for index, factor in enumerate(factors):
                generation = base * factor // 100
                generations[index].append(generation)
                code = f"WT-{index + 1:02d}" if site_index == 0 else f"WT-02-{index + 1:02d}"
                expected_days.append(
                    {
                        "turbine": code,
                        "site": site_code,
                        "date": day(offset),
                        "wind": wind,
                        "generation": generation,
                        "band": label,
                    }
                )
        fleet(run, generations, winds=winds, site_code=site_code)
    # Aggregate expected turbine-band rows.
    expected_bands: dict[tuple[str, str], dict] = {}  # type: ignore[type-arg]
    for entry in expected_days:
        key = (entry["turbine"], entry["band"])
        row = expected_bands.setdefault(
            key,
            {
                "turbine": entry["turbine"],
                "site": entry["site"],
                "band": entry["band"],
                "days": 0,
                "generation": 0,
                "wind_total": 0,
            },
        )
        row["days"] += 1
        row["generation"] += entry["generation"]
        row["wind_total"] += entry["wind"] * 1000
    for row in expected_bands.values():
        row["cf"] = _half_up(Fraction(row["generation"] * 10_000, 2400 * row["days"]))
    for row in expected_bands.values():
        peers = [
            other["cf"]
            for other in expected_bands.values()
            if other is not row and other["band"] == row["band"]
        ]
        row["peers"] = len(peers)
        row["median"] = _median(peers) if len(peers) >= 3 else None
        row["ratio"] = (
            _half_up(Fraction(row["cf"] * 10_000, row["median"])) if row["median"] else None
        )
        row["expected_wh"] = (
            _half_up(Fraction(row["median"] * 240_000 * row["days"], 1000))
            if row["ratio"] is not None
            else None
        )
        row["shortfall"] = (
            max(0, row["expected_wh"] - row["generation"] * 1000)
            if row["expected_wh"] is not None
            else None
        )
        row["under"] = row["ratio"] is not None and row["ratio"] < 8000
    flagged = [row for row in expected_bands.values() if row["under"]]
    report = perf(run, 0, 13, expect=1 if flagged else 0)
    assert report["partial"] is False
    assert report["rollup"]["turbines"] == 8
    assert report["rollup"]["turbine_days"] == 112
    assert report["rollup"]["assessable_turbine_days"] == 112
    assert report["rollup"]["generation_wh"] == (sum(e["generation"] for e in expected_days) * 1000)
    assert report["rollup"]["rated_w_days"] == 112 * 100_000
    assert report["rollup"]["underperforming_turbine_bands"] == len(flagged)
    assert report["rollup"]["underperforming_turbines"] == len({row["turbine"] for row in flagged})
    assert report["rollup"]["shortfall_wh"] == sum(
        row["shortfall"] or 0 for row in expected_bands.values()
    )
    assert {(r["turbine"], r["band"]) for r in report["underperformers"]} == {
        (row["turbine"], row["band"]) for row in flagged
    }
    got_days = {(d["turbine"], d["date"]): d for d in report["turbine_days"]}
    for entry in expected_days:
        got = got_days[(entry["turbine"], entry["date"])]
        assert got["site"] == entry["site"]
        assert got["wind_band"] == entry["band"]
        assert got["mean_wind_ms_milli"] == entry["wind"] * 1000
        assert got["generation_wh"] == entry["generation"] * 1000
        assert got["capacity_factor_bp"] == _half_up(Fraction(entry["generation"] * 10_000, 2400))
        assert got["assessable"] is True
    assert len(report["turbine_bands"]) == len(expected_bands)
    for row in expected_bands.values():
        got = tband(report, row["turbine"], row["band"])
        assert got["site"] == row["site"]
        assert got["days"] == row["days"]
        assert got["assessable_days"] == row["days"]
        assert got["generation_wh"] == row["generation"] * 1000
        assert got["capacity_factor_bp"] == row["cf"]
        assert got["mean_wind_ms_milli"] == _half_up(Fraction(row["wind_total"], row["days"]))
        assert got["peer_turbines"] == row["peers"]
        assert got["peer_median_capacity_factor_bp"] == row["median"]
        assert got["peer_ratio_bp"] == row["ratio"]
        assert got["expected_generation_wh"] == row["expected_wh"]
        assert got["shortfall_wh"] == row["shortfall"]
        assert got["underperforming"] is row["under"]
    for label in ("<3", "3-6", "6-9", "9-12", "12-25", ">=25"):
        members = [e for e in expected_days if e["band"] == label]
        brow = band(report, label)
        assert brow["assessable_turbine_days"] == len(members)
        assert brow["generation_wh"] == (
            sum(e["generation"] for e in members) * 1000 if members else None
        )
        band_cfs = [row["cf"] for row in expected_bands.values() if row["band"] == label]
        assert brow["turbines"] == len(band_cfs)
        assert brow["median_turbine_capacity_factor_bp"] == (
            _median(band_cfs) if band_cfs else None
        )
    # Worst list is the judged rows in ascending peer-ratio order.
    judged = sorted(
        (row for row in expected_bands.values() if row["ratio"] is not None),
        key=lambda row: (row["ratio"], row["cf"], row["turbine"]),
    )
    assert [(w["turbine"], w["band"]) for w in report["worst"]] == [
        (row["turbine"], row["band"]) for row in judged[:5]
    ]


def test_generated_wind_sweep_band_counts(run: Runner) -> None:
    winds = [str(1 + (offset * 3) % 28) for offset in range(30)]
    fleet(run, [[int(w) * 24 for w in winds]], winds=winds)
    report = perf(run, 0, 29)
    assert report["rollup"]["assessable_turbine_days"] == 30
    for label, low, high in (
        ("<3", 0, 3),
        ("3-6", 3, 6),
        ("6-9", 6, 9),
        ("9-12", 9, 12),
        ("12-25", 12, 25),
        (">=25", 25, 10**9),
    ):
        members = [int(w) for w in winds if low <= int(w) < high]
        brow = band(report, label)
        assert brow["assessable_turbine_days"] == len(members)
        if members:
            # Generation is wind * 24 kWh, so CF is wind * 100 bp.
            assert brow["capacity_factor_bp"] == _half_up(
                Fraction(sum(members) * 100, len(members))
            )
            assert brow["mean_wind_ms_milli"] == _half_up(
                Fraction(sum(members) * 1000, len(members))
            )
