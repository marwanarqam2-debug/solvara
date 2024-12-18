"""Asset degradation trend: monthly capacity factor and exact slope.

Everything is seeded through the CLI entry point (site/asset/meter/
reading lifecycle).  Monthly readings taken on the first of the
month close the month just ended, so a clean series is seeded as a
baseline reading at the window start plus one reading per month
boundary, each cumulative step sized for an exact target capacity
factor in basis points.

The oracle in this module recomputes capacity factors and the
least-squares slope with ``Fraction`` arithmetic independently of
the implementation, so generated scenarios pin the exact fraction,
not just the rounded headline.
"""

from __future__ import annotations

import calendar
import random
from datetime import date
from fractions import Fraction

import pytest

from solvara.cli_mutating import MUTATING
from tests.conftest import Runner

FROM = "2026-01-01"
TO = "2026-05-01"  # Jan..Apr 2026 buckets

_STATUS_PATHS = {
    "planned": (),
    "installed": ("installed",),
    "operating": ("installed", "operating"),
    "maintenance": ("installed", "maintenance"),
    "faulted": ("installed", "operating", "faulted"),
    "curtailed": ("installed", "operating", "curtailed"),
    "decommissioned": ("decommissioned",),
}


def degradation(
    run: Runner, from_on: str = FROM, to_on: str = TO, *extra: str
) -> tuple[int, dict, str]:  # type: ignore[type-arg]
    status, payload, text = run("asset", "degradation", "--from", from_on, "--to", to_on, *extra)
    report = (
        payload["asset_degradation"]
        if isinstance(payload, dict) and "asset_degradation" in payload
        else {}
    )
    return status, report, text


def item(report: dict, asset: str) -> dict:  # type: ignore[type-arg]
    return next(entry for entry in report["assets"] if entry["asset"] == asset)


def kind_row(report: dict, kind: str) -> dict:  # type: ignore[type-arg]
    return next(entry for entry in report["by_kind"] if entry["kind"] == kind)


def month_of(entry: dict, month: str) -> dict:  # type: ignore[type-arg]
    return next(m for m in entry["months"] if m["month"] == month)


def add_site(run: Runner, code: str = "SITE-01", *, kind: str = "hybrid") -> None:
    status, payload, _ = run(
        "site", "add", code, "--name", code, "--kind", kind, "--grid-limit-kw", "10000"
    )
    assert status == 0, payload


def add_asset(
    run: Runner,
    code: str,
    *,
    site: str = "SITE-01",
    kind: str = "solar_array",
    rated_kw: int = 100,
    status: str = "operating",
) -> None:
    argv = [
        "asset",
        "add",
        code,
        "--site",
        site,
        "--kind",
        kind,
        "--name",
        code,
        "--rated-kw",
        str(rated_kw),
    ]
    if kind == "battery":
        argv += ["--capacity-kwh", "200"]
    assert run(*argv)[0] == 0, argv
    for step in _STATUS_PATHS[status]:
        assert run("asset", "status", code, step)[0] == 0, (code, step)


def add_meter(
    run: Runner,
    code: str,
    asset: str,
    *,
    site: str = "SITE-01",
    kind: str = "generation",
    multiplier: int = 1,
) -> None:
    argv = ["meter", "add", code, "--site", site, "--kind", kind, "--asset", asset]
    if multiplier != 1:
        argv += ["--multiplier", str(multiplier)]
    assert run(*argv)[0] == 0, argv


def reading(
    run: Runner,
    meter: str,
    at: str,
    cumulative_wh: int,
    *,
    quality: str | None = None,
    reset: bool = False,
) -> None:
    argv = [
        "reading",
        "add",
        meter,
        "--at",
        at,
        "--cumulative-kwh",
        f"{cumulative_wh // 1000}.{cumulative_wh % 1000:03d}",
    ]
    if quality is not None:
        argv += ["--quality", quality]
    if reset:
        argv += ["--reset", "--note", "meter replaced"]
    status, payload, _ = run(*argv)
    assert status == 0, (argv, payload)


def month_wh(rated_kw: int, year: int, month: int, cf_bp: int) -> int:
    """Exact watt-hours for a whole month at ``cf_bp`` capacity factor."""
    days = calendar.monthrange(year, month)[1]
    wh = Fraction(rated_kw * 1000 * 24 * days * cf_bp, 10_000)
    assert wh.denominator == 1, (rated_kw, year, month, cf_bp)
    return int(wh)


def month_starts(start: date, count: int) -> list[date]:
    """First-of-month dates: ``start`` plus ``count`` boundaries."""
    starts = []
    year, month = start.year, start.month
    for _ in range(count + 1):
        starts.append(date(year, month, 1))
        month += 1
        if month > 12:
            year, month = year + 1, 1
    return starts


def seed_series(
    run: Runner,
    asset: str,
    cfs: list[int],
    *,
    site: str = "SITE-01",
    kind: str = "solar_array",
    rated_kw: int = 100,
    status: str = "operating",
    start: date = date(2026, 1, 1),
    baseline_wh: int = 0,
    multiplier: int = 1,
    meter: str | None = None,
) -> str:
    """Asset + generation meter + boundary readings for exact CFs.

    ``cfs[i]`` is the capacity factor of the month starting
    ``start + i months``; readings land on each month boundary.
    With a meter multiplier the stored counter advances by
    ``wh / multiplier``, which must divide exactly.
    """
    add_asset(run, asset, site=site, kind=kind, rated_kw=rated_kw, status=status)
    meter_code = meter or f"M-{asset}"
    add_meter(run, meter_code, asset, site=site, multiplier=multiplier)
    starts = month_starts(start, len(cfs))
    cumulative = baseline_wh
    reading(run, meter_code, f"{starts[0].isoformat()}T00:00:00Z", cumulative)
    for boundary, cf_bp in zip(starts[1:], cfs, strict=True):
        month_start = starts[starts.index(boundary) - 1]
        step = month_wh(rated_kw, month_start.year, month_start.month, cf_bp)
        assert step % multiplier == 0, (step, multiplier)
        cumulative += step // multiplier
        reading(run, meter_code, f"{boundary.isoformat()}T00:00:00Z", cumulative)
    return meter_code


def slope_fraction(points: list[tuple[int, int]]) -> Fraction:
    """Independent exact least-squares slope oracle."""
    count = len(points)
    sum_x = sum(x for x, _y in points)
    sum_y = sum(y for _x, y in points)
    numerator = count * sum(x * y for x, y in points) - sum_x * sum_y
    denominator = count * sum(x * x for x, _y in points) - sum_x * sum_x
    return Fraction(numerator, denominator)


def assert_slope(entry: dict, points: list[tuple[int, int]]) -> None:  # type: ignore[type-arg]
    expected = slope_fraction(points)
    assert entry["slope_numerator"] == expected.numerator
    assert entry["slope_denominator"] == expected.denominator
    rounded = abs(expected.numerator) * 2 + expected.denominator
    headline = rounded // (2 * expected.denominator)
    assert entry["slope_bp_per_month"] == (headline if expected >= 0 else -headline)


# ---------------------------------------------------------------------------
# Empty scopes, exclusions and scope filters
# ---------------------------------------------------------------------------


def test_empty_fleet_is_a_clean_empty_report(run: Runner) -> None:
    status, report, _ = degradation(run)
    assert status == 0
    assert report["assets"] == []
    assert report["worst_decliners"] == []
    assert report["breaches"] == []
    assert report["compliant"] is True
    assert report["attention_required"] is False
    assert [m["month"] for m in report["months"]] == [
        "2026-01",
        "2026-02",
        "2026-03",
        "2026-04",
    ]
    assert all(m["capacity_factor_bp"] is None for m in report["months"])
    assert all(m["partial"] for m in report["months"])
    assert report["fleet"]["slope_bp_per_month"] is None
    assert report["fleet"]["judged"] is False
    assert [row["kind"] for row in report["by_kind"]] == ["solar_array", "wind_turbine"]
    assert report["rollup"]["assets"] == 0
    assert report["rollup"]["worst_asset"] is None
    assert report["max_decline_bp_per_month"] == 25
    assert report["min_months"] == 3
    assert report["worst_limit"] == 10


