"""Outage reliability: duration indices and availability judgement.

Seeding is through the CLI entry point throughout. The default
window is half-open January 2026 (31 days, 44640 minutes), so a
single-asset site down for ``D`` minutes measures
``(44640 - D) / 44640`` availability; expected basis points below
are that arithmetic rounded half-up, written as literals.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from solvara import outage_reliability
from solvara.cli import build_parser, leaf_commands
from solvara.cli_mutating import MUTATING
from solvara.store import Store
from solvara.timeutil import parse_instant
from tests.conftest import Runner

JAN = ("2026-01-01", "2026-02-01")


def _site(run: Runner, code: str = "SITE-01") -> None:
    status, payload, _ = run(
        "site", "add", code, "--name", code, "--kind", "solar", "--grid-limit-kw", "10000"
    )
    assert status == 0, payload


def _asset(
    run: Runner,
    code: str = "PV-01",
    *,
    site: str = "SITE-01",
    rated_kw: int = 500,
    operating: bool = True,
) -> None:
    status, payload, _ = run(
        "asset",
        "add",
        code,
        "--site",
        site,
        "--kind",
        "solar_array",
        "--name",
        code,
        "--rated-kw",
        str(rated_kw),
    )
    assert status == 0, payload
    if operating:
        assert run("asset", "status", code, "installed")[0] == 0
        assert run("asset", "status", code, "operating")[0] == 0


def _outage(
    run: Runner,
    code: str,
    asset: str,
    starts_at: str,
    ends_at: str | None = None,
    *,
    planned: bool = False,
    cause: str = "fault",
) -> None:
    argv = ["outage", "add", code, "--asset", asset, "--starts-at", starts_at, "--cause", cause]
    if ends_at is not None:
        argv += ["--ends-at", ends_at]
    if planned:
        argv.append("--planned")
    status, payload, _ = run(*argv)
    assert status == 0, payload


def _report(run: Runner, start: str = JAN[0], end: str = JAN[1], *extra: str) -> tuple[int, dict]:  # type: ignore[type-arg]
    status, payload, _ = run("outage", "reliability", "--from", start, "--to", end, *extra)
    assert isinstance(payload, dict), payload
    return status, payload["outage_reliability"]  # type: ignore[index,return-value]


def _sites(report: dict) -> dict:  # type: ignore[type-arg]
    return {row["site"]: row for row in report["sites"]}


def _seeded(run: Runner) -> None:
    _site(run)
    _asset(run)


# ---------------------------------------------------------------- empty scopes


def test_empty_fleet_has_undefined_availability_and_passes(run: Runner) -> None:
    status, report = _report(run)
    assert status == 0
    assert report["from"] == "2026-01-01T00:00:00Z"
    assert report["to"] == "2026-02-01T00:00:00Z"
    assert report["window_minutes"] == 44640
    assert report["window_seconds"] == 2678400
    assert report["site"] is None
    assert report["min_availability_bp"] == 9900
    assert report["assets"] == 0
    assert report["rated_w"] == 0
    assert report["outages"] == 0
    assert report["unplanned_outages"] == 0
    assert report["planned_outages"] == 0
    assert report["total_duration_minutes"] == 0
    assert report["total_duration_seconds"] == 0
    assert report["mean_duration_minutes"] is None
    assert report["median_duration_minutes"] is None
    assert report["p90_duration_minutes"] is None
    assert report["longest_outage"] is None
    assert report["longest_duration_minutes"] is None
    # No rated capacity: undefined, not a flattering 100%, and the
    # threshold does not judge what cannot be measured.
    assert report["availability_bp"] is None
    assert report["availability"] == "n/a"
    assert report["below_threshold"] is False
    assert report["sites"] == []
    assert report["sites_below_threshold"] == []
    assert report["open_outage_ages"] == []
    assert report["repeat_assets"] == []


def test_site_without_outages_is_fully_available(run: Runner) -> None:
    _seeded(run)
    status, report = _report(run)
    assert status == 0
    assert report["availability_bp"] == 10000
    assert report["availability"] == "100.00%"
    assert report["below_threshold"] is False
    site = _sites(report)["SITE-01"]
    assert site["assets"] == 1
    assert site["rated_w"] == 500000
    assert site["outages"] == 0
    assert site["availability_bp"] == 10000
    assert site["longest_outage_code"] is None
    assert site["oldest_open_age_minutes"] is None
    assert site["repeat_assets"] == 0


def test_site_without_assets_is_not_judged_even_at_perfect_floor(run: Runner) -> None:
    _site(run)
    status, report = _report(run, *JAN, "--min-availability-bp", "10000")
    assert status == 0
    assert report["availability_bp"] is None
    site = _sites(report)["SITE-01"]
    assert site["assets"] == 0
    assert site["availability_bp"] is None
    assert site["below_threshold"] is False
    assert report["sites_below_threshold"] == []


def test_outages_outside_window_leave_empty_window_clean(run: Runner) -> None:
    _seeded(run)
    _outage(run, "OUT-BEFORE", "PV-01", "2025-12-01T00:00:00Z", "2025-12-05T00:00:00Z")
    _outage(run, "OUT-AFTER", "PV-01", "2026-03-01T00:00:00Z", "2026-03-05T00:00:00Z")
    status, report = _report(run)
    assert status == 0
    assert report["outages"] == 0
    assert report["availability_bp"] == 10000
    assert report["longest_outage"] is None


# ---------------------------------------------------------------- basic indices


def test_single_outage_indices_and_availability(run: Runner) -> None:
    _seeded(run)
    _outage(run, "OUT-01", "PV-01", "2026-01-10T00:00:00Z", "2026-01-10T06:00:00Z")
    status, report = _report(run)
    assert status == 0
    assert report["outages"] == 1
    assert report["unplanned_outages"] == 1
    assert report["planned_outages"] == 0
    assert report["total_duration_minutes"] == 360
    assert report["total_duration_seconds"] == 21600
    assert report["planned_duration_minutes"] == 0
    assert report["mean_duration_minutes"] == 360
    assert report["median_duration_minutes"] == 360
    assert report["p90_duration_minutes"] == 360
    assert report["longest_duration_minutes"] == 360
    # (44640 - 360) / 44640 = 99.1935...% -> 9919bp, above the floor.
    assert report["availability_bp"] == 9919
    assert report["availability"] == "99.19%"
    assert report["below_threshold"] is False
    assert report["longest_outage"] == {
        "code": "OUT-01",
        "asset": "PV-01",
        "site": "SITE-01",
        "cause": "fault",
        "starts_at": "2026-01-10T00:00:00Z",
        "ends_at": "2026-01-10T06:00:00Z",
        "open": False,
        "duration_seconds": 21600,
        "duration_minutes": 360,
    }
    site = _sites(report)["SITE-01"]
    assert site["total_duration_minutes"] == 360
    assert site["availability_bp"] == 9919
    assert site["longest_outage_code"] == "OUT-01"


def test_default_threshold_breach_exits_one(run: Runner) -> None:
    _seeded(run)
    _outage(run, "OUT-01", "PV-01", "2026-01-10T00:00:00Z", "2026-01-12T00:00:00Z")
    status, report = _report(run)
    # Two days down of 31: 29/31 = 93.548...% -> 9355bp < 9900.
    assert report["availability_bp"] == 9355
    assert report["below_threshold"] is True
    assert report["sites_below_threshold"] == ["SITE-01"]
    assert status == 1


def test_threshold_is_exact_at_the_boundary(run: Runner) -> None:
    _seeded(run)
    _outage(run, "OUT-01", "PV-01", "2026-01-10T00:00:00Z", "2026-01-10T06:00:00Z")
    # Availability is 9919bp: a floor of exactly 9919 passes, 9920 fails.
    status, report = _report(run, *JAN, "--min-availability-bp", "9919")
    assert status == 0
    assert report["below_threshold"] is False
    status, report = _report(run, *JAN, "--min-availability-bp", "9920")
    assert status == 1
    assert report["below_threshold"] is True
    assert report["min_availability_bp"] == 9920


def test_zero_threshold_never_breaches_and_perfect_floor_always_does(run: Runner) -> None:
    _seeded(run)
    _outage(run, "OUT-01", "PV-01", "2026-01-01T00:00:00Z", "2026-02-01T00:00:00Z")
    status, report = _report(run, *JAN, "--min-availability-bp", "0")
    assert report["availability_bp"] == 0
    assert status == 0
    status, _ = _report(run, *JAN, "--min-availability-bp", "1")
    assert status == 1


def test_planned_outages_counted_but_never_charged(run: Runner) -> None:
    _seeded(run)
    _outage(
        run,
        "OUT-PLAN",
        "PV-01",
        "2026-01-05T00:00:00Z",
        "2026-01-05T10:00:00Z",
        planned=True,
        cause="maintenance",
    )
    _outage(run, "OUT-FAULT", "PV-01", "2026-01-10T00:00:00Z", "2026-01-10T01:00:00Z")
    status, report = _report(run)
    assert status == 0
    assert report["outages"] == 2
    assert report["unplanned_outages"] == 1
    assert report["planned_outages"] == 1
    assert report["total_duration_minutes"] == 60
    assert report["planned_duration_minutes"] == 600
    assert report["mean_duration_minutes"] == 60
    assert report["longest_outage"]["code"] == "OUT-FAULT"
    # Only the unplanned hour is charged: 9986.56bp -> 9987.
    assert report["availability_bp"] == 9987


def test_only_planned_outages_leave_duration_stats_empty(run: Runner) -> None:
    _seeded(run)
    _outage(
        run,
        "OUT-PLAN",
        "PV-01",
        "2026-01-05T00:00:00Z",
        "2026-01-06T00:00:00Z",
        planned=True,
        cause="maintenance",
    )
    status, report = _report(run)
    assert status == 0
    assert report["outages"] == 1
    assert report["unplanned_outages"] == 0
    assert report["total_duration_minutes"] == 0
    assert report["planned_duration_minutes"] == 1440
    assert report["mean_duration_minutes"] is None
    assert report["median_duration_minutes"] is None
    assert report["longest_outage"] is None
    assert report["availability_bp"] == 10000
    assert report["repeat_assets"] == []


# ---------------------------------------------------------------- clipping


def test_outage_clipped_at_window_start(run: Runner) -> None:
    _seeded(run)
    _outage(run, "OUT-01", "PV-01", "2025-12-31T12:00:00Z", "2026-01-01T12:00:00Z")
    status, report = _report(run)
    assert report["outages"] == 1
    assert report["total_duration_minutes"] == 720
    assert report["total_duration_seconds"] == 43200
    assert report["longest_outage"]["starts_at"] == "2025-12-31T12:00:00Z"
    # 720 clipped minutes down: 43920/44640 = 98.387% -> 9839bp.
    assert report["availability_bp"] == 9839
    assert status == 1


def test_outage_clipped_at_window_end(run: Runner) -> None:
    _seeded(run)
    _outage(run, "OUT-01", "PV-01", "2026-01-31T12:00:00Z", "2026-02-03T00:00:00Z")
    _, report = _report(run)
    assert report["outages"] == 1
    assert report["total_duration_minutes"] == 720
    assert report["longest_outage"]["ends_at"] == "2026-02-03T00:00:00Z"
    assert report["longest_outage"]["open"] is False


def test_outage_spanning_whole_window(run: Runner) -> None:
    _seeded(run)
    _outage(run, "OUT-01", "PV-01", "2025-12-01T00:00:00Z", "2026-03-01T00:00:00Z")
    status, report = _report(run)
    assert report["total_duration_minutes"] == 44640
    assert report["availability_bp"] == 0
    assert report["below_threshold"] is True
    assert status == 1


def test_touching_window_bounds_is_not_an_overlap(run: Runner) -> None:
    _seeded(run)
    _asset(run, "PV-02")
    # Ends exactly at the window start; starts exactly at its end.
    _outage(run, "OUT-BEFORE", "PV-01", "2025-12-31T00:00:00Z", "2026-01-01T00:00:00Z")
    _outage(run, "OUT-AFTER", "PV-02", "2026-02-01T00:00:00Z", "2026-02-02T00:00:00Z")
    status, report = _report(run)
    assert status == 0
    assert report["outages"] == 0
    assert report["availability_bp"] == 10000


def test_sub_minute_durations_floor_per_outage(run: Runner) -> None:
    _seeded(run)
    _asset(run, "PV-02")
    _outage(run, "OUT-90S", "PV-01", "2026-01-10T00:00:00Z", "2026-01-10T00:01:30Z")
    _outage(run, "OUT-45S", "PV-02", "2026-01-10T00:00:00Z", "2026-01-10T00:00:45Z")
    _, report = _report(run)
    assert report["outages"] == 2
    # Whole minutes floored per outage: 90s -> 1, 45s -> 0.
    assert report["total_duration_minutes"] == 1
    assert report["total_duration_seconds"] == 135
    assert report["mean_duration_minutes"] == 1  # (1 + 0) / 2 rounds half-up
    assert report["median_duration_minutes"] == 1
    assert report["longest_outage"]["code"] == "OUT-90S"
    assert report["longest_outage"]["duration_seconds"] == 90
    assert report["longest_outage"]["duration_minutes"] == 1


# ---------------------------------------------------------------- distribution


def _durations(run: Runner, minutes: list[int]) -> None:
    """One asset per outage, each down ``minutes`` from Jan 10 00:00."""
    _site(run)
    for index, duration in enumerate(minutes, start=1):
        _asset(run, f"PV-{index:02d}")
        hours, mins = divmod(duration, 60)
        _outage(
            run,
            f"OUT-{index:02d}",
            f"PV-{index:02d}",
            "2026-01-10T00:00:00Z",
            f"2026-01-10T{hours:02d}:{mins:02d}:00Z",
        )


def test_mean_median_p90_even_count(run: Runner) -> None:
    _durations(run, [60, 120, 180, 240])
    _, report = _report(run)
    assert report["total_duration_minutes"] == 600
    assert report["mean_duration_minutes"] == 150
    assert report["median_duration_minutes"] == 150  # (120 + 180) / 2
    assert report["p90_duration_minutes"] == 240  # rank ceil(0.9 * 4) = 4
    assert report["longest_duration_minutes"] == 240


def test_mean_median_p90_odd_count_with_outlier(run: Runner) -> None:
    _durations(run, [30, 90, 600])
    _, report = _report(run)
    assert report["total_duration_minutes"] == 720
    assert report["mean_duration_minutes"] == 240
    assert report["median_duration_minutes"] == 90
    assert report["p90_duration_minutes"] == 600  # rank ceil(0.9 * 3) = 3


def test_even_median_and_mean_round_half_up(run: Runner) -> None:
    _durations(run, [60, 121])
    _, report = _report(run)
    # (60 + 121) / 2 = 90.5 -> 91 for both mean and median.
    assert report["mean_duration_minutes"] == 91
    assert report["median_duration_minutes"] == 91
    assert report["p90_duration_minutes"] == 121


def test_p90_nearest_rank_with_ten_outages(run: Runner) -> None:
    _durations(run, [10, 20, 30, 40, 50, 60, 70, 80, 90, 100])
    _, report = _report(run)
    assert report["total_duration_minutes"] == 550
    assert report["mean_duration_minutes"] == 55
    assert report["median_duration_minutes"] == 55
    assert report["p90_duration_minutes"] == 90  # rank ceil(0.9 * 10) = 9, not the max
    assert report["longest_duration_minutes"] == 100


def test_longest_tie_goes_to_earliest_outage(run: Runner) -> None:
    _site(run)
    _asset(run, "PV-01")
    _asset(run, "PV-02")
    _outage(run, "OUT-LATE", "PV-01", "2026-01-20T00:00:00Z", "2026-01-20T02:00:00Z")
    _outage(run, "OUT-EARLY", "PV-02", "2026-01-05T00:00:00Z", "2026-01-05T02:00:00Z")
    _, report = _report(run)
    assert report["longest_duration_minutes"] == 120
    assert report["longest_outage"]["code"] == "OUT-EARLY"
    assert report["longest_outage"]["asset"] == "PV-02"


# ---------------------------------------------------------------- open outages


def test_open_outage_clips_at_window_end_and_ages(run: Runner) -> None:
    _seeded(run)
    _outage(run, "OUT-OPEN", "PV-01", "2026-01-30T00:00:00Z")
    status, report = _report(run)
    assert report["outages"] == 1
    assert report["open_outages"] == 1
    assert report["total_duration_minutes"] == 2880  # Jan 30 -> Feb 1
    assert report["longest_outage"]["open"] is True
    assert report["longest_outage"]["ends_at"] is None
    # Two days down of 31, same charge as a closed two-day outage.
    assert report["availability_bp"] == 9355
    assert status == 1
    assert report["open_outage_ages"] == [
        {
            "code": "OUT-OPEN",
            "asset": "PV-01",
            "site": "SITE-01",
            "cause": "fault",
            "planned": False,
            "starts_at": "2026-01-30T00:00:00Z",
            "age_minutes": 2880,
            "window_minutes": 2880,
        }
    ]
    assert _sites(report)["SITE-01"]["oldest_open_age_minutes"] == 2880


def test_open_outage_started_before_window_ages_from_its_start(run: Runner) -> None:
    _seeded(run)
    _outage(run, "OUT-OPEN", "PV-01", "2025-12-15T00:00:00Z")
    status, report = _report(run)
    assert report["total_duration_minutes"] == 44640  # clipped to the window
    assert report["availability_bp"] == 0
    assert status == 1
    age = report["open_outage_ages"][0]
    assert age["age_minutes"] == 69120  # Dec 15 -> Feb 1 is 48 days
    assert age["window_minutes"] == 44640


def test_planned_open_outage_is_aged_but_not_charged(run: Runner) -> None:
    _seeded(run)
    _outage(run, "OUT-PLAN", "PV-01", "2026-01-20T00:00:00Z", planned=True, cause="maintenance")
    status, report = _report(run)
    assert status == 0
    assert report["open_outages"] == 1
    assert report["unplanned_outages"] == 0
    assert report["planned_duration_minutes"] == 17280  # 12 days to Feb 1
    assert report["availability_bp"] == 10000
    age = report["open_outage_ages"][0]
    assert age["planned"] is True
    assert age["age_minutes"] == 17280
    assert age["window_minutes"] == 17280


def test_open_ages_sorted_oldest_first_across_sites(run: Runner) -> None:
    _site(run, "SITE-01")
    _asset(run, "PV-01", site="SITE-01")
    _asset(run, "PV-02", site="SITE-01")
    _site(run, "SITE-02")
    _asset(run, "PV-03", site="SITE-02")
    _outage(run, "OUT-NEW", "PV-01", "2026-01-31T00:00:00Z")
    _outage(run, "OUT-OLD", "PV-03", "2026-01-02T00:00:00Z")
    _outage(run, "OUT-MID", "PV-02", "2026-01-15T12:00:00Z")
    _, report = _report(run, *JAN, "--min-availability-bp", "0")
    assert [row["code"] for row in report["open_outage_ages"]] == [
        "OUT-OLD",
        "OUT-MID",
        "OUT-NEW",
    ]
    ages = {row["code"]: row["age_minutes"] for row in report["open_outage_ages"]}
    assert ages == {"OUT-OLD": 43200, "OUT-MID": 23760, "OUT-NEW": 1440}
    sites = _sites(report)
    assert sites["SITE-01"]["open_outages"] == 2
    assert sites["SITE-01"]["oldest_open_age_minutes"] == 23760
    assert sites["SITE-02"]["open_outages"] == 1
    assert sites["SITE-02"]["oldest_open_age_minutes"] == 43200


def test_open_outage_starting_at_window_end_is_excluded(run: Runner) -> None:
    _seeded(run)
    _outage(run, "OUT-OPEN", "PV-01", "2026-02-01T00:00:00Z")
    status, report = _report(run)
    assert status == 0
    assert report["outages"] == 0
    assert report["open_outage_ages"] == []


# ---------------------------------------------------------------- availability math


def test_availability_is_rated_weighted_within_a_site(run: Runner) -> None:
    _site(run)
    _asset(run, "PV-BIG", rated_kw=900)
    _asset(run, "PV-SMALL", rated_kw=100)
    # The small asset is down for the whole one-day window: a tenth
    # of the site's capacity, so availability is exactly 90%.
    _outage(run, "OUT-01", "PV-SMALL", "2026-01-10T00:00:00Z", "2026-01-11T00:00:00Z")
    status, report = _report(run, "2026-01-10", "2026-01-11")
    assert report["window_minutes"] == 1440
    assert report["rated_w"] == 1000000
    assert report["availability_bp"] == 9000
    assert report["below_threshold"] is True
    assert status == 1
    status, _ = _report(run, "2026-01-10", "2026-01-11", "--min-availability-bp", "9000")
    assert status == 0


def test_overlapping_outages_union_for_availability_but_sum_for_duration(
    run: Runner,
) -> None:
    _seeded(run)
    # Two records of overlapping downtime on one asset: duration
    # statistics sum records as recorded (600 + 600), availability
    # unions them (00:00-15:00 = 900 of 1440 minutes down).
    _outage(run, "OUT-01", "PV-01", "2026-01-10T00:00:00Z", "2026-01-10T10:00:00Z")
    _outage(run, "OUT-02", "PV-01", "2026-01-10T05:00:00Z", "2026-01-10T15:00:00Z")
    _, report = _report(run, "2026-01-10", "2026-01-11", "--min-availability-bp", "0")
    assert report["outages"] == 2
    assert report["total_duration_minutes"] == 1200
    assert report["availability_bp"] == 3750  # (1440 - 900) / 1440
    assert [row["asset"] for row in report["repeat_assets"]] == ["PV-01"]


def test_fleet_availability_weights_sites_by_capacity(run: Runner) -> None:
    _site(run, "SITE-A")
    _asset(run, "PV-A", site="SITE-A", rated_kw=900)
    _site(run, "SITE-B")
    _asset(run, "PV-B", site="SITE-B", rated_kw=100)
    _outage(run, "OUT-01", "PV-A", "2026-01-10T00:00:00Z", "2026-01-11T00:00:00Z")
    _, report = _report(run, *JAN, "--min-availability-bp", "0")
    sites = _sites(report)
    # Site A: 30/31 up -> 9677bp. Site B untouched. Fleet: 0.9 of
    # capacity down one day of 31 -> 10000 * 30.1/31 = 9710bp.
    assert sites["SITE-A"]["availability_bp"] == 9677
    assert sites["SITE-B"]["availability_bp"] == 10000
    assert report["availability_bp"] == 9710
    assert report["rated_w"] == 1000000
    assert report["assets"] == 2


def test_failing_site_exits_one_even_when_fleet_passes(run: Runner) -> None:
    _site(run, "SITE-BIG")
    _asset(run, "PV-BIG", site="SITE-BIG", rated_kw=10000)
    _site(run, "SITE-SMALL")
    _asset(run, "PV-SMALL", site="SITE-SMALL", rated_kw=10)
    _outage(run, "OUT-01", "PV-SMALL", "2026-01-01T00:00:00Z", "2026-01-16T00:00:00Z")
    status, report = _report(run)
    # Small site: 16/31 up -> 5161bp. Fleet barely notices: 9995bp.
    assert report["availability_bp"] == 9995
    assert report["below_threshold"] is False
    assert report["sites_below_threshold"] == ["SITE-SMALL"]
    assert _sites(report)["SITE-SMALL"]["below_threshold"] is True
    assert _sites(report)["SITE-BIG"]["below_threshold"] is False
    assert status == 1


def test_planned_asset_outages_are_out_of_scope(run: Runner) -> None:
    _site(run)
    _asset(run, "PV-LIVE")
    _asset(run, "PV-FUTURE", operating=False)  # still planned
    _outage(run, "OUT-FUTURE", "PV-FUTURE", "2026-01-05T00:00:00Z", "2026-01-20T00:00:00Z")
    status, report = _report(run)
    assert status == 0
    assert report["assets"] == 1
    assert report["outages"] == 0
    assert report["availability_bp"] == 10000
    assert _sites(report)["SITE-01"]["assets"] == 1


def test_installed_but_not_operating_asset_is_in_scope(run: Runner) -> None:
    _site(run)
    _asset(run, "PV-01", operating=False)
    assert run("asset", "status", "PV-01", "installed")[0] == 0
    _outage(run, "OUT-01", "PV-01", "2026-01-10T00:00:00Z", "2026-01-10T06:00:00Z")
    _, report = _report(run)
    assert report["assets"] == 1
    assert report["outages"] == 1
    assert report["availability_bp"] == 9919


# ---------------------------------------------------------------- site filter


def test_site_filter_scopes_every_section(run: Runner) -> None:
    _site(run, "SITE-01")
    _asset(run, "PV-01", site="SITE-01")
    _asset(run, "PV-02", site="SITE-01")
    _site(run, "SITE-02")
    _asset(run, "PV-03", site="SITE-02")
    _outage(run, "OUT-01", "PV-01", "2026-01-05T00:00:00Z", "2026-01-05T02:00:00Z")
    _outage(run, "OUT-02", "PV-01", "2026-01-06T00:00:00Z", "2026-01-06T03:00:00Z")
    _outage(run, "OUT-03", "PV-02", "2026-01-20T00:00:00Z")
    _outage(run, "OUT-04", "PV-03", "2026-01-05T00:00:00Z", "2026-01-25T00:00:00Z")
    status, report = _report(run, *JAN, "--site", "SITE-01", "--min-availability-bp", "0")
    assert status == 0
    assert report["site"] == "SITE-01"
    assert [row["site"] for row in report["sites"]] == ["SITE-01"]
    assert report["outages"] == 3
    assert report["total_duration_minutes"] == 120 + 180 + 17280
    assert report["longest_outage"]["code"] == "OUT-03"
    assert [row["code"] for row in report["open_outage_ages"]] == ["OUT-03"]
    assert [row["asset"] for row in report["repeat_assets"]] == ["PV-01"]
    # The fleet block equals the single site's block under a filter.
    site = report["sites"][0]
    for key in ("assets", "rated_w", "outages", "availability_bp", "total_duration_minutes"):
        assert report[key] == site[key], key


def test_unknown_site_is_refused(run: Runner) -> None:
    _seeded(run)
    status, payload, _ = run(
        "outage", "reliability", "--from", JAN[0], "--to", JAN[1], "--site", "NOPE-01"
    )
    assert status == 1
    assert payload["error"] == "site_not_found"  # type: ignore[index]


def test_per_site_rows_cover_quiet_sites(run: Runner) -> None:
    _site(run, "SITE-QUIET")
    _asset(run, "PV-Q", site="SITE-QUIET")
    _site(run, "SITE-BUSY")
    _asset(run, "PV-B", site="SITE-BUSY")
    _outage(run, "OUT-01", "PV-B", "2026-01-10T00:00:00Z", "2026-01-10T06:00:00Z")
    _, report = _report(run)
    assert [row["site"] for row in report["sites"]] == ["SITE-BUSY", "SITE-QUIET"]
    quiet = _sites(report)["SITE-QUIET"]
    assert quiet["outages"] == 0
    assert quiet["availability_bp"] == 10000
    assert quiet["mean_duration_minutes"] is None
    assert report["outages"] == 1
    assert report["longest_outage"]["site"] == "SITE-BUSY"


# ---------------------------------------------------------------- repeat assets


def test_repeat_assets_ranked_and_planned_only_excluded(run: Runner) -> None:
    _site(run)
    for code in ("PV-A", "PV-B", "PV-C", "PV-D"):
        _asset(run, code)
    # PV-A: three unplanned, 60 + 120 + 180 = 360 minutes.
    _outage(run, "OUT-A1", "PV-A", "2026-01-02T00:00:00Z", "2026-01-02T01:00:00Z")
    _outage(run, "OUT-A2", "PV-A", "2026-01-03T00:00:00Z", "2026-01-03T02:00:00Z")
    _outage(run, "OUT-A3", "PV-A", "2026-01-04T00:00:00Z", "2026-01-04T03:00:00Z")
    # PV-B: two unplanned totalling more minutes than PV-A.
    _outage(run, "OUT-B1", "PV-B", "2026-01-02T00:00:00Z", "2026-01-02T10:00:00Z")
    _outage(run, "OUT-B2", "PV-B", "2026-01-03T00:00:00Z", "2026-01-03T10:00:00Z")
    # PV-C: one unplanned. PV-D: two planned only -- not a repeat.
    _outage(run, "OUT-C1", "PV-C", "2026-01-02T00:00:00Z", "2026-01-02T05:00:00Z")
    _outage(
        run,
        "OUT-D1",
        "PV-D",
        "2026-01-02T00:00:00Z",
        "2026-01-02T05:00:00Z",
        planned=True,
        cause="maintenance",
    )
    _outage(
        run,
        "OUT-D2",
        "PV-D",
        "2026-01-03T00:00:00Z",
        "2026-01-03T05:00:00Z",
        planned=True,
        cause="maintenance",
    )
    _, report = _report(run, *JAN, "--min-availability-bp", "0")
    assert report["repeat_assets"] == [
        {
            "asset": "PV-A",
            "site": "SITE-01",
            "outages": 3,
            "total_duration_minutes": 360,
            "longest_duration_minutes": 180,
            "open_outages": 0,
        },
        {
            "asset": "PV-B",
            "site": "SITE-01",
            "outages": 2,
            "total_duration_minutes": 1200,
            "longest_duration_minutes": 600,
            "open_outages": 0,
        },
    ]
    assert _sites(report)["SITE-01"]["repeat_assets"] == 2


def test_repeat_asset_counts_its_open_outage(run: Runner) -> None:
    _seeded(run)
    _outage(run, "OUT-01", "PV-01", "2026-01-05T00:00:00Z", "2026-01-05T01:00:00Z")
    _outage(run, "OUT-02", "PV-01", "2026-01-31T00:00:00Z")
    _, report = _report(run, *JAN, "--min-availability-bp", "0")
    assert report["repeat_assets"] == [
        {
            "asset": "PV-01",
            "site": "SITE-01",
            "outages": 2,
            "total_duration_minutes": 60 + 1440,
            "longest_duration_minutes": 1440,
            "open_outages": 1,
        }
    ]


def test_repeat_tie_breaks_by_minutes_then_code(run: Runner) -> None:
    _site(run)
    for code in ("PV-A", "PV-B", "PV-C"):
        _asset(run, code)
    for asset, hours in (("PV-A", 1), ("PV-B", 3), ("PV-C", 3)):
        _outage(
            run, f"OUT-{asset}-1", asset, "2026-01-02T00:00:00Z", f"2026-01-02T{hours:02d}:00:00Z"
        )
        _outage(
            run, f"OUT-{asset}-2", asset, "2026-01-03T00:00:00Z", f"2026-01-03T{hours:02d}:00:00Z"
        )
    _, report = _report(run, *JAN, "--min-availability-bp", "0")
    # All have two outages; PV-B/PV-C tie on minutes, code breaks it.
    assert [row["asset"] for row in report["repeat_assets"]] == ["PV-B", "PV-C", "PV-A"]


# ---------------------------------------------------------------- window parsing


def test_date_and_timestamp_bounds_agree(run: Runner) -> None:
    _seeded(run)
    _outage(run, "OUT-01", "PV-01", "2026-01-10T00:00:00Z", "2026-01-10T06:00:00Z")
    _, by_date = _report(run)
    _, by_stamp = _report(run, "2026-01-01T00:00:00Z", "2026-02-01T00:00:00Z")
    assert by_date == by_stamp


def test_sub_day_timestamp_window(run: Runner) -> None:
    _seeded(run)
    _outage(run, "OUT-01", "PV-01", "2026-01-10T00:00:00Z", "2026-01-10T06:00:00Z")
    _, report = _report(
        run, "2026-01-10T03:00:00Z", "2026-01-10T15:00:00Z", "--min-availability-bp", "0"
    )
    assert report["window_minutes"] == 720
    assert report["total_duration_minutes"] == 180  # clipped to 03:00-06:00
    assert report["availability_bp"] == 7500  # 9 of 12 hours up


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("2026-01-01", "2026-01-01"),  # empty window
        ("2026-02-01", "2026-01-01"),  # reversed
        ("2026-01-10T06:00:00Z", "2026-01-10T06:00:00Z"),
        ("2026-01-10T07:00:00Z", "2026-01-10T06:00:00Z"),
    ],
)
def test_bad_period_is_refused(run: Runner, start: str, end: str) -> None:
    _seeded(run)
    status, payload, _ = run("outage", "reliability", "--from", start, "--to", end)
    assert status == 2
    assert payload["error"] == "bad_period"  # type: ignore[index]


@pytest.mark.parametrize(
    ("start", "code"),
    [
        ("2026-13-01", "bad_date"),
        ("not-a-date", "bad_timestamp"),
        ("2026-01-01T00:00:00", "naive_timestamp"),
        ("2026-01-01T99:00:00Z", "bad_timestamp"),
    ],
)
def test_bad_bounds_are_refused(run: Runner, start: str, code: str) -> None:
    status, payload, _ = run("outage", "reliability", "--from", start, "--to", JAN[1])
    assert status == 2
    assert payload["error"] == code  # type: ignore[index]


@pytest.mark.parametrize("threshold", ["-1", "10001", "99999"])
def test_out_of_range_threshold_is_refused(run: Runner, threshold: str) -> None:
    _seeded(run)
    status, payload, _ = run(
        "outage",
        "reliability",
        "--from",
        JAN[0],
        "--to",
        JAN[1],
        "--min-availability-bp",
        threshold,
    )
    assert status == 2
    assert payload["error"] == "percent_out_of_range"  # type: ignore[index]


# ---------------------------------------------------------------- surface


def test_report_is_read_only(run: Runner) -> None:
    _seeded(run)
    _outage(run, "OUT-01", "PV-01", "2026-01-10T00:00:00Z", "2026-01-10T06:00:00Z")
    _outage(run, "OUT-02", "PV-01", "2026-01-20T00:00:00Z")
    first_status, first = _report(run)
    second_status, second = _report(run)
    assert (first_status, first) == (second_status, second)
    status, payload, _ = run("outage", "list")
    assert status == 0
    assert [row["code"] for row in payload["outages"]] == ["OUT-01", "OUT-02"]  # type: ignore[index]


def test_text_rendering_names_the_chase_lists(run: Runner) -> None:
    _site(run, "SITE-01")
    _asset(run, "PV-01", site="SITE-01")
    _outage(run, "OUT-01", "PV-01", "2026-01-05T00:00:00Z", "2026-01-05T02:00:00Z")
    _outage(run, "OUT-02", "PV-01", "2026-01-20T00:00:00Z")
    status, _, text = run("outage", "reliability", "--from", JAN[0], "--to", JAN[1], as_json=False)
    assert status == 1  # open since Jan 20 breaches the 99% floor
    assert "fleet 2026-01-01T00:00:00Z..2026-02-01T00:00:00Z: 2 outages" in text
    assert "availability" in text
    assert "below threshold: SITE-01" in text
    assert "open OUT-02 on PV-01 at SITE-01 since 2026-01-20T00:00:00Z" in text
    assert "age 17280m (17280m in window)" in text
    assert "repeat PV-01 at SITE-01: 2 outages" in text
    assert "SITE-01" in text


def test_leaf_is_a_documented_read() -> None:
    leaves = leaf_commands(build_parser())
    assert "outage reliability" in leaves
    assert "outage reliability" not in MUTATING
    docs = Path("docs/commands.md").read_text(encoding="utf-8")
    assert "`outage reliability --from DATE --to DATE" in docs


def test_queries_do_not_grow_with_fleet(run: Runner, db_path: Path) -> None:
    for index in range(1, 6):
        _site(run, f"SITE-{index:02d}")
        _asset(run, f"PV-{index:02d}", site=f"SITE-{index:02d}")
        _outage(
            run,
            f"OUT-{index:02d}",
            f"PV-{index:02d}",
            "2026-01-10T00:00:00Z",
            "2026-01-10T06:00:00Z",
        )
    with Store(db_path) as store:
        statements: list[str] = []
        store.conn.set_trace_callback(statements.append)
        try:
            report = outage_reliability.reliability_report(
                store,
                start=parse_instant("2026-01-01T00:00:00Z"),
                end=parse_instant("2026-02-01T00:00:00Z"),
            )
        finally:
            store.conn.set_trace_callback(None)
    selects = [s for s in statements if s.lstrip().upper().startswith("SELECT")]
    assert report["outages"] == 5
    assert len(report["sites"]) == 5  # type: ignore[arg-type]
    # Sites, installed assets, shared outage windows: three queries
    # however many sites/assets/outages the fleet holds.
    assert len(selects) <= 3
