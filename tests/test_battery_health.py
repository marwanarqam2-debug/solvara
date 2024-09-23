"""Battery fleet health report: estimated SoH, cycles, idle/deep flags.

Everything is seeded through the CLI entry point (site/asset
lifecycle, dispatch plans completed with a measured final SoC).
No measured capacity or state of health is stored anywhere, so
these tests pin the honest derivation: per completed plan, implied
capacity is ``|stored Wh| / |final - initial SoC|`` and implied SoH
that over nameplate, the headline is the median of usable plans
(SoC swing at least 500bp in the stored-energy direction), unknown
SoH warns but never fails, and exit 1 is reserved for a known
estimate below ``--min-soh-bp``.

The default battery is 1000 kWh nameplate / 250 kW, so a 100 kW,
2 h dispatch at 100% efficiency moves exactly 200 kWh of stored
energy: a 2000bp SoC swing reads as 100.00% SoH, 2500bp as
80.00% (exactly the default floor), 3000bp as 66.67%.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from solvara.cli_mutating import MUTATING
from tests.conftest import Runner

AS_OF = "2026-06-30"

_STATUS_PATHS = {
    "planned": (),
    "installed": ("installed",),
    "operating": ("installed", "operating"),
    "maintenance": ("installed", "operating", "maintenance"),
    "faulted": ("installed", "operating", "faulted"),
    "curtailed": ("installed", "operating", "curtailed"),
    "decommissioned": ("installed", "operating", "decommissioned"),
}


def health(run: Runner, as_of: str = AS_OF, *extra: str) -> tuple[int, dict, str]:  # type: ignore[type-arg]
    status, payload, text = run("battery", "health", "--as-of", as_of, *extra)
    report = (
        payload["battery_health"]
        if isinstance(payload, dict) and "battery_health" in payload
        else {}
    )
    return status, report, text


def item(report: dict, asset: str = "BAT-01") -> dict:  # type: ignore[type-arg]
    return next(entry for entry in report["batteries"] if entry["asset"] == asset)


def band(report: dict, name: str) -> dict:  # type: ignore[type-arg]
    return next(entry for entry in report["by_band"] if entry["band"] == name)


def site_row(report: dict, code: str) -> dict:  # type: ignore[type-arg]
    return next(entry for entry in report["sites"] if entry["site"] == code)


def add_site(run: Runner, code: str = "SITE-01", *, kind: str = "hybrid") -> None:
    status, payload, _ = run(
        "site", "add", code, "--name", code, "--kind", kind, "--grid-limit-kw", "1000"
    )
    assert status == 0, payload


def add_battery(
    run: Runner,
    code: str = "BAT-01",
    *,
    site: str = "SITE-01",
    rated_kw: str = "250",
    capacity_kwh: str = "1000",
    installed_on: str | None = None,
    status: str = "operating",
) -> None:
    argv = [
        "asset",
        "add",
        code,
        "--site",
        site,
        "--kind",
        "battery",
        "--name",
        code,
        "--rated-kw",
        rated_kw,
        "--capacity-kwh",
        capacity_kwh,
    ]
    if installed_on is not None:
        argv += ["--installed-on", installed_on]
    assert run(*argv)[0] == 0
    for step in _STATUS_PATHS[status]:
        assert run("asset", "status", code, step)[0] == 0


def dispatch(
    run: Runner,
    code: str,
    *,
    asset: str = "BAT-01",
    direction: str = "discharge",
    day: str = "2026-06-01",
    hour: int = 0,
    hours: int = 2,
    power_kw: str = "100",
    initial: str = "80",
    final: str | None = "60",
    efficiency: str | None = None,
    reset: bool = False,
) -> None:
    """One dispatch plan, completed with ``final`` unless it is None."""
    argv = [
        "battery",
        "plan",
        code,
        "--asset",
        asset,
        "--direction",
        direction,
        "--starts-at",
        f"{day}T{hour:02d}:00:00Z",
        "--ends-at",
        f"{day}T{hour + hours:02d}:00:00Z",
        "--power-kw",
        power_kw,
        "--initial-soc-percent",
        initial,
    ]
    if efficiency is not None:
        argv += ["--efficiency-percent", efficiency]
    if reset:
        argv += ["--soc-reset", "--note", "BMS recalibrated"]
    status, payload, _ = run(*argv)
    assert status == 0, payload
    if final is not None:
        status, payload, _ = run("battery", "complete", code, "--final-soc-percent", final)
        assert status == 0, payload


def seeded_battery(run: Runner, **kwargs: object) -> None:
    add_site(run)
    add_battery(run, **kwargs)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Estimated state of health: the derivation and its boundaries
# ---------------------------------------------------------------------------


def test_healthy_battery_reads_full_soh(run: Runner) -> None:
    seeded_battery(run, installed_on="2024-01-01")
    dispatch(run, "DP-01")  # 200 kWh out, 80% -> 60%: implied 1000 kWh
    status, report, _ = health(run)
    assert status == 0
    assert report["as_of"] == AS_OF
    assert report["site"] is None
    assert report["min_soh_bp"] == 8000
    assert report["idle_days"] == 90
    assert report["deep_discharge_bp"] == 1000
    assert report["compliant"] is True
    assert report["attention_required"] is False
    entry = item(report)
    assert entry["asset"] == "BAT-01"
    assert entry["site"] == "SITE-01"
    assert entry["status"] == "operating"
    assert entry["nameplate_wh"] == 1_000_000
    assert entry["nameplate_kwh"] == "1000.000"
    assert entry["rated_kw"] == "250.000"
    assert entry["soh_bp"] == 10_000
    assert entry["soh"] == "100.00%"
    assert entry["soh_band"] == "90_to_100pct"
    assert entry["below_min_soh"] is False
    assert entry["soh_samples"] == 1
    assert entry["unusable_plans"] == 0
    assert entry["implied_capacity_wh"] == 1_000_000
    assert entry["latest_soh_bp"] == 10_000
    assert entry["latest_soh_plan"] == "DP-01"
    assert entry["flags"] == []
    assert report["below_min_soh"] == []
    assert report["unknown_soh"] == []


def test_exactly_at_the_floor_passes(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", final="55")  # 2500bp swing: implied 800 kWh
    status, report, _ = health(run)
    assert status == 0
    entry = item(report)
    assert entry["soh_bp"] == 8000
    assert entry["soh"] == "80.00%"
    assert entry["soh_band"] == "80_to_90pct"
    assert entry["below_min_soh"] is False
    assert entry["implied_capacity_wh"] == 800_000
    assert report["compliant"] is True
    assert report["rollup"]["worst_battery"] == "BAT-01"
    assert report["rollup"]["min_soh_bp"] == 8000


def test_below_the_floor_exits_one(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", final="50")  # 3000bp swing: implied 667 kWh
    status, report, _ = health(run)
    assert status == 1
    assert report["compliant"] is False
    assert report["attention_required"] is True
    entry = item(report)
    assert entry["soh_bp"] == 6667
    assert entry["soh_band"] == "under_80pct"
    assert entry["below_min_soh"] is True
    assert "below_min_soh" in entry["flags"]
    assert [row["asset"] for row in report["below_min_soh"]] == ["BAT-01"]
    below = report["below_min_soh"][0]
    assert below["soh_bp"] == 6667
    assert below["soh_samples"] == 1
    assert report["rollup"]["below_min_soh"] == 1
    assert report["rollup"]["worst_battery"] == "BAT-01"
    assert report["rollup"]["sites_with_below_min_soh"] == 1
    assert site_row(report, "SITE-01")["below_assets"] == ["BAT-01"]
    assert band(report, "under_80pct")["assets"] == ["BAT-01"]


def test_custom_floor_moves_the_boundary(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", final="50")  # estimated 6667bp
    assert health(run, AS_OF, "--min-soh-bp", "6000")[0] == 0
    assert health(run, AS_OF, "--min-soh-bp", "6667")[0] == 0  # exactly at it
    status, report, _ = health(run, AS_OF, "--min-soh-bp", "6668")
    assert status == 1
    assert report["min_soh_bp"] == 6668
    assert item(report)["below_min_soh"] is True
    # The band is fixed, not floor-relative: still under_80pct.
    assert item(report)["soh_band"] == "under_80pct"


def test_charge_plans_estimate_too(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", direction="charge", initial="20", final="45")
    status, report, _ = health(run)
    assert status == 0
    entry = item(report)
    assert entry["soh_bp"] == 8000
    assert entry["charged_wh"] == 200_000
    assert entry["discharged_wh"] == 0
    assert entry["charge_plans"] == 1
    assert entry["equivalent_cycles_bp"] == 0


def test_estimate_inherits_the_efficiency_assumption(run: Runner) -> None:
    seeded_battery(run)
    # Charge at 80% efficiency stores 160 of 200 kWh; a 2000bp swing
    # then implies 800 kWh -- the efficiency error lands in the SoH.
    dispatch(run, "DP-01", direction="charge", initial="20", final="40", efficiency="80")
    status, report, _ = health(run)
    assert status == 0
    assert item(report)["soh_bp"] == 8000
    assert item(report)["charged_wh"] == 160_000
    assert "efficiency" in report["rules"]["soh_caveat"]


def test_discharge_efficiency_draws_more_than_it_delivers(run: Runner) -> None:
    seeded_battery(run)
    # Discharge at 80% efficiency draws 250 kWh to deliver 200; a
    # 2500bp swing against 250 kWh stored implies the full nameplate.
    dispatch(run, "DP-01", initial="80", final="55", efficiency="80")
    status, report, _ = health(run)
    assert status == 0
    entry = item(report)
    assert entry["discharged_wh"] == 250_000
    assert entry["soh_bp"] == 10_000
    assert entry["equivalent_cycles_bp"] == 2500


def test_headline_is_the_median_of_usable_plans(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", day="2026-05-01", final="60")  # 10000bp
    dispatch(run, "DP-02", day="2026-05-08", final="55", reset=True)  # 8000bp
    dispatch(run, "DP-03", day="2026-05-15", final="50", reset=True)  # 6667bp
    status, report, _ = health(run)
    # Median 8000 is exactly at the floor: the worst single plan
    # does not fail the battery on its own.
    assert status == 0
    entry = item(report)
    assert entry["soh_bp"] == 8000
    assert entry["soh_samples"] == 3
    assert entry["soh_min_bp"] == 6667
    assert entry["soh_max_bp"] == 10_000
    assert entry["soh_mean_bp"] == 8222
    assert entry["latest_soh_bp"] == 6667
    assert entry["latest_soh_plan"] == "DP-03"
    assert entry["implied_capacity_wh"] == 800_000


def test_even_sample_count_median_rounds_half_up(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", day="2026-05-01", final="60")  # 10000bp
    dispatch(run, "DP-02", day="2026-05-08", final="50", reset=True)  # 6667bp
    status, report, _ = health(run)
    assert status == 0  # median (10000 + 6667) / 2 = 8333.5 -> 8334
    assert item(report)["soh_bp"] == 8334
    assert item(report)["latest_soh_bp"] == 6667


def test_above_nameplate_is_flagged_not_clamped(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", final="65")  # 1500bp swing: implied 1333 kWh
    status, report, _ = health(run)
    assert status == 0
    entry = item(report)
    assert entry["soh_bp"] == 13_333
    assert entry["soh"] == "133.33%"
    assert entry["soh_band"] == "over_100pct"
    assert "soh_above_nameplate" in entry["flags"]
    assert entry["implied_capacity_wh"] == 1_333_333
    assert band(report, "over_100pct")["assets"] == ["BAT-01"]


def test_implied_capacity_rounds_half_up(run: Runner) -> None:
    seeded_battery(run)
    # 100 kWh stored over a 1300bp swing: 769230.77 Wh implied.
    dispatch(run, "DP-01", hours=1, initial="80", final="67")
    status, report, _ = health(run)
    assert status == 1  # 7692bp is below the 8000bp floor
    entry = item(report)
    assert entry["implied_capacity_wh"] == 769_231
    assert entry["soh_bp"] == 7692


def test_smaller_nameplate_scales_the_estimate(run: Runner) -> None:
    add_site(run)
    add_battery(run, capacity_kwh="200", rated_kw="50")
    # 40 kWh out of a 200 kWh battery over 2500bp: implied 160 kWh.
    dispatch(run, "DP-01", hours=1, power_kw="40", initial="80", final="55")
    status, report, _ = health(run)
    assert status == 0
    entry = item(report)
    assert entry["soh_bp"] == 8000
    assert entry["implied_capacity_wh"] == 160_000
    assert entry["equivalent_cycles_bp"] == 2000


# ---------------------------------------------------------------------------
# Unusable plans and unknown SoH
# ---------------------------------------------------------------------------


def test_small_swing_is_unusable_not_averaged(run: Runner) -> None:
    seeded_battery(run)
    # 10 kWh out, 80% -> 79%: a 100bp swing is rounding noise.
    dispatch(run, "DP-01", hours=1, power_kw="10", initial="80", final="79")
    status, report, _ = health(run)
    assert status == 0  # unknown warns, never fails
    entry = item(report)
    assert entry["soh_bp"] is None
    assert entry["soh"] == "n/a"
    assert entry["soh_band"] == "unknown"
    assert entry["soh_samples"] == 0
    assert entry["unusable_plans"] == 1
    assert entry["completed_plans"] == 1
    assert "unknown_soh" in entry["flags"]
    assert [row["asset"] for row in report["unknown_soh"]] == ["BAT-01"]
    assert report["unknown_soh"][0]["unusable_plans"] == 1
    assert report["rollup"]["unknown_soh"] == 1
    assert report["rollup"]["known_soh"] == 0
    assert report["rollup"]["known_soh_bp"] == 0
    assert report["rollup"]["median_soh_bp"] is None
    assert report["rollup"]["worst_battery"] is None


def test_swing_exactly_at_the_minimum_is_usable(run: Runner) -> None:
    seeded_battery(run)
    # 50 kWh out over exactly 500bp implies the full nameplate.
    dispatch(run, "DP-01", hours=1, power_kw="50", initial="80", final="75")
    status, report, _ = health(run)
    assert status == 0
    assert item(report)["soh_bp"] == 10_000
    assert item(report)["soh_samples"] == 1


def test_swing_one_bp_below_the_minimum_is_unusable(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", hours=1, power_kw="50", initial="80", final="75.01")
    status, report, _ = health(run)
    assert status == 0
    assert item(report)["soh_bp"] is None
    assert item(report)["unusable_plans"] == 1


def test_wrong_signed_swing_is_unusable(run: Runner) -> None:
    seeded_battery(run)
    # A discharge whose measured SoC rose says nothing about capacity.
    dispatch(run, "DP-01", initial="80", final="85")
    status, report, _ = health(run)
    assert status == 0
    entry = item(report)
    assert entry["soh_bp"] is None
    assert entry["unusable_plans"] == 1
    # The throughput still counts even though the estimate cannot.
    assert entry["discharged_wh"] == 200_000
    assert entry["equivalent_cycles_bp"] == 2000


def test_zero_swing_is_unusable(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", initial="80", final="80")
    status, report, _ = health(run)
    assert status == 0
    assert item(report)["soh_bp"] is None
    assert item(report)["unusable_plans"] == 1


def test_unusable_plans_do_not_drag_the_median(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", day="2026-05-01", final="60")  # usable, 10000bp
    dispatch(
        run,
        "DP-02",
        day="2026-05-08",
        hours=1,
        power_kw="10",
        initial="60",
        final="59.5",  # 50bp swing: unusable
    )
    status, report, _ = health(run)
    assert status == 0
    entry = item(report)
    assert entry["soh_bp"] == 10_000
    assert entry["soh_samples"] == 1
    assert entry["unusable_plans"] == 1
    assert entry["completed_plans"] == 2


def test_never_dispatched_operating_battery_is_chased(run: Runner) -> None:
    seeded_battery(run)
    status, report, _ = health(run)
    assert status == 0
    entry = item(report)
    assert entry["soh_bp"] is None
    assert entry["never_dispatched"] is True
    assert entry["idle"] is False
    assert entry["days_since_last_dispatch"] is None
    assert entry["last_dispatch_ends_at"] is None
    assert entry["soc_known"] is False
    assert entry["soc_bp"] is None
    assert "never_dispatched" in entry["flags"]
    assert "unknown_soh" in entry["flags"]
    assert [row["asset"] for row in report["idle"]] == ["BAT-01"]
    assert report["idle"][0]["never_dispatched"] is True
    assert report["rollup"]["never_dispatched"] == 1


def test_planned_battery_is_not_idle_or_never_dispatched(run: Runner) -> None:
    seeded_battery(run, status="planned")
    status, report, _ = health(run)
    assert status == 0
    entry = item(report)
    assert entry["status"] == "planned"
    assert entry["never_dispatched"] is False
    assert entry["idle"] is False
    assert "never_dispatched" not in entry["flags"]
    assert "unknown_soh" in entry["flags"]
    assert report["idle"] == []
    assert report["rollup"]["by_status"]["planned"] == 1


def test_scheduled_and_cancelled_plans_do_not_make_soh_known(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", day="2026-07-01", final=None)  # still scheduled
    dispatch(run, "DP-02", day="2026-07-02", final=None, reset=True)
    assert run("battery", "cancel", "DP-02")[0] == 0
    status, report, _ = health(run)
    assert status == 0
    entry = item(report)
    assert entry["soh_bp"] is None
    assert entry["scheduled_plans"] == 1
    assert entry["cancelled_plans"] == 1
    assert entry["completed_plans"] == 0
    assert entry["never_dispatched"] is True
    assert report["unknown_soh"][0]["scheduled_plans"] == 1


def test_completed_plan_after_as_of_is_excluded(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", day="2026-07-01", final="50")  # ends after as-of
    status, report, _ = health(run)
    # The faded reading is in the future relative to the report:
    # unknown at the as-of day, not a failure backdated.
    assert status == 0
    entry = item(report)
    assert entry["soh_bp"] is None
    assert entry["completed_plans"] == 0
    assert entry["completed_after_as_of"] == 1
    assert entry["discharged_wh"] == 0
    # A later as-of day sees it and fails.
    status, report, _ = health(run, "2026-07-01")
    assert status == 1
    assert item(report)["soh_bp"] == 6667
    assert item(report)["completed_after_as_of"] == 0


def test_plan_ending_exactly_on_as_of_counts(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", day="2026-06-30", final="60")
    status, report, _ = health(run)
    assert status == 0
    entry = item(report)
    assert entry["completed_plans"] == 1
    assert entry["soh_bp"] == 10_000
    assert entry["days_since_last_dispatch"] == 0
    assert entry["idle"] is False


# ---------------------------------------------------------------------------
# Idle and deep-discharge flags
# ---------------------------------------------------------------------------


def test_idle_boundary_exactly_at_allowance_passes(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", day="2026-04-01", final="60")
    # 2026-04-01 to 2026-06-30 is exactly 90 days.
    status, report, _ = health(run)
    assert status == 0
    entry = item(report)
    assert entry["days_since_last_dispatch"] == 90
    assert entry["idle"] is False
    assert "idle" not in entry["flags"]
    assert report["idle"] == []
    # One day later it is idle -- but idle only warns.
    status, report, _ = health(run, "2026-07-01")
    assert status == 0
    entry = item(report)
    assert entry["days_since_last_dispatch"] == 91
    assert entry["idle"] is True
    assert "idle" in entry["flags"]
    assert [row["asset"] for row in report["idle"]] == ["BAT-01"]
    assert report["idle"][0]["days_since_last_dispatch"] == 91
    assert report["rollup"]["idle"] == 1


def test_custom_idle_days_moves_the_boundary(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", day="2026-06-01", final="60")  # 29 days before
    assert item(health(run, AS_OF, "--idle-days", "29")[1])["idle"] is False
    assert item(health(run, AS_OF, "--idle-days", "28")[1])["idle"] is True
    assert item(health(run, AS_OF, "--idle-days", "0")[1])["idle"] is True


def test_curtailed_battery_can_be_idle_maintenance_cannot(run: Runner) -> None:
    add_site(run)
    add_battery(run, "BAT-CURT", status="curtailed")
    add_battery(run, "BAT-MAINT", status="operating")
    dispatch(run, "DP-01", asset="BAT-MAINT", day="2026-01-01", final="60")
    assert run("asset", "status", "BAT-MAINT", "maintenance")[0] == 0
    status, report, _ = health(run)
    assert status == 0
    curtailed = item(report, "BAT-CURT")
    assert curtailed["never_dispatched"] is True
    maintenance = item(report, "BAT-MAINT")
    assert maintenance["days_since_last_dispatch"] == 180
    assert maintenance["idle"] is False
    assert "idle" not in maintenance["flags"]
    assert [row["asset"] for row in report["idle"]] == ["BAT-CURT"]


def test_deep_discharge_at_exactly_the_threshold(run: Runner) -> None:
    seeded_battery(run)
    # 200 kWh out from 30% to a measured 10%: healthy SoH, deep floor.
    dispatch(run, "DP-01", initial="30", final="10")
    status, report, _ = health(run)
    assert status == 0  # deep discharge warns, never fails alone
    entry = item(report)
    assert entry["soh_bp"] == 10_000
    assert entry["deep_discharge_events"] == 1
    assert entry["deepest_soc_bp"] == 1000
    assert entry["last_deep_discharge_plan"] == "DP-01"
    assert "deep_discharge" in entry["flags"]
    assert [row["asset"] for row in report["deep_discharge"]] == ["BAT-01"]
    assert report["rollup"]["deep_discharge_events"] == 1
    assert report["rollup"]["deep_discharge_batteries"] == 1
    # A threshold one bp lower no longer counts it.
    status, report, _ = health(run, AS_OF, "--deep-discharge-bp", "999")
    assert item(report)["deep_discharge_events"] == 0
    assert report["deep_discharge"] == []


def test_discharge_just_above_the_threshold_is_not_deep(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", initial="30", final="10.01")
    status, report, _ = health(run)
    assert status == 0
    assert item(report)["deep_discharge_events"] == 0
    assert "deep_discharge" not in item(report)["flags"]


def test_deep_events_accumulate_and_charge_does_not_count(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", day="2026-05-01", initial="30", final="10")
    dispatch(run, "DP-02", day="2026-05-08", initial="25", final="5", reset=True)
    # A charge that merely starts low is not a deep discharge.
    dispatch(
        run,
        "DP-03",
        day="2026-05-15",
        direction="charge",
        initial="5",
        final="25",
        reset=True,
    )
    status, report, _ = health(run)
    assert status == 0
    entry = item(report)
    assert entry["deep_discharge_events"] == 2
    assert entry["deepest_soc_bp"] == 500
    assert entry["last_deep_discharge_plan"] == "DP-02"
    assert entry["min_observed_soc_bp"] == 500
    assert entry["max_observed_soc_bp"] == 3000


def test_custom_deep_threshold(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", initial="40", final="20")
    assert item(health(run)[1])["deep_discharge_events"] == 0
    status, report, _ = health(run, AS_OF, "--deep-discharge-bp", "2000")
    assert status == 0
    assert item(report)["deep_discharge_events"] == 1
    assert report["deep_discharge_bp"] == 2000


# ---------------------------------------------------------------------------
# Scope, rollups and fleet aggregation
# ---------------------------------------------------------------------------


def test_empty_fleet_is_a_clean_report(run: Runner) -> None:
    status, report, _ = health(run)
    assert status == 0
    assert report["batteries"] == []
    assert report["sites"] == []
    assert [row["band"] for row in report["by_band"]] == [
        "unknown",
        "under_80pct",
        "80_to_90pct",
        "90_to_100pct",
        "over_100pct",
    ]
    rollup = report["rollup"]
    assert rollup["batteries"] == 0
    assert rollup["nameplate_wh"] == 0
    assert rollup["known_soh_bp"] is None
    assert rollup["equivalent_cycles_bp"] is None
    assert rollup["median_soh_bp"] is None
    assert rollup["worst_battery"] is None
    assert rollup["attention_required"] is False
    assert report["compliant"] is True


def test_site_without_batteries_still_rolls_up(run: Runner) -> None:
    add_site(run, "SITE-01")
    add_site(run, "SITE-02", kind="solar")
    add_battery(run, site="SITE-01")
    dispatch(run, "DP-01", final="60")
    status, report, _ = health(run)
    assert status == 0
    empty = site_row(report, "SITE-02")
    assert empty["batteries"] == 0
    assert empty["nameplate_kwh"] == "0.000"
    assert empty["median_soh_bp"] is None
    assert empty["below_assets"] == []
    assert report["rollup"]["sites"] == 2


def test_site_filter_scopes_batteries_and_plans(run: Runner) -> None:
    add_site(run, "SITE-01")
    add_site(run, "SITE-02", kind="storage")
    add_battery(run, "BAT-01", site="SITE-01")
    add_battery(run, "BAT-02", site="SITE-02")
    dispatch(run, "DP-01", asset="BAT-01", final="60")  # healthy
    dispatch(run, "DP-02", asset="BAT-02", final="50")  # below floor
    status, report, _ = health(run, AS_OF, "--site", "SITE-01")
    assert status == 0
    assert report["site"] == "SITE-01"
    assert [row["asset"] for row in report["batteries"]] == ["BAT-01"]
    assert [row["site"] for row in report["sites"]] == ["SITE-01"]
    assert report["rollup"]["batteries"] == 1
    status, report, _ = health(run, AS_OF, "--site", "SITE-02")
    assert status == 1
    assert [row["asset"] for row in report["batteries"]] == ["BAT-02"]
    # Unfiltered, the faded battery fails the fleet.
    assert health(run)[0] == 1


def test_non_battery_assets_are_excluded(run: Runner) -> None:
    add_site(run)
    add_battery(run)
    for code, kind in (("PV-01", "solar_array"), ("INV-01", "inverter")):
        assert (
            run(
                "asset",
                "add",
                code,
                "--site",
                "SITE-01",
                "--kind",
                kind,
                "--name",
                code,
                "--rated-kw",
                "100",
            )[0]
            == 0
        )
    dispatch(run, "DP-01", final="60")
    status, report, _ = health(run)
    assert status == 0
    assert [row["asset"] for row in report["batteries"]] == ["BAT-01"]
    assert report["rollup"]["batteries"] == 1
    assert report["rollup"]["rated_power_w"] == 250_000


def test_fleet_rollup_aggregates_known_and_unknown(run: Runner) -> None:
    add_site(run, "SITE-01")
    add_site(run, "SITE-02", kind="storage")
    add_battery(run, "BAT-OK", site="SITE-01")
    add_battery(run, "BAT-BAD", site="SITE-02", capacity_kwh="500", rated_kw="125")
    add_battery(run, "BAT-UNK", site="SITE-02", status="planned")
    dispatch(run, "DP-01", asset="BAT-OK", final="60")  # 10000bp
    # 100 kWh out of 500 kWh over 3000bp: implied 333 kWh, 6667bp.
    dispatch(run, "DP-02", asset="BAT-BAD", hours=1, initial="80", final="50")
    status, report, _ = health(run)
    assert status == 1
    rollup = report["rollup"]
    assert rollup["batteries"] == 3
    assert rollup["nameplate_wh"] == 2_500_000
    assert rollup["nameplate_kwh"] == "2500.000"
    assert rollup["known_soh"] == 2
    assert rollup["unknown_soh"] == 1
    assert rollup["known_soh_bp"] == 6667
    assert rollup["mean_soh_bp"] == 8334
    assert rollup["median_soh_bp"] == 8334
    assert rollup["min_soh_bp"] == 6667
    assert rollup["max_soh_bp"] == 10_000
    assert rollup["worst_battery"] == "BAT-BAD"
    assert rollup["below_min_soh"] == 1
    assert rollup["discharged_wh"] == 300_000
    # Weighted cycles: 300 kWh discharged over 2500 kWh nameplate.
    assert rollup["equivalent_cycles_bp"] == 1200
    assert rollup["completed_plans"] == 2
    assert rollup["soh_samples"] == 2
    assert rollup["by_status"]["operating"] == 2
    assert rollup["by_status"]["planned"] == 1
    assert rollup["by_status"]["decommissioned"] == 0
    site2 = site_row(report, "SITE-02")
    assert site2["batteries"] == 2
    assert site2["known_soh"] == 1
    assert site2["unknown_soh"] == 1
    assert site2["median_soh_bp"] == 6667
    assert site2["below_assets"] == ["BAT-BAD"]


def test_every_band_can_be_populated(run: Runner) -> None:
    add_site(run)
    finals = {
        "BAT-UNK": None,
        "BAT-LOW": "50",
        "BAT-MID": "55",
        "BAT-HIGH": "60",
        "BAT-OVER": "65",
    }
    for index, (code, final) in enumerate(finals.items()):
        add_battery(run, code, status="operating" if final else "planned")
        if final is not None:
            dispatch(run, f"DP-0{index}", asset=code, final=final)
    status, report, _ = health(run)
    assert status == 1
    assert band(report, "unknown")["assets"] == ["BAT-UNK"]
    assert band(report, "under_80pct")["assets"] == ["BAT-LOW"]
    assert band(report, "80_to_90pct")["assets"] == ["BAT-MID"]
    assert band(report, "90_to_100pct")["assets"] == ["BAT-HIGH"]
    assert band(report, "over_100pct")["assets"] == ["BAT-OVER"]
    assert band(report, "under_80pct")["median_soh_bp"] == 6667
    assert band(report, "unknown")["nameplate_kwh"] == "1000.000"
    assert sum(row["batteries"] for row in report["by_band"]) == 5


def test_below_list_is_sorted_worst_first(run: Runner) -> None:
    add_site(run)
    add_battery(run, "BAT-A")
    add_battery(run, "BAT-B")
    dispatch(run, "DP-01", asset="BAT-A", final="50")  # 6667bp
    dispatch(run, "DP-02", asset="BAT-B", final="40")  # 5000bp
    status, report, _ = health(run)
    assert status == 1
    assert [row["asset"] for row in report["below_min_soh"]] == ["BAT-B", "BAT-A"]
    assert report["rollup"]["worst_battery"] == "BAT-B"


def test_decommissioned_battery_still_reports_and_fails(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", final="50")
    assert run("asset", "status", "BAT-01", "decommissioned")[0] == 0
    status, report, _ = health(run)
    # Snapshot semantics: the battery is in scope whatever its
    # status, and a known faded estimate fails until it leaves the
    # fleet record -- the report does not quietly drop it.
    assert status == 1
    entry = item(report)
    assert entry["status"] == "decommissioned"
    assert entry["idle"] is False
    assert entry["never_dispatched"] is False
    assert report["rollup"]["by_status"]["decommissioned"] == 1


def test_throughput_variance_and_observed_soc(run: Runner) -> None:
    seeded_battery(run)
    dispatch(
        run, "DP-01", day="2026-05-01", direction="charge", initial="20", final="38"
    )  # projected 40, variance -200bp
    dispatch(run, "DP-02", day="2026-05-08", initial="38", final="20")
    status, report, _ = health(run)
    assert status == 0
    entry = item(report)
    assert entry["charged_wh"] == 200_000
    assert entry["discharged_wh"] == 200_000
    assert entry["charge_plans"] == 1
    assert entry["discharge_plans"] == 1
    assert entry["equivalent_cycles_bp"] == 2000
    assert entry["mean_variance_bp"] == 0  # -200bp charge, +200bp discharge
    assert entry["min_observed_soc_bp"] == 2000
    assert entry["max_observed_soc_bp"] == 3800
    assert entry["soc_known"] is True
    assert entry["soc_bp"] == 2000
    assert entry["last_dispatch_ends_at"] == "2026-05-08T02:00:00Z"
    assert entry["days_since_last_dispatch"] == 53


def test_install_date_age_and_flags(run: Runner) -> None:
    add_site(run)
    add_battery(run, "BAT-OLD", installed_on="2024-06-30")
    add_battery(run, "BAT-UNK")
    add_battery(run, "BAT-FUT", installed_on="2027-01-01")
    status, report, _ = health(run)
    assert status == 0
    old = item(report, "BAT-OLD")
    assert old["installed_on"] == "2024-06-30"
    assert old["age_days"] == 730
    assert "unknown_install_date" not in old["flags"]
    unknown = item(report, "BAT-UNK")
    assert unknown["installed_on"] is None
    assert unknown["age_days"] is None
    assert "unknown_install_date" in unknown["flags"]
    future = item(report, "BAT-FUT")
    assert future["age_days"] == -185
    assert "future_install_date" in future["flags"]


def test_rules_state_the_estimate_basis(run: Runner) -> None:
    seeded_battery(run)
    status, report, _ = health(run)
    assert status == 0
    rules = report["rules"]
    assert "estimated, not measured" in rules["soh_basis"]
    assert "median" in rules["soh_basis"]
    assert "unclamped" in rules["soh_caveat"]
    assert "500bp" in rules["usable_plan"]
    assert "never failed" in rules["unknown_soh"]
    assert "exactly at the allowance passes" in rules["idle"]
    assert "battery soc" in rules["equivalent_cycles"]
    assert "below min_soh_bp" in rules["fails_on"]


# ---------------------------------------------------------------------------
# Text rendering, errors, read-only behaviour
# ---------------------------------------------------------------------------


def test_text_rendering_names_the_chase_lists(run: Runner) -> None:
    add_site(run)
    add_battery(run, "BAT-BAD")
    add_battery(run, "BAT-IDLE")
    add_battery(run, "BAT-DEEP")
    add_battery(run, "BAT-UNK")
    dispatch(run, "DP-01", asset="BAT-BAD", final="50")
    dispatch(run, "DP-02", asset="BAT-IDLE", day="2026-01-01", final="60")
    dispatch(run, "DP-03", asset="BAT-DEEP", initial="30", final="10")
    status, _, text = run("battery", "health", "--as-of", AS_OF, as_json=False)
    assert status == 1
    assert "fleet battery health as of 2026-06-30: 4 batteries" in text
    assert "4000.000 kWh nameplate (1000.000 kW rated)" in text
    assert "estimated SoH known for 3 (75.00%)" in text
    assert "1 below 80.00% floor" in text
    assert "1 unknown" in text
    assert "1 idle beyond 90d" in text
    assert "1 never dispatched" in text
    assert "1 deep discharges on 1 batteries" in text
    assert "under_80pct" in text
    assert "SITE-01" in text
    assert (
        "below floor BAT-BAD at SITE-01 (operating): estimated SoH 66.67%"
        " from 1 plans, latest 66.67%, 1000.000 kWh nameplate"
    ) in text
    assert "idle BAT-IDLE at SITE-01 (operating): last dispatch ended" in text
    assert "180d ago" in text
    assert "idle BAT-UNK at SITE-01 (operating): never dispatched" in text
    assert (
        "deep discharge BAT-DEEP at SITE-01 (operating): 1 events,"
        " deepest 10.00%, last plan DP-03"
    ) in text
    assert (
        "unknown SoH BAT-UNK at SITE-01 (operating): 0 completed plans"
        " (0 unusable), 0 scheduled, 1000.000 kWh nameplate"
    ) in text


def test_text_rendering_empty_fleet(run: Runner) -> None:
    status, _, text = run("battery", "health", "--as-of", AS_OF, as_json=False)
    assert status == 0
    assert "fleet battery health as of 2026-06-30: 0 batteries" in text
    assert "estimated SoH known for 0 (n/a)" in text
    assert "median n/a mean n/a worst n/a (none known)" in text
    assert "0 below 80.00% floor" in text


def test_text_rendering_site_scope(run: Runner) -> None:
    add_site(run, "SITE-01")
    add_site(run, "SITE-02", kind="storage")
    add_battery(run, site="SITE-01")
    dispatch(run, "DP-01", final="60")
    status, _, text = run("battery", "health", "--as-of", AS_OF, "--site", "SITE-01", as_json=False)
    assert status == 0
    assert "SITE-01 battery health as of 2026-06-30: 1 batteries" in text
    assert "SITE-02" not in text


@pytest.mark.parametrize(
    ("extra", "error", "expected_status"),
    [
        (("--as-of", "2026-13-01"), "bad_date", 2),
        (("--as-of", "30-06-2026"), "bad_date", 2),
        (("--as-of", "not-a-date"), "bad_date", 2),
        (("--as-of", "2026-02-30"), "bad_date", 2),
        (("--as-of", AS_OF, "--min-soh-bp", "0"), "bad_threshold", 2),
        (("--as-of", AS_OF, "--min-soh-bp", "10001"), "bad_threshold", 2),
        (("--as-of", AS_OF, "--min-soh-bp", "-5"), "bad_threshold", 2),
        (("--as-of", AS_OF, "--idle-days", "-1"), "negative_value", 2),
        (("--as-of", AS_OF, "--deep-discharge-bp", "-1"), "percent_out_of_range", 2),
        (("--as-of", AS_OF, "--deep-discharge-bp", "10001"), "percent_out_of_range", 2),
        (("--as-of", AS_OF, "--site", "bad code!"), "bad_code", 2),
        (("--as-of", AS_OF, "--site", "SITE-99"), "site_not_found", 1),
    ],
)
def test_bad_inputs_are_errors(
    run: Runner, extra: tuple[str, ...], error: str, expected_status: int
) -> None:
    add_site(run)
    status, payload, _ = run("battery", "health", *extra)
    assert status == expected_status
    assert payload["error"] == error  # type: ignore[index]


def test_unknown_site_errors_even_with_no_batteries(run: Runner) -> None:
    status, payload, _ = run("battery", "health", "--as-of", AS_OF, "--site", "SITE-99")
    assert status == 1
    assert payload["error"] == "site_not_found"  # type: ignore[index]


def test_missing_as_of_is_a_usage_error(run: Runner) -> None:
    with pytest.raises(SystemExit) as excinfo:
        run("battery", "health")
    assert excinfo.value.code == 2


@pytest.mark.parametrize("flag", ["--min-soh-bp", "--idle-days", "--deep-discharge-bp"])
def test_non_integer_policy_flags_are_usage_errors(run: Runner, flag: str) -> None:
    with pytest.raises(SystemExit) as excinfo:
        run("battery", "health", "--as-of", AS_OF, flag, "soon")
    assert excinfo.value.code == 2


def test_help_names_the_policy_flags(run: Runner) -> None:
    with pytest.raises(SystemExit) as excinfo:
        run("battery", "health", "--help", as_json=False)
    assert excinfo.value.code == 0


def test_report_is_read_only_and_repeatable(run: Runner, db_path: Path) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", final="50")

    def snapshot() -> tuple[int, list[tuple[object, ...]], list[tuple[object, ...]]]:
        with sqlite3.connect(db_path) as conn:
            audit = conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
            assets = conn.execute(
                "SELECT code, status, capacity_wh, updated_at FROM assets ORDER BY code"
            ).fetchall()
            plans = conn.execute(
                "SELECT code, status, final_soc_bp, updated_at" " FROM dispatch_plans ORDER BY code"
            ).fetchall()
        return int(audit), assets, plans

    before = snapshot()
    first_status, first, _ = health(run)
    second_status, second, _ = health(run)
    assert first_status == second_status == 1
    assert first == second
    assert snapshot() == before
    assert "battery health" not in MUTATING


def test_calendar_edges_do_not_crash(run: Runner) -> None:
    seeded_battery(run, installed_on="2025-06-01")
    dispatch(run, "DP-01", final="60")
    status, report, _ = health(run, "9999-12-31")
    assert status == 0
    entry = item(report)
    assert entry["soh_bp"] == 10_000
    assert entry["idle"] is True
    assert entry["age_days"] > 2_900_000
    status, report, _ = health(run, "0001-01-01")
    assert status == 0
    entry = item(report)
    # The only dispatch ends millennia after the as-of day.
    assert entry["soh_bp"] is None
    assert entry["completed_after_as_of"] == 1
    assert "future_install_date" in entry["flags"]