def test_site_without_assets_still_rolls_up(run: Runner) -> None:
    add_site(run)
    status, report, _ = degradation(run, FROM, TO, "--site", "SITE-01")
    assert status == 0
    assert report["site"] == "SITE-01"
    assert report["rollup"]["sites"] == 1
    assert report["assets"] == []


def test_unknown_site_is_an_error_not_an_empty_report(run: Runner) -> None:
    add_site(run)
    status, payload, _ = run(
        "asset", "degradation", "--from", FROM, "--to", TO, "--site", "NOPE-01"
    )
    assert status == 1
    assert payload["error"] == "site_not_found"  # type: ignore[index]


def test_battery_and_inverter_are_excluded_never_scored_zero(run: Runner) -> None:
    add_site(run)
    add_asset(run, "BAT-01", kind="battery")
    add_asset(run, "INV-01", kind="inverter")
    status, report, _ = degradation(run)
    assert status == 0
    assert report["assets"] == []
    assert report["excluded"]["non_generation_kind"] == {
        "count": 2,
        "assets": ["BAT-01", "INV-01"],
    }
    assert report["rollup"]["assets"] == 0


@pytest.mark.parametrize("status_name", ["planned", "decommissioned"])
def test_not_installed_generation_assets_are_excluded(run: Runner, status_name: str) -> None:
    add_site(run)
    add_asset(run, "PV-01", status=status_name)
    status, report, _ = degradation(run)
    assert status == 0
    assert report["assets"] == []
    assert report["excluded"]["not_installed"]["assets"] == ["PV-01"]


@pytest.mark.parametrize(
    "status_name", ["installed", "operating", "maintenance", "faulted", "curtailed"]
)
def test_installed_statuses_are_scored(run: Runner, status_name: str) -> None:
    add_site(run)
    seed_series(run, "PV-01", [2000, 2000, 2000, 2000], status=status_name)
    status, report, _ = degradation(run)
    assert status == 0
    entry = item(report, "PV-01")
    assert entry["status"] == status_name
    assert entry["clean_months"] == 4
    assert entry["slope_bp_per_month"] == 0


def test_kind_filter_scopes_assets_and_kind_rows(run: Runner) -> None:
    add_site(run)
    seed_series(run, "PV-01", [2000, 1900, 1800, 1700])
    seed_series(run, "WT-01", [3000, 3000, 3000, 3000], kind="wind_turbine")
    status, report, _ = degradation(run, FROM, TO, "--kind", "wind_turbine")
    assert status == 0
    assert [a["asset"] for a in report["assets"]] == ["WT-01"]
    assert [row["kind"] for row in report["by_kind"]] == ["wind_turbine"]
    assert report["kind"] == "wind_turbine"
    assert report["excluded"]["kind_filtered"]["assets"] == ["PV-01"]
    assert report["fleet"]["assets"] == 1


def test_site_filter_scopes_assets_and_exclusions(run: Runner) -> None:
    add_site(run, "SITE-01")
    add_site(run, "SITE-02")
    seed_series(run, "PV-01", [2000, 1900, 1800, 1700])
    seed_series(run, "PV-02", [2000, 2000, 2000, 2000], site="SITE-02")
    add_asset(run, "BAT-02", site="SITE-02", kind="battery")
    status, report, _ = degradation(run, FROM, TO, "--site", "SITE-02")
    assert status == 0
    assert [a["asset"] for a in report["assets"]] == ["PV-02"]
    assert report["excluded"]["non_generation_kind"]["assets"] == ["BAT-02"]
    assert report["rollup"]["sites"] == 1


def test_degradation_leaf_is_a_read(run: Runner) -> None:
    assert "asset degradation" not in MUTATING


# ---------------------------------------------------------------------------
# Exact capacity factor and slope
# ---------------------------------------------------------------------------


def test_linear_decline_breaches_and_exits_one(run: Runner) -> None:
    add_site(run)
    seed_series(run, "PV-01", [2000, 1900, 1800, 1700])
    status, report, _ = degradation(run)
    assert status == 1
    entry = item(report, "PV-01")
    assert [m["capacity_factor_bp"] for m in entry["months"]] == [2000, 1900, 1800, 1700]
    assert [m["generation_kwh"] for m in entry["months"]] == [
        "14880.000",
        "12768.000",
        "13392.000",
        "12240.000",
    ]
    assert all(not m["partial"] for m in entry["months"])
    assert entry["clean_months"] == 4
    assert entry["partial_months"] == 0
    assert entry["first_clean_month"] == "2026-01"
    assert entry["last_clean_month"] == "2026-04"
    assert entry["mean_capacity_factor_bp"] == 1850
    assert_slope(entry, [(0, 2000), (1, 1900), (2, 1800), (3, 1700)])
    assert entry["slope_bp_per_month"] == -100
    assert entry["decline_bp_per_month"] == 100
    assert entry["endpoint_change_bp"] == -300
    assert entry["endpoint_slope_bp_per_month"] == -100
    # -100 bp/month against a 1850 bp mean is -541 bp of mean/month.
    assert entry["relative_slope_bp_per_month"] == -541
    assert entry["judged"] is True
    assert entry["breach"] is True
    assert "declining" in entry["flags"]
    assert "breach" in entry["flags"]
    assert report["worst_decliners"][0]["asset"] == "PV-01"
    assert report["worst_decliners"][0]["rank"] == 1
    assert {(b["scope"], b["name"]) for b in report["breaches"]} == {
        ("asset", "PV-01"),
        ("kind", "solar_array"),
        ("fleet", "fleet"),
    }
    assert report["compliant"] is False
    assert report["rollup"]["breaching_assets"] == 1
    assert report["rollup"]["fleet_breach"] is True
    assert report["rollup"]["worst_slope_bp_per_month"] == -100


def test_exactly_at_threshold_passes(run: Runner) -> None:
    add_site(run)
    seed_series(run, "PV-01", [2000, 1900, 1800, 1700])
    status, report, _ = degradation(run, FROM, TO, "--max-decline-bp-per-month", "100")
    assert status == 0
    assert item(report, "PV-01")["breach"] is False
    assert report["breaches"] == []
    assert report["compliant"] is True


def test_one_bp_beyond_threshold_breaches(run: Runner) -> None:
    add_site(run)
    seed_series(run, "PV-01", [2000, 1899, 1798, 1697])
    status, report, _ = degradation(run, FROM, TO, "--max-decline-bp-per-month", "100")
    assert status == 1
    assert item(report, "PV-01")["slope_bp_per_month"] == -101


def test_exact_fraction_breaches_even_when_rounded_slope_passes(run: Runner) -> None:
    # Least squares over 2000/1974/1950/1924 is exactly -126/5 =
    # -25.2 bp/month: the rounded headline -25 equals the default
    # threshold, but the exact fraction is beyond it.
    add_site(run)
    seed_series(run, "PV-01", [2000, 1974, 1950, 1924])
    status, report, _ = degradation(run)
    assert status == 1
    entry = item(report, "PV-01")
    assert entry["slope_numerator"] == -126
    assert entry["slope_denominator"] == 5
    assert entry["slope_bp_per_month"] == -25
    assert entry["breach"] is True
    # A threshold of 26 contains the exact slope.
    status, report, _ = degradation(run, FROM, TO, "--max-decline-bp-per-month", "26")
    assert status == 0
    assert item(report, "PV-01")["breach"] is False


def test_flat_and_improving_series_pass(run: Runner) -> None:
    add_site(run)
    seed_series(run, "PV-01", [2000, 2000, 2000, 2000])
    seed_series(run, "WT-01", [2500, 2600, 2700, 2800], kind="wind_turbine")
    status, report, _ = degradation(run)
    assert status == 0
    flat = item(report, "PV-01")
    assert flat["slope_bp_per_month"] == 0
    assert flat["endpoint_change_bp"] == 0
    assert "declining" not in flat["flags"]
    assert "improving" not in flat["flags"]
    improving = item(report, "WT-01")
    assert improving["slope_bp_per_month"] == 100
    assert improving["decline_bp_per_month"] == -100
    assert "improving" in improving["flags"]
    # Worst decliner is still ranked, flat ahead of improving.
    assert [row["asset"] for row in report["worst_decliners"]] == ["PV-01", "WT-01"]


def test_zero_threshold_breaches_on_any_decline(run: Runner) -> None:
    add_site(run)
    seed_series(run, "PV-01", [2000, 2000, 2000, 1999])
    status, report, _ = degradation(run, FROM, TO, "--max-decline-bp-per-month", "0")
    assert status == 1
    assert item(report, "PV-01")["breach"] is True
    # ...but a perfectly flat series passes a zero threshold.
    status, _report, _ = degradation(
        run, FROM, TO, "--max-decline-bp-per-month", "0", "--kind", "wind_turbine"
    )
    assert status == 0


def test_capacity_factor_uses_each_months_own_length(run: Runner) -> None:
    # Same generation energy in Jan (31d) and Feb (28d) is a higher
    # February capacity factor; the denominator is bucket seconds.
    add_site(run)
    add_asset(run, "PV-01")
    add_meter(run, "M-PV-01", "PV-01")
    reading(run, "M-PV-01", "2026-01-01T00:00:00Z", 0)
    jan_wh = month_wh(100, 2026, 1, 2000)
    reading(run, "M-PV-01", "2026-02-01T00:00:00Z", jan_wh)
    reading(run, "M-PV-01", "2026-03-01T00:00:00Z", 2 * jan_wh)
    _status, report, _ = degradation(run, FROM, "2026-03-01")
    entry = item(report, "PV-01")
    assert month_of(entry, "2026-01")["capacity_factor_bp"] == 2000
    feb = month_of(entry, "2026-02")
    expected = Fraction(jan_wh * 3600 * 10_000, 100_000 * 28 * 86_400)
    assert feb["capacity_factor_bp"] == int(expected + Fraction(1, 2))
    assert feb["days"] == 28


def test_leap_february_bucket_has_29_days(run: Runner) -> None:
    add_site(run)
    seed_series(run, "PV-01", [2000, 2000, 2000], start=date(2028, 1, 1))
    status, report, _ = degradation(run, "2028-01-01", "2028-04-01")
    assert status == 0
    feb = month_of(item(report, "PV-01"), "2028-02")
    assert feb["days"] == 29
    assert feb["capacity_factor_bp"] == 2000
    assert feb["partial"] is False


def test_year_boundary_buckets_and_offsets(run: Runner) -> None:
    add_site(run)
    seed_series(run, "PV-01", [2000, 1900, 1800, 1700], start=date(2025, 11, 1))
    status, report, _ = degradation(run, "2025-11-01", "2026-03-01")
    assert status == 1
    assert [m["month"] for m in report["months"]] == [
        "2025-11",
        "2025-12",
        "2026-01",
        "2026-02",
    ]
    assert item(report, "PV-01")["slope_bp_per_month"] == -100


# ---------------------------------------------------------------------------
# Judgement gating and worst-decliner ranking
# ---------------------------------------------------------------------------


def test_min_months_gates_the_judgement_not_the_slope(run: Runner) -> None:
    add_site(run)
    seed_series(run, "PV-01", [2000, 1500, 1000, 500])
    status, report, _ = degradation(run, FROM, TO, "--min-months", "5")
    assert status == 0
    entry = item(report, "PV-01")
    assert entry["slope_bp_per_month"] == -500
    assert entry["judged"] is False
    assert entry["breach"] is False
    assert "insufficient_clean_months" in entry["flags"]
    assert report["worst_decliners"] == []
    assert [row["asset"] for row in report["insufficient"]] == ["PV-01"]
    assert report["insufficient"][0]["clean_months"] == 4
    assert report["insufficient"][0]["min_months"] == 5
    assert report["rollup"]["judged_assets"] == 0


def test_min_months_two_judges_a_two_month_window(run: Runner) -> None:
    add_site(run)
    seed_series(run, "PV-01", [2000, 1900])
    status, report, _ = degradation(run, FROM, "2026-03-01", "--min-months", "2")
    assert status == 1
    entry = item(report, "PV-01")
    assert entry["clean_months"] == 2
    assert entry["slope_bp_per_month"] == -100
    assert entry["judged"] is True


def test_single_clean_month_has_no_slope(run: Runner) -> None:
    add_site(run)
    seed_series(run, "PV-01", [2000])
    status, report, _ = degradation(run, FROM, "2026-02-01", "--min-months", "2")
    assert status == 0
    entry = item(report, "PV-01")
    assert entry["clean_months"] == 1
    assert entry["slope_bp_per_month"] is None
    assert entry["slope_numerator"] is None
    assert entry["endpoint_change_bp"] is None
    assert entry["mean_capacity_factor_bp"] == 2000
    assert entry["judged"] is False


def test_worst_decliners_rank_by_exact_slope(run: Runner) -> None:
    add_site(run)
    seed_series(run, "PV-MILD", [2000, 1990, 1980, 1970])
    seed_series(run, "PV-STEEP", [2000, 1800, 1600, 1400])
    seed_series(run, "PV-MID", [2000, 1950, 1900, 1850])
    seed_series(run, "WT-UP", [2000, 2100, 2200, 2300], kind="wind_turbine")
    status, report, _ = degradation(run)
    assert status == 1
    assert [row["asset"] for row in report["worst_decliners"]] == [
        "PV-STEEP",
        "PV-MID",
        "PV-MILD",
        "WT-UP",
    ]
    assert [row["rank"] for row in report["worst_decliners"]] == [1, 2, 3, 4]
    assert report["rollup"]["worst_asset"] == "PV-STEEP"
    assert report["rollup"]["worst_slope_bp_per_month"] == -200


def test_worst_limit_truncates_the_ranking(run: Runner) -> None:
    add_site(run)
    for index, drop in enumerate((10, 20, 30, 40)):
        seed_series(
            run,
            f"PV-0{index}",
            [2000, 2000 - drop, 2000 - 2 * drop, 2000 - 3 * drop],
        )
    _status, report, _ = degradation(run, FROM, TO, "--worst", "2")
    assert [row["asset"] for row in report["worst_decliners"]] == ["PV-03", "PV-02"]
    assert report["worst_limit"] == 2
    # Truncation never hides a breach from the verdict.
    assert report["rollup"]["breaching_assets"] == 2


def test_worst_ties_break_on_endpoint_then_code(run: Runner) -> None:
    add_site(run)
    # Same least-squares slope (-50) but different endpoint change.
    seed_series(run, "PV-B", [2000, 1950, 1900, 1850])
    seed_series(run, "PV-A", [2000, 2000, 1800, 1900])
    seed_series(run, "PV-C", [2000, 1950, 1900, 1850])
    _status, report, _ = degradation(run)
    slopes = {row["asset"]: row["slope_bp_per_month"] for row in report["worst_decliners"]}
    assert slopes == {"PV-A": -50, "PV-B": -50, "PV-C": -50}
    assert [row["asset"] for row in report["worst_decliners"]] == ["PV-B", "PV-C", "PV-A"]


def test_unjudged_assets_never_rank(run: Runner) -> None:
    add_site(run)
    seed_series(run, "PV-01", [2000, 1900, 1800, 1700])
    # Steeper, but only two clean months in a four-month window.
    add_asset(run, "PV-02")
    add_meter(run, "M-PV-02", "PV-02")
    reading(run, "M-PV-02", "2026-01-01T00:00:00Z", 0)
    cumulative = month_wh(100, 2026, 1, 2000)
    reading(run, "M-PV-02", "2026-02-01T00:00:00Z", cumulative)
    cumulative += month_wh(100, 2026, 2, 1000)
    reading(run, "M-PV-02", "2026-03-01T00:00:00Z", cumulative)
    _status, report, _ = degradation(run)
    assert [row["asset"] for row in report["worst_decliners"]] == ["PV-01"]
    assert [row["asset"] for row in report["insufficient"]] == ["PV-02"]


# ---------------------------------------------------------------------------
# Kind and fleet aggregation
# ---------------------------------------------------------------------------


def test_kind_capacity_factor_is_rated_weighted(run: Runner) -> None:
    add_site(run)
    seed_series(run, "PV-BIG", [2000, 2000, 2000, 2000], rated_kw=300)
    seed_series(run, "PV-SMALL", [1000, 1000, 1000, 1000], rated_kw=100)
    status, report, _ = degradation(run)
    assert status == 0
    solar = kind_row(report, "solar_array")
    assert solar["assets"] == 2
    assert solar["rated_power_w"] == 400_000
    # (300*2000 + 100*1000) / 400 = 1750 bp every month.
    assert [m["capacity_factor_bp"] for m in solar["months"]] == [1750] * 4
    assert solar["slope_bp_per_month"] == 0
    assert solar["mean_capacity_factor_bp"] == 1750
    assert report["fleet"]["months"][0]["rated_clean_w"] == 400_000
    assert report["fleet"]["months"][0]["assets_clean"] == 2


def test_kind_slope_combines_member_trends(run: Runner) -> None:
    add_site(run)
    seed_series(run, "PV-01", [2000, 1900, 1800, 1700], rated_kw=100)
    seed_series(run, "PV-02", [2000, 2000, 2000, 2000], rated_kw=100)
    seed_series(run, "WT-01", [3000, 3000, 3000, 3000], kind="wind_turbine")
    status, report, _ = degradation(run)
    assert status == 1
    solar = kind_row(report, "solar_array")
    assert [m["capacity_factor_bp"] for m in solar["months"]] == [
        2000,
        1950,
        1900,
        1850,
    ]
    assert solar["slope_bp_per_month"] == -50
    assert solar["breach"] is True
    wind = kind_row(report, "wind_turbine")
    assert wind["slope_bp_per_month"] == 0
    assert wind["breach"] is False
    # Fleet mixes kinds rated-weighted: Jan (2000+2000+3000)/3.
    fleet_months = report["fleet"]["months"]
    assert fleet_months[0]["capacity_factor_bp"] == 2333
    assert_slope(
        report["fleet"],
        [(m["index"], m["capacity_factor_bp"]) for m in fleet_months],
    )


def test_group_month_with_a_partial_member_leaves_the_group_slope(
    run: Runner,
) -> None:
    # PV-02 is missing its March boundary reading, so March is
    # partial for it (coverage gap) and April spans two months.
    # The kind series must drop both months rather than score a
    # one-asset March against a two-asset January.
    add_site(run)
    seed_series(run, "PV-01", [2000, 2000, 2000, 2000])
    add_asset(run, "PV-02")
    add_meter(run, "M-PV-02", "PV-02")
    reading(run, "M-PV-02", "2026-01-01T00:00:00Z", 0)
    cumulative = month_wh(100, 2026, 1, 1000)
    reading(run, "M-PV-02", "2026-02-01T00:00:00Z", cumulative)
    cumulative += month_wh(100, 2026, 2, 1000)
    reading(run, "M-PV-02", "2026-03-01T00:00:00Z", cumulative)
    cumulative += month_wh(100, 2026, 3, 1000) + month_wh(100, 2026, 4, 1000)
    reading(run, "M-PV-02", "2026-05-01T00:00:00Z", cumulative)
    status, report, _ = degradation(run)
    assert status == 0
    solar = kind_row(report, "solar_array")
    assert [m["assets_clean"] for m in solar["months"]] == [2, 2, 1, 1]
    assert [m["partial"] for m in solar["months"]] == [False, False, True, True]
    # March still reports the clean member's own capacity factor.
    assert solar["months"][2]["capacity_factor_bp"] == 2000
    assert solar["months"][2]["rated_clean_w"] == 100_000
    assert solar["clean_months"] == 2
    assert solar["judged"] is False
    # PV-01 alone is flat and judged; PV-02 has two clean months.
    assert item(report, "PV-01")["judged"] is True
    assert item(report, "PV-02")["clean_months"] == 2


def test_fleet_breach_without_any_asset_breach_is_impossible_to_hide(
    run: Runner,
) -> None:
    # Every asset declines just past the threshold; asset, kind and
    # fleet breaches are all named.
    add_site(run)
    seed_series(run, "PV-01", [2000, 1970, 1940, 1910])
    seed_series(run, "WT-01", [3000, 2970, 2940, 2910], kind="wind_turbine")
    status, report, _ = degradation(run)
    assert status == 1
    assert report["rollup"]["breaching_assets"] == 2
    assert report["rollup"]["breaching_kinds"] == 2
    assert report["rollup"]["fleet_breach"] is True
    assert len(report["breaches"]) == 5


def test_empty_kind_row_is_reported_not_omitted(run: Runner) -> None:
    add_site(run)
    seed_series(run, "PV-01", [2000, 2000, 2000, 2000])
    _status, report, _ = degradation(run)
    wind = kind_row(report, "wind_turbine")
    assert wind["assets"] == 0
    assert wind["rated_power_w"] == 0
    assert wind["clean_months"] == 0
    assert wind["slope_bp_per_month"] is None
    assert all(m["partial"] for m in wind["months"])


# ---------------------------------------------------------------------------
# Partial months: reported flagged, never sloped
# ---------------------------------------------------------------------------


def test_estimated_reading_poisons_both_adjacent_months(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01")
    add_meter(run, "M-PV-01", "PV-01")
    reading(run, "M-PV-01", "2026-01-01T00:00:00Z", 0)
    cumulative = month_wh(100, 2026, 1, 2000)
    reading(run, "M-PV-01", "2026-02-01T00:00:00Z", cumulative, quality="estimated")
    cumulative += month_wh(100, 2026, 2, 1900)
    reading(run, "M-PV-01", "2026-03-01T00:00:00Z", cumulative)
    cumulative += month_wh(100, 2026, 3, 1800)
    reading(run, "M-PV-01", "2026-04-01T00:00:00Z", cumulative)
    cumulative += month_wh(100, 2026, 4, 1700)
    reading(run, "M-PV-01", "2026-05-01T00:00:00Z", cumulative)
    status, report, _ = degradation(run)
    entry = item(report, "PV-01")
    jan, feb, mar, apr = entry["months"]
    assert jan["partial_reasons"] == ["estimated_or_reset_interval"]
    assert feb["partial_reasons"] == ["estimated_or_reset_interval"]
    assert mar["partial"] is False
    assert apr["partial"] is False
    # The metered capacity factors are still reported, flagged.
    assert jan["capacity_factor_bp"] == 2000
    assert feb["capacity_factor_bp"] == 1900
    assert entry["clean_months"] == 2
    assert entry["judged"] is False
    assert status == 0
    assert "partial_months_present" in entry["flags"]


def test_reset_interval_is_partial_and_uses_new_counter(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01")
    add_meter(run, "M-PV-01", "PV-01")
    reading(run, "M-PV-01", "2026-01-01T00:00:00Z", 0)
    reading(run, "M-PV-01", "2026-02-01T00:00:00Z", month_wh(100, 2026, 1, 2000))
    # Meter replaced during February; the reset counter itself is
    # February's (partial) energy, exactly as metering reports it.
    feb_wh = month_wh(100, 2026, 2, 1900)
    reading(run, "M-PV-01", "2026-03-01T00:00:00Z", feb_wh, reset=True)
    cumulative = feb_wh + month_wh(100, 2026, 3, 1800)
    reading(run, "M-PV-01", "2026-04-01T00:00:00Z", cumulative)
    cumulative += month_wh(100, 2026, 4, 1700)
    reading(run, "M-PV-01", "2026-05-01T00:00:00Z", cumulative)
    _status, report, _ = degradation(run)
    entry = item(report, "PV-01")
    feb = month_of(entry, "2026-02")
    assert feb["generation_wh"] == feb_wh
    assert feb["capacity_factor_bp"] == 1900
    assert feb["partial_reasons"] == ["estimated_or_reset_interval"]
    assert entry["clean_months"] == 3
    assert_slope(entry, [(0, 2000), (2, 1800), (3, 1700)])


def test_missing_tail_reading_is_a_coverage_gap(run: Runner) -> None:
    # Readings stop mid-April: April's energy is metered but the
    # month is not covered end to end.
    add_site(run)
    seed_series(run, "PV-01", [2000, 1900, 1800])
    meter = "M-PV-01"
    cumulative = sum(
        month_wh(100, 2026, month, cf) for month, cf in ((1, 2000), (2, 1900), (3, 1800))
    )
    reading(
        run,
        meter,
        "2026-04-15T00:00:00Z",
        cumulative + month_wh(100, 2026, 4, 1700) // 2,
    )
    _status, report, _ = degradation(run)
    entry = item(report, "PV-01")
    apr = month_of(entry, "2026-04")
    assert apr["partial_reasons"] == ["coverage_gap"]
    assert apr["intervals"] == 1
    assert entry["clean_months"] == 3
    assert entry["last_clean_month"] == "2026-03"


def test_late_first_reading_leaves_a_coverage_gap(run: Runner) -> None:
    # Metering starts mid-January: January cannot be clean even
    # though an interval ends inside it.
    add_site(run)
    add_asset(run, "PV-01")
    add_meter(run, "M-PV-01", "PV-01")
    reading(run, "M-PV-01", "2026-01-15T00:00:00Z", 0)
    cumulative = month_wh(100, 2026, 1, 2000) // 2
    reading(run, "M-PV-01", "2026-02-01T00:00:00Z", cumulative)
    for month, cf in ((2, 1900), (3, 1800), (4, 1700)):
        cumulative += month_wh(100, 2026, month, cf)
        boundary = {2: "2026-03-01", 3: "2026-04-01", 4: "2026-05-01"}[month]
        reading(run, "M-PV-01", f"{boundary}T00:00:00Z", cumulative)
    _status, report, _ = degradation(run)
    entry = item(report, "PV-01")
    jan = month_of(entry, "2026-01")
    assert jan["partial_reasons"] == ["coverage_gap"]
    assert entry["clean_months"] == 3
    assert entry["first_clean_month"] == "2026-02"


def test_spanning_interval_is_attributed_to_its_end_month(run: Runner) -> None:
    # One interval Jan 1 -> Mar 1: January has no interval ending in
    # it, February carries both months' energy flagged as a gap
    # (its coverage starts before February but January is missing).
    add_site(run)
    add_asset(run, "PV-01")
    add_meter(run, "M-PV-01", "PV-01")
    reading(run, "M-PV-01", "2026-01-01T00:00:00Z", 0)
    cumulative = month_wh(100, 2026, 1, 2000) + month_wh(100, 2026, 2, 2000)
    reading(run, "M-PV-01", "2026-03-01T00:00:00Z", cumulative)
    cumulative += month_wh(100, 2026, 3, 2000)
    reading(run, "M-PV-01", "2026-04-01T00:00:00Z", cumulative)
    cumulative += month_wh(100, 2026, 4, 2000)
    reading(run, "M-PV-01", "2026-05-01T00:00:00Z", cumulative)
    _status, report, _ = degradation(run)
    entry = item(report, "PV-01")
    jan, feb = month_of(entry, "2026-01"), month_of(entry, "2026-02")
    assert jan["partial_reasons"] == ["no_generation_intervals"]
    assert jan["capacity_factor_bp"] is None
    assert jan["generation_wh"] == 0
    # February carries both months' energy, flagged spanning:
    # pre-February energy rode in with the interval, so the month
    # is partial and never slopes at an inflated capacity factor.
    assert feb["partial_reasons"] == ["spanning_interval"]
    assert feb["generation_wh"] == month_wh(100, 2026, 1, 2000) + month_wh(100, 2026, 2, 2000)
    assert entry["clean_months"] == 2


def test_asset_without_generation_meter_is_insufficient(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01")
    status, report, _ = degradation(run)
    assert status == 0
    entry = item(report, "PV-01")
    assert entry["generation_meters"] == []
    assert "no_generation_meter" in entry["flags"]
    assert entry["clean_months"] == 0
    assert all(m["partial_reasons"] == ["no_generation_intervals"] for m in entry["months"])
    assert [row["asset"] for row in report["insufficient"]] == ["PV-01"]


def test_export_meter_does_not_count_as_generation(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01")
    assert run("meter", "add", "M-EXP", "--site", "SITE-01", "--kind", "export")[0] == 0
    reading(run, "M-EXP", "2026-01-01T00:00:00Z", 0)
    reading(run, "M-EXP", "2026-05-01T00:00:00Z", 50_000_000)
    _status, report, _ = degradation(run)
    entry = item(report, "PV-01")
    assert entry["generation_meters"] == []
    assert entry["clean_months"] == 0


def test_clipped_edge_months_are_partial_and_unsloped(run: Runner) -> None:
    add_site(run)
    seed_series(run, "PV-01", [2000, 1900, 1800, 1700, 1600])
    # Window clips January and May; Feb..Apr are the clean slope.
    status, report, _ = degradation(run, "2026-01-15", "2026-05-15")
    assert status == 1
    assert [m["month"] for m in report["months"]] == [
        "2026-01",
        "2026-02",
        "2026-03",
        "2026-04",
        "2026-05",
    ]
    entry = item(report, "PV-01")
    jan, may = entry["months"][0], entry["months"][-1]
    assert jan["clipped"] is True
    assert jan["days"] == 17
    assert "clipped_month" in jan["partial_reasons"]
    assert may["clipped"] is True
    assert may["days"] == 14
    assert entry["clean_months"] == 3
    assert_slope(entry, [(1, 1900), (2, 1800), (3, 1700)])


def test_window_inside_one_month_has_no_clean_months(run: Runner) -> None:
    add_site(run)
    seed_series(run, "PV-01", [2000, 1900, 1800, 1700])
    status, report, _ = degradation(run, "2026-02-10", "2026-02-20")
    assert status == 0
    assert len(report["months"]) == 1
    assert report["months"][0]["days"] == 10
    entry = item(report, "PV-01")
    assert entry["clean_months"] == 0
    assert entry["judged"] is False


def test_daily_readings_make_a_clean_month(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01")
    add_meter(run, "M-PV-01", "PV-01")
    cumulative = 0
    reading(run, "M-PV-01", "2026-01-01T00:00:00Z", 0)
    daily_wh = month_wh(100, 2026, 1, 2000) // 31
    for day in range(2, 32):
        cumulative += daily_wh
        reading(run, "M-PV-01", f"2026-01-{day:02d}T00:00:00Z", cumulative)
    cumulative += month_wh(100, 2026, 1, 2000) - 30 * daily_wh
    reading(run, "M-PV-01", "2026-02-01T00:00:00Z", cumulative)
    _status, report, _ = degradation(run, FROM, "2026-02-01")
    jan = month_of(item(report, "PV-01"), "2026-01")
    assert jan["intervals"] == 31
    assert jan["partial"] is False
    assert jan["capacity_factor_bp"] == 2000


def test_gap_between_daily_readings_still_covers_by_cumulative_delta(
    run: Runner,
) -> None:
    # A missing week of readings does not lose energy: the next
    # cumulative delta spans the gap, so coverage is complete.
    add_site(run)
    add_asset(run, "PV-01")
    add_meter(run, "M-PV-01", "PV-01")
    reading(run, "M-PV-01", "2026-01-01T00:00:00Z", 0)
    reading(run, "M-PV-01", "2026-01-08T00:00:00Z", month_wh(100, 2026, 1, 2000) // 4)
    reading(run, "M-PV-01", "2026-02-01T00:00:00Z", month_wh(100, 2026, 1, 2000))
    _status, report, _ = degradation(run, FROM, "2026-02-01")
    jan = month_of(item(report, "PV-01"), "2026-01")
    assert jan["partial"] is False
    assert jan["capacity_factor_bp"] == 2000


def test_multiplier_scales_counter_deltas(run: Runner) -> None:
    add_site(run)
    seed_series(run, "PV-01", [2000, 1900, 1800, 1700], multiplier=10)
    status, report, _ = degradation(run)
    assert status == 1
    entry = item(report, "PV-01")
    assert [m["capacity_factor_bp"] for m in entry["months"]] == [
        2000,
        1900,
        1800,
        1700,
    ]


def test_two_meters_covering_halves_make_a_clean_month(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01")
    add_meter(run, "M-A", "PV-01")
    add_meter(run, "M-B", "PV-01")
    half = month_wh(100, 2026, 1, 2000) // 2
    reading(run, "M-A", "2026-01-01T00:00:00Z", 0)
    reading(run, "M-A", "2026-01-16T00:00:00Z", half)
    reading(run, "M-B", "2026-01-16T00:00:00Z", 0)
    reading(run, "M-B", "2026-02-01T00:00:00Z", month_wh(100, 2026, 1, 2000) - half)
    _status, report, _ = degradation(run, FROM, "2026-02-01")
    entry = item(report, "PV-01")
    assert entry["generation_meters"] == ["M-A", "M-B"]
    jan = month_of(entry, "2026-01")
    assert jan["intervals"] == 2
    assert jan["partial"] is False
    assert jan["capacity_factor_bp"] == 2000


def test_retired_meter_history_still_counts(run: Runner) -> None:
    add_site(run)
    seed_series(run, "PV-01", [2000, 1900, 1800, 1700])
    assert run("meter", "retire", "M-PV-01")[0] == 0
    status, report, _ = degradation(run)
    assert status == 1
    assert item(report, "PV-01")["clean_months"] == 4


def test_baseline_counter_offset_does_not_move_capacity_factor(
    run: Runner,
) -> None:
    add_site(run)
    seed_series(run, "PV-01", [2000, 1900, 1800, 1700], baseline_wh=987_654_000)
    _status, report, _ = degradation(run)
    assert item(report, "PV-01")["slope_bp_per_month"] == -100


# ---------------------------------------------------------------------------
# Window boundaries and attribution
# ---------------------------------------------------------------------------


def test_interval_ending_at_from_belongs_to_the_previous_window(
    run: Runner,
) -> None:
    add_site(run)
    seed_series(run, "PV-01", [3000, 2000, 1900, 1800, 1700], start=date(2025, 12, 1))
    _status, report, _ = degradation(run)
    entry = item(report, "PV-01")
    assert [m["capacity_factor_bp"] for m in entry["months"]] == [
        2000,
        1900,
        1800,
        1700,
    ]
    assert entry["clean_months"] == 4


def test_reading_after_to_is_ignored(run: Runner) -> None:
    add_site(run)
    seed_series(run, "PV-01", [2000, 1900, 1800, 1700, 100])
    _status, report, _ = degradation(run)
    entry = item(report, "PV-01")
    assert len(entry["months"]) == 4
    assert entry["slope_bp_per_month"] == -100


def test_predecessor_long_before_from_still_closes_january(run: Runner) -> None:
    # The last reading before the window is months earlier; the
    # interval it opens spans into January, so January is partial
    # spanning rather than clean or missing.
    add_site(run)
    add_asset(run, "PV-01")
    add_meter(run, "M-PV-01", "PV-01")
    reading(run, "M-PV-01", "2025-09-01T00:00:00Z", 0)
    cumulative = month_wh(100, 2026, 1, 2000)
    reading(run, "M-PV-01", "2026-02-01T00:00:00Z", cumulative)
    for month, cf, boundary in (
        (2, 1900, "2026-03-01"),
        (3, 1800, "2026-04-01"),
        (4, 1700, "2026-05-01"),
    ):
        cumulative += month_wh(100, 2026, month, cf)
        reading(run, "M-PV-01", f"{boundary}T00:00:00Z", cumulative)
    _status, report, _ = degradation(run)
    entry = item(report, "PV-01")
    assert month_of(entry, "2026-01")["partial_reasons"] == ["spanning_interval"]
    assert entry["clean_months"] == 3


def test_mid_month_reading_splits_coverage_without_partial(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01")
    add_meter(run, "M-PV-01", "PV-01")
    reading(run, "M-PV-01", "2026-01-01T00:00:00Z", 0)
    reading(run, "M-PV-01", "2026-01-20T12:00:00Z", month_wh(100, 2026, 1, 2000) // 2)
    reading(run, "M-PV-01", "2026-02-01T00:00:00Z", month_wh(100, 2026, 1, 2000))
    _status, report, _ = degradation(run, FROM, "2026-02-01")
    jan = month_of(item(report, "PV-01"), "2026-01")
    assert jan["intervals"] == 2
    assert jan["partial"] is False


def test_capacity_factor_above_100_percent_is_reported_unclamped(
    run: Runner,
) -> None:
    add_site(run)
    seed_series(run, "PV-01", [12000, 12000, 12000, 12000])
    status, report, _ = degradation(run)
    assert status == 0
    entry = item(report, "PV-01")
    assert entry["months"][0]["capacity_factor_bp"] == 12000
    assert entry["mean_capacity_factor_bp"] == 12000


def test_zero_generation_month_is_clean_zero_not_missing(run: Runner) -> None:
    add_site(run)
    seed_series(run, "PV-01", [2000, 0, 0, 0])
    status, report, _ = degradation(run)
    entry = item(report, "PV-01")
    feb = month_of(entry, "2026-02")
    assert feb["capacity_factor_bp"] == 0
    assert feb["partial"] is False
    assert entry["clean_months"] == 4
    assert status == 1  # steep real decline to zero


def test_rules_block_states_the_honesty_caveats(run: Runner) -> None:
    _status, report, _ = degradation(run)
    rules = report["rules"]
    assert "not weather-normalised" in rules["caveat"]
    assert "exact fraction" in rules["slope"]
    assert "clean" in rules["clean_month"]
    assert "snapshot" in rules


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("from_on", "to_on", "code"),
    [
        ("2026-05-01", "2026-01-01", "bad_period"),
        ("2026-01-01", "2026-01-01", "bad_period"),
        ("not-a-date", "2026-05-01", "bad_date"),
        ("2026-01-01", "2026-13-01", "bad_date"),
        ("2026-02-30", "2026-05-01", "bad_date"),
    ],
)
def test_bad_windows_are_validation_errors(
    run: Runner, from_on: str, to_on: str, code: str
) -> None:
    status, payload, _ = run("asset", "degradation", "--from", from_on, "--to", to_on)
    assert status == 2
    assert payload["error"] == code  # type: ignore[index]


def test_window_over_600_months_is_refused(run: Runner) -> None:
    status, payload, _ = run("asset", "degradation", "--from", "2026-01-01", "--to", "2077-01-01")
    assert status == 2
    assert payload["error"] == "bad_period"  # type: ignore[index]


def test_600_month_window_is_allowed(run: Runner) -> None:
    status, report, _ = degradation(run, "2026-01-01", "2076-01-01")
    assert status == 0
    assert len(report["months"]) == 600


@pytest.mark.parametrize(
    ("extra", "code"),
    [
        (("--max-decline-bp-per-month", "-1"), "bad_threshold"),
        (("--max-decline-bp-per-month", "10001"), "bad_threshold"),
        (("--min-months", "0"), "bad_min_months"),
        (("--min-months", "1"), "bad_min_months"),
        (("--min-months", "601"), "bad_min_months"),
        (("--worst", "0"), "bad_worst_limit"),
        (("--worst", "101"), "bad_worst_limit"),
        (("--worst", "-3"), "bad_worst_limit"),
    ],
)
def test_option_bounds_are_validation_errors(
    run: Runner, extra: tuple[str, ...], code: str
) -> None:
    status, payload, _ = run("asset", "degradation", "--from", FROM, "--to", TO, *extra)
    assert status == 2
    assert payload["error"] == code  # type: ignore[index]


@pytest.mark.parametrize(
    "extra",
    [
        ("--max-decline-bp-per-month", "0"),
        ("--max-decline-bp-per-month", "10000"),
        ("--min-months", "2"),
        ("--min-months", "600"),
        ("--worst", "1"),
        ("--worst", "100"),
    ],
)
def test_option_boundaries_are_accepted(run: Runner, extra: tuple[str, ...]) -> None:
    status, _report, _ = degradation(run, FROM, TO, *extra)
    assert status == 0


def test_battery_kind_is_not_a_degradation_choice(run: Runner) -> None:
    with pytest.raises(SystemExit) as excinfo:
        run("asset", "degradation", "--from", FROM, "--to", TO, "--kind", "battery")
    assert excinfo.value.code == 2


def test_missing_from_is_an_argparse_error(run: Runner) -> None:
    with pytest.raises(SystemExit) as excinfo:
        run("asset", "degradation", "--to", TO)
    assert excinfo.value.code == 2


def test_non_integer_threshold_is_an_argparse_error(run: Runner) -> None:
    with pytest.raises(SystemExit) as excinfo:
        run(
            "asset",
            "degradation",
            "--from",
            FROM,
            "--to",
            TO,
            "--max-decline-bp-per-month",
            "2.5",
        )
    assert excinfo.value.code == 2


def test_report_is_read_only(run: Runner) -> None:
    add_site(run)
    seed_series(run, "PV-01", [2000, 1900, 1800, 1700])
    first = degradation(run)
    second = degradation(run)
    assert first[0] == second[0] == 1
    assert first[1] == second[1]
    status, payload, _ = run("asset", "list")
    assert status == 0
    assert len(payload["assets"]) == 1  # type: ignore[index]


# ---------------------------------------------------------------------------
# Text rendering
# ---------------------------------------------------------------------------


def test_text_view_names_decliners_breaches_and_exclusions(run: Runner) -> None:
    add_site(run)
    seed_series(run, "PV-01", [2000, 1900, 1800, 1700])
    seed_series(run, "WT-01", [3000, 3000, 3000, 3000], kind="wind_turbine")
    add_asset(run, "BAT-01", kind="battery")
    add_asset(run, "PV-NEW", kind="wind_turbine")
    status, _payload, text = run(
        "asset",
        "degradation",
        "--from",
        FROM,
        "--to",
        TO,
        as_json=False,
    )
    assert status == 1
    assert "fleet degradation 2026-01-01 to 2026-05-01" in text
    assert "decliner #1 PV-01" in text
    assert "slope -100 bp/month" in text
    assert "breach asset PV-01" in text
    assert "breach kind solar_array" in text
    assert "insufficient PV-NEW" in text
    assert "excluded: 1 non-generation" in text
    assert "2026-01" in text
    assert "solar_array" in text
    assert "wind_turbine" in text


def test_text_view_for_empty_fleet(run: Runner) -> None:
    status, _payload, text = run("asset", "degradation", "--from", FROM, "--to", TO, as_json=False)
    assert status == 0
    assert "0 generation assets" in text
    assert "worst none" in text
    assert "excluded: 0 non-generation" in text


# ---------------------------------------------------------------------------
# Generated scenarios against the exact oracle
# ---------------------------------------------------------------------------

_SERIES = [
    [2000, 2000, 2000, 2000, 2000, 2000],
    [2000, 1980, 1960, 1940, 1920, 1900],
    [2000, 1950, 1900, 1850, 1800, 1750],
    [1500, 1600, 1700, 1800, 1900, 2000],
    [3000, 2900, 2950, 2800, 2850, 2700],
    [2000, 2100, 1900, 2100, 1900, 2000],
    [2000, 2000, 2000, 1500, 1500, 1500],
    [2500, 2400, 2450, 2350, 2400, 2300],
    [1000, 1100, 1050, 1150, 1100, 1200],
    [4000, 3800, 3600, 3400, 3200, 3000],
    [2000, 1999, 1998, 1997, 1996, 1995],
    [2000, 1975, 1950, 1925, 1900, 1875],
    [1800, 1850, 1750, 1900, 1700, 1950],
    [2200, 2150, 2180, 2100, 2130, 2050],
    [900, 950, 920, 980, 960, 1010],
    [5000, 4900, 4700, 4600, 4400, 4300],
    [2000, 1900, 2000, 1900, 2000, 1900],
    [2600, 2550, 2500, 2480, 2430, 2400],
]


@pytest.mark.parametrize("cfs", _SERIES)
@pytest.mark.parametrize("threshold", [0, 25, 60])
def test_generated_series_match_exact_oracle(run: Runner, cfs: list[int], threshold: int) -> None:
    add_site(run)
    seed_series(run, "PV-01", cfs)
    status, report, _ = degradation(
        run,
        FROM,
        "2026-07-01",
        "--max-decline-bp-per-month",
        str(threshold),
    )
    entry = item(report, "PV-01")
    points = list(enumerate(cfs))
    assert [m["capacity_factor_bp"] for m in entry["months"]] == cfs
    assert entry["clean_months"] == 6
    assert_slope(entry, points)
    expected_breach = slope_fraction(points) < -threshold
    assert entry["breach"] is expected_breach
    assert status == (1 if expected_breach else 0)
    assert entry["endpoint_change_bp"] == cfs[-1] - cfs[0]
    mean = Fraction(sum(cfs), len(cfs))
    assert entry["mean_capacity_factor_bp"] == int(mean + Fraction(1, 2))


@pytest.mark.parametrize("rated_kw", [5, 25, 75, 100, 250, 1000])
@pytest.mark.parametrize("kind", ["solar_array", "wind_turbine"])
def test_capacity_factor_is_rated_and_kind_invariant(run: Runner, rated_kw: int, kind: str) -> None:
    add_site(run)
    seed_series(run, "GEN-01", [2000, 1900, 1800, 1700], kind=kind, rated_kw=rated_kw)
    _status, report, _ = degradation(run)
    entry = item(report, "GEN-01")
    assert entry["rated_power_w"] == rated_kw * 1000
    assert [m["capacity_factor_bp"] for m in entry["months"]] == [
        2000,
        1900,
        1800,
        1700,
    ]
    assert entry["slope_bp_per_month"] == -100
    assert kind_row(report, kind)["slope_bp_per_month"] == -100


def _group_cf_oracle(
    members: list[tuple[int, list[int]]], position: int, year: int, month: int
) -> int:
    """Rated-weighted group capacity factor bp, half-up, exact."""
    generation = sum(month_wh(rated_kw, year, month, cfs[position]) for rated_kw, cfs in members)
    rated_w = sum(rated_kw * 1000 for rated_kw, _cfs in members)
    days = calendar.monthrange(year, month)[1]
    exact = Fraction(generation * 3600 * 10_000, rated_w * days * 86_400)
    return int(exact + Fraction(1, 2))


@pytest.mark.parametrize("seed", range(8))
def test_generated_fleets_match_oracle(run: Runner, seed: int) -> None:
    rng = random.Random(20260101 + seed)
    add_site(run)
    members: list[tuple[str, str, int, list[int]]] = []
    for index, (kind, rated_kw) in enumerate(
        (("solar_array", 100), ("solar_array", 250), ("wind_turbine", 500))
    ):
        base = rng.randrange(1200, 3600, 10)
        drift = rng.randrange(-90, 91, 5)
        cfs = [max(0, base + drift * step + rng.randrange(-40, 41, 5)) for step in range(6)]
        code = f"GEN-0{index}"
        seed_series(run, code, cfs, kind=kind, rated_kw=rated_kw)
        members.append((code, kind, rated_kw, cfs))
    status, report, _ = degradation(run, FROM, "2026-07-01")
    for code, _kind, _rated_kw, cfs in members:
        entry = item(report, code)
        assert [m["capacity_factor_bp"] for m in entry["months"]] == cfs
        assert_slope(entry, list(enumerate(cfs)))
    # Worst order is exact-slope order.
    expected_order = [
        code
        for code, _k, _r, _c in sorted(
            members,
            key=lambda member: (
                slope_fraction(list(enumerate(member[3]))),
                member[3][-1] - member[3][0],
                member[0],
            ),
        )
    ]
    assert [row["asset"] for row in report["worst_decliners"]] == expected_order
    # Kind and fleet months are rated-weighted over clean members.
    for kind in ("solar_array", "wind_turbine"):
        group = [(rated, cfs) for _c, k, rated, cfs in members if k == kind]
        expected = [_group_cf_oracle(group, position, 2026, position + 1) for position in range(6)]
        row = kind_row(report, kind)
        assert [m["capacity_factor_bp"] for m in row["months"]] == expected
        assert_slope(row, list(enumerate(expected)))
    fleet_group = [(rated, cfs) for _c, _k, rated, cfs in members]
    expected_fleet = [
        _group_cf_oracle(fleet_group, position, 2026, position + 1) for position in range(6)
    ]
    assert [m["capacity_factor_bp"] for m in report["months"]] == expected_fleet
    assert_slope(report["fleet"], list(enumerate(expected_fleet)))
    any_breach = (
        any(slope_fraction(list(enumerate(cfs))) < -25 for _c, _k, _r, cfs in members)
        or slope_fraction(list(enumerate(expected_fleet))) < -25
    )
    assert status == (1 if report["breaches"] else 0)
    assert bool(report["breaches"]) >= any_breach


@pytest.mark.parametrize("bad_boundary", range(1, 6))
def test_generated_estimated_boundary_drops_adjacent_months(run: Runner, bad_boundary: int) -> None:
    cfs = [2400, 2300, 2200, 2100, 2000, 1900]
    add_site(run)
    add_asset(run, "PV-01")
    add_meter(run, "M-PV-01", "PV-01")
    starts = month_starts(date(2026, 1, 1), len(cfs))
    cumulative = 0
    reading(run, "M-PV-01", f"{starts[0].isoformat()}T00:00:00Z", 0)
    for index, cf_bp in enumerate(cfs):
        cumulative += month_wh(100, 2026, index + 1, cf_bp)
        quality = "estimated" if index + 1 == bad_boundary else None
        reading(
            run,
            "M-PV-01",
            f"{starts[index + 1].isoformat()}T00:00:00Z",
            cumulative,
            quality=quality,
        )
    _status, report, _ = degradation(run, FROM, "2026-07-01")
    entry = item(report, "PV-01")
    partial = {m["index"] for m in entry["months"] if m["partial"]}
    assert partial == {bad_boundary - 1, bad_boundary}
    clean_points = [(index, cf) for index, cf in enumerate(cfs) if index not in partial]
    assert entry["clean_months"] == len(clean_points)
    assert_slope(entry, clean_points)


@pytest.mark.parametrize("threshold", [0, 10, 24, 25, 26, 50, 99, 100, 101, 500])
def test_threshold_sweep_on_a_fixed_decline(run: Runner, threshold: int) -> None:
    add_site(run)
    seed_series(run, "PV-01", [2000, 1900, 1800, 1700])
    status, report, _ = degradation(run, FROM, TO, "--max-decline-bp-per-month", str(threshold))
    assert status == (1 if threshold < 100 else 0)
    assert item(report, "PV-01")["breach"] is (threshold < 100)


@pytest.mark.parametrize("min_months", [2, 3, 4, 5, 6, 7])
def test_min_months_sweep(run: Runner, min_months: int) -> None:
    add_site(run)
    seed_series(run, "PV-01", [2000, 1900, 1800, 1700, 1600, 1500])
    status, report, _ = degradation(run, FROM, "2026-07-01", "--min-months", str(min_months))
    judged = min_months <= 6
    assert item(report, "PV-01")["judged"] is judged
    assert status == (1 if judged else 0)


def test_multi_site_fleet_aggregates_across_sites(run: Runner) -> None:
    add_site(run, "SITE-01")
    add_site(run, "SITE-02")
    seed_series(run, "PV-01", [2000, 1900, 1800, 1700])
    seed_series(run, "PV-02", [2000, 1900, 1800, 1700], site="SITE-02")
    status, report, _ = degradation(run)
    assert status == 1
    assert report["rollup"]["sites"] == 2
    assert report["fleet"]["assets"] == 2
    assert report["fleet"]["slope_bp_per_month"] == -100
    assert {row["site"] for row in report["worst_decliners"]} == {
        "SITE-01",
        "SITE-02",
    }
    # Scoping to one site keeps the same slope with one asset.
    _status, scoped, _ = degradation(run, FROM, TO, "--site", "SITE-02")
    assert scoped["fleet"]["assets"] == 1
    assert scoped["fleet"]["slope_bp_per_month"] == -100
    assert scoped["breaches"][-1] == {
        "scope": "fleet",
        "name": "SITE-02",
        "slope_bp_per_month": -100,
        "slope_numerator": -100,
        "slope_denominator": 1,
    }


def test_rollup_counts_clean_and_partial_asset_months(run: Runner) -> None:
    add_site(run)
    seed_series(run, "PV-01", [2000, 1900, 1800, 1700])
    add_asset(run, "PV-02")  # no meter: four partial months
    seed_series(run, "WT-01", [3000, 3000, 3000, 3000], kind="wind_turbine")
    _status, report, _ = degradation(run)
    rollup = report["rollup"]
    assert rollup["assets"] == 3
    assert rollup["judged_assets"] == 2
    assert rollup["clean_asset_months"] == 8
    assert rollup["partial_asset_months"] == 4
    assert rollup["breaching_assets"] == 1
    assert rollup["attention_required"] is True


def test_worst_decliner_rows_carry_the_exact_fraction(run: Runner) -> None:
    add_site(run)
    seed_series(run, "PV-01", [2000, 1974, 1950, 1924])
    _status, report, _ = degradation(run)
    row = report["worst_decliners"][0]
    assert row["asset"] == "PV-01"
    assert row["site"] == "SITE-01"
    assert row["kind"] == "solar_array"
    assert row["status"] == "operating"
    assert row["rated_kw"] == "100.000"
    assert row["clean_months"] == 4
    assert row["slope_numerator"] == -126
    assert row["slope_denominator"] == 5
    assert row["decline_bp_per_month"] == 25
    assert row["endpoint_change_bp"] == -76
    assert row["breach"] is True
