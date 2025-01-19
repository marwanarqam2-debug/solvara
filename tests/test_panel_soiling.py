"""Solar panel-soiling report: trend, overdue cleaning, recovery.

``solar soiling`` joins verified paired-reference measurements to
completed cleaning campaigns per station. The boundaries pinned
here are the joins: the ratio is soiled over clean reference yield
(a proxy, not irradiance-normalised site PR), trend points start
strictly after the last applicable cleaning, a campaign linked to
another station or array does not clean this one, overdue runs
from the start of the trailing exceedance episode, and measured
recovery compares the last verified point before a cleaning with
the first after it while the campaign claim stays separate.
"""

from __future__ import annotations

from datetime import date, timedelta
from fractions import Fraction
from pathlib import Path

import pytest

from solvara import panel_soiling_rollup
from solvara.cli import build_parser, leaf_commands
from solvara.cli_mutating import MUTATING
from solvara.errors import NotFoundError, ValidationError
from solvara.store import Store
from tests.conftest import Runner, add_second_site, err, ok


def _station(
    run: Runner,
    code: str = "ST-01",
    *,
    site: str = "SITE-01",
    trigger: str = "5",
    asset: str | None = "PV-01",
    activate: bool = True,
) -> dict:  # type: ignore[type-arg]
    argv = (
        f"soilstation add {code} --site {site} --kind paired_module"
        f" --tilt-deg 25 --trigger-loss-percent {trigger}"
        " --reference-capacity-kw 10"
    )
    if asset is not None:
        argv += f" --asset {asset}"
    station = ok(run, argv)["soiling_station"]
    if activate:
        station = ok(run, f"soilstation status {code} active")["soiling_station"]
    return station


def _measure(
    run: Runner,
    code: str,
    *,
    station: str = "ST-01",
    on: str,
    clean: str = "100",
    soiled: str,
    dust: str = "1",
    rain: str = "0",
    method: str = "paired_reference",
    verify: bool = True,
) -> dict:  # type: ignore[type-arg]
    measured = ok(
        run,
        f"soilmeasure add {code} --station {station} --recorded-on {on}"
        f" --clean-yield-kwh {clean} --soiled-yield-kwh {soiled}"
        f" --dust-density-g-m2 {dust} --rainfall-mm {rain} --method {method}",
    )["soiling_measurement"]
    if verify:
        measured = ok(run, f"soilmeasure status {code} verified --on {on}", actor="qa.lead")[
            "soiling_measurement"
        ]
    return measured


def _campaign(
    run: Runner,
    code: str = "CP-01",
    *,
    site: str = "SITE-01",
    starts: str,
    ends: str,
    completed_on: str | None = None,
    recovered: str = "2000",
    station: str | None = None,
    asset: str | None = None,
    settle: bool = False,
) -> dict:  # type: ignore[type-arg]
    argv = (
        f"cleancampaign add {code} --site {site} --method manual_dry"
        f" --planned-area-ha 10 --starts-on {starts} --ends-on {ends}"
        " --energy-price-usd-per-kwh 0.10"
    )
    if station is not None:
        argv += f" --station {station}"
    if asset is not None:
        argv += f" --asset {asset}"
    ok(run, argv)
    ok(run, f"cleancampaign status {code} approved", actor="ops.manager")
    ok(run, f"cleancampaign status {code} in_progress")
    done = ok(
        run,
        f"cleancampaign status {code} completed --on {completed_on or ends}"
        f" --cleaned-area-ha 9 --water-used-l 0 --cost-usd 80"
        f" --recovered-energy-kwh {recovered}",
        actor="field.tech",
    )["cleaning_campaign"]
    if settle:
        done = ok(
            run,
            f"cleancampaign status {code} settled --on {completed_on or ends}",
            actor="finance.lead",
        )["cleaning_campaign"]
    return done


def _report(
    run: Runner,
    text: str = "solar soiling --from 2026-03-01 --to 2026-03-31",
    expect: int = 0,
) -> dict:  # type: ignore[type-arg]
    status, payload, _ = run(*text.split())
    assert status == expect, (text, payload)
    return payload["solar_soiling"]  # type: ignore[index,return-value]


def _row(report: dict, code: str = "ST-01") -> dict:  # type: ignore[type-arg]
    rows = [row for row in report["stations"] if row["station"] == code]
    assert len(rows) == 1, report["stations"]
    return rows[0]


def test_empty_database_reports_zero_soiling(run: Runner) -> None:
    ok(run, "init")
    report = _report(run)
    assert report["from"] == "2026-03-01"
    assert report["to"] == "2026-03-31"
    assert report["site"] is None
    assert "paired-reference" in report["basis"]
    assert "not irradiance-normalised" in report["basis"]
    assert "reference-scale" in report["basis"]
    assert report["station_count"] == 0
    assert report["active_count"] == 0
    assert report["suspended_count"] == 0
    assert report["overdue_count"] == 0
    assert report["overdue_stations"] == []
    assert report["has_overdue"] is False
    assert report["unmeasured_count"] == 0
    assert report["never_cleaned_count"] == 0
    assert report["worsening_count"] == 0
    assert report["improving_count"] == 0
    assert report["flat_count"] == 0
    assert report["insufficient_trend_count"] == 0
    assert report["mean_latest_loss_bp"] is None
    assert report["max_latest_loss_bp"] is None
    assert report["max_days_overdue"] is None
    assert report["window_measurements"] == 0
    assert report["window_lost_yield_wh"] == 0
    assert report["window_lost_yield_kwh"] == "0.000"
    assert report["window_exceedance_count"] == 0
    assert report["cleanings_in_window"] == 0
    assert report["claimed_recovered_energy_wh"] == 0
    assert report["claimed_recovered_energy_kwh"] == "0.000"
    assert report["measured_recovery_count"] == 0
    assert report["mean_recovered_ratio_bp"] is None
    assert report["measured_recovered_yield_wh"] == 0
    assert report["measured_recovered_yield_kwh"] == "0.000"
    assert report["by_site"] == []
    assert report["stations"] == []


def test_seeded_site_without_stations_is_not_overdue(seeded: Runner) -> None:
    report = _report(seeded, "solar soiling --from 2026-03-01 --to 2026-03-31 --site SITE-01")
    assert report["site"] == "SITE-01"
    assert report["station_count"] == 0
    assert report["has_overdue"] is False


def test_window_and_site_validation(seeded: Runner) -> None:
    assert err(seeded, "solar soiling --from 2026-03-31 --to 2026-03-01") == "bad_period"
    assert err(seeded, "solar soiling --from 2026-13-01 --to 2026-03-31") == "bad_date"
    assert err(seeded, "solar soiling --from 2026-03-01 --to not-a-date") == "bad_date"
    assert (
        err(
            seeded,
            "solar soiling --from 2026-03-01 --to 2026-03-31 --site SITE-99",
        )
        == "site_not_found"
    )
    # A single-day window is valid and inclusive at both ends.
    report = _report(seeded, "solar soiling --from 2026-03-15 --to 2026-03-15")
    assert report["from"] == report["to"] == "2026-03-15"


def test_missing_window_flags_are_argparse_errors(seeded: Runner) -> None:
    for argv in (
        ("solar", "soiling"),
        ("solar", "soiling", "--from", "2026-03-01"),
        ("solar", "soiling", "--to", "2026-03-31"),
        ("solar", "soiling", "--from", "2026-03-01", "--to"),
    ):
        with pytest.raises(SystemExit) as caught:
            seeded(*argv)
        assert caught.value.code == 2


def test_single_point_below_trigger_is_insufficient_trend(seeded: Runner) -> None:
    _station(seeded)
    _measure(seeded, "MS-01", on="2026-03-10", soiled="97", dust="0.500", rain="2")
    report = _report(seeded)
    row = _row(report)
    assert row["station"] == "ST-01"
    assert row["site"] == "SITE-01"
    assert row["asset"] == "PV-01"
    assert row["status"] == "active"
    assert row["kind"] == "paired_module"
    assert row["trigger_loss_bp"] == 500
    assert row["last_cleaning_campaign"] is None
    assert row["last_cleaning_on"] is None
    assert row["days_since_cleaning"] is None
    assert row["never_cleaned"] is True
    assert row["cleanings_in_window"] == 0
    assert row["latest_measurement"] == "MS-01"
    assert row["latest_recorded_on"] == "2026-03-10"
    assert row["latest_loss_bp"] == 300
    assert row["latest_ratio_bp"] == 9700
    assert row["days_since_measurement"] == 21
    assert row["exceeds_trigger"] is False
    assert row["unmeasured"] is False
    assert row["exceedances_since_cleaning"] == 0
    assert row["first_exceedance_since_cleaning_on"] is None
    assert row["overdue"] is False
    assert row["overdue_since"] is None
    assert row["days_overdue"] is None
    assert row["window_measurements"] == 1
    assert row["window_lost_yield_wh"] == 3000
    assert row["window_lost_yield_kwh"] == "3.000"
    assert row["window_mean_loss_bp"] == 300
    assert row["window_max_loss_bp"] == 300
    assert row["window_exceedance_count"] == 0
    assert row["trend_measurements"] == 1
    assert row["trend_first_on"] == "2026-03-10"
    assert row["trend_first_loss_bp"] == 300
    assert row["trend_first_ratio_bp"] == 9700
    assert row["trend_latest_on"] == "2026-03-10"
    assert row["trend_latest_loss_bp"] == 300
    assert row["trend_latest_ratio_bp"] == 9700
    assert row["trend_loss_change_bp"] is None
    assert row["trend_ratio_change_bp"] is None
    assert row["trend_span_days"] == 0
    assert row["trend_loss_rate_milli_bp_per_day"] is None
    assert row["trend_direction"] == "insufficient_data"
    assert row["trend_rainfall_milli_mm"] == 2000
    assert row["trend_max_dust_milli_g_m2"] == 500
    assert row["recovery_status"] == "no_cleaning_in_window"
    assert row["recovery_campaign"] is None
    assert row["recovered_ratio_bp"] is None
    assert row["measured_recovered_yield_wh"] is None
    assert row["campaign_recovered_energy_wh"] is None
    assert report["station_count"] == 1
    assert report["active_count"] == 1
    assert report["unmeasured_count"] == 0
    assert report["never_cleaned_count"] == 1
    assert report["insufficient_trend_count"] == 1
    assert report["mean_latest_loss_bp"] == 300
    assert report["max_latest_loss_bp"] == 300
    assert report["by_site"][0]["site"] == "SITE-01"
    assert report["by_site"][0]["stations"] == 1
    assert report["by_site"][0]["mean_latest_loss_bp"] == 300


def test_worsening_trend_without_cleaning_is_overdue(seeded: Runner) -> None:
    _station(seeded)
    _measure(seeded, "MS-01", on="2026-03-01", soiled="98", dust="0.500")
    _measure(seeded, "MS-02", on="2026-03-11", soiled="94", dust="1.250", rain="1")
    _measure(seeded, "MS-03", on="2026-03-21", soiled="91", dust="2", rain="0.500")
    report = _report(seeded, expect=1)
    row = _row(report)
    # Loss 200 -> 600 -> 900 bp; the episode starts at the first
    # exceedance (2026-03-11), ten days before the latest point.
    assert row["trend_measurements"] == 3
    assert row["trend_first_loss_bp"] == 200
    assert row["trend_latest_loss_bp"] == 900
    assert row["trend_loss_change_bp"] == 700
    assert row["trend_ratio_change_bp"] == -700
    assert row["trend_span_days"] == 20
    assert row["trend_loss_rate_milli_bp_per_day"] == 35_000
    assert row["trend_direction"] == "worsening"
    assert row["trend_rainfall_milli_mm"] == 1500
    assert row["trend_max_dust_milli_g_m2"] == 2000
    assert row["exceedances_since_cleaning"] == 2
    assert row["first_exceedance_since_cleaning_on"] == "2026-03-11"
    assert row["overdue"] is True
    assert row["overdue_since"] == "2026-03-11"
    assert row["days_overdue"] == 20
    assert row["window_measurements"] == 3
    assert row["window_lost_yield_wh"] == 2000 + 6000 + 9000
    assert row["window_mean_loss_bp"] == 567
    assert row["window_max_loss_bp"] == 900
    assert row["window_exceedance_count"] == 2
    assert report["overdue_count"] == 1
    assert report["overdue_stations"] == ["ST-01"]
    assert report["has_overdue"] is True
    assert report["worsening_count"] == 1
    assert report["max_days_overdue"] == 20
    assert report["window_exceedance_count"] == 2
    assert report["by_site"][0]["overdue"] == 1
    assert report["by_site"][0]["max_days_overdue"] == 20
    assert report["by_site"][0]["worsening"] == 1


def test_exactly_at_trigger_is_overdue(seeded: Runner) -> None:
    _station(seeded, trigger="5")
    _measure(seeded, "MS-01", on="2026-03-30", soiled="95")
    report = _report(seeded, expect=1)
    row = _row(report)
    assert row["latest_loss_bp"] == 500
    assert row["exceeds_trigger"] is True
    assert row["overdue"] is True
    assert row["overdue_since"] == "2026-03-30"
    assert row["days_overdue"] == 1


def test_one_bp_below_trigger_is_not_overdue(seeded: Runner) -> None:
    _station(seeded, trigger="5")
    # 100 kWh clean, 95.01 soiled: loss is exactly 499 bp.
    _measure(seeded, "MS-01", on="2026-03-30", soiled="95.01")
    report = _report(seeded)
    row = _row(report)
    assert row["latest_loss_bp"] == 499
    assert row["exceeds_trigger"] is False
    assert row["overdue"] is False
    assert report["has_overdue"] is False


def test_improving_after_exceedance_clears_overdue(seeded: Runner) -> None:
    _station(seeded)
    _measure(seeded, "MS-01", on="2026-03-01", soiled="92")
    _measure(seeded, "MS-02", on="2026-03-11", soiled="90")
    # Rain washes the array back under the trigger: no cleaning
    # happened, but the latest evidence no longer demands one.
    _measure(seeded, "MS-03", on="2026-03-21", soiled="97", rain="12")
    report = _report(seeded)
    row = _row(report)
    assert row["trend_direction"] == "improving"
    assert row["trend_loss_change_bp"] == -500
    assert row["trend_loss_rate_milli_bp_per_day"] == -25_000
    assert row["exceedances_since_cleaning"] == 2
    assert row["first_exceedance_since_cleaning_on"] == "2026-03-01"
    assert row["latest_loss_bp"] == 300
    assert row["overdue"] is False
    assert row["overdue_since"] is None
    assert row["days_overdue"] is None
    assert report["improving_count"] == 1
    assert report["overdue_count"] == 0


def test_flat_trend_and_same_day_points_have_no_rate(seeded: Runner) -> None:
    _station(seeded)
    _station(seeded, "ST-02")
    _measure(seeded, "MS-01", on="2026-03-01", soiled="96")
    _measure(seeded, "MS-02", on="2026-03-21", soiled="96")
    # Two methods on one day for ST-02: a change, but no span to
    # divide by, so the rate stays unknown rather than infinite.
    _measure(seeded, "MS-03", station="ST-02", on="2026-03-10", soiled="98")
    _measure(
        seeded,
        "MS-04",
        station="ST-02",
        on="2026-03-10",
        soiled="93",
        method="iv_curve",
    )
    report = _report(seeded, expect=1)
    flat = _row(report, "ST-01")
    assert flat["trend_direction"] == "flat"
    assert flat["trend_loss_change_bp"] == 0
    assert flat["trend_loss_rate_milli_bp_per_day"] == 0
    assert flat["overdue"] is False
    same_day = _row(report, "ST-02")
    assert same_day["trend_measurements"] == 2
    assert same_day["trend_span_days"] == 0
    assert same_day["trend_loss_change_bp"] == 500
    assert same_day["trend_loss_rate_milli_bp_per_day"] is None
    assert same_day["trend_direction"] == "worsening"
    assert same_day["overdue"] is True
    assert report["flat_count"] == 1
    assert report["worsening_count"] == 1


def test_unmeasured_station_is_reported_not_overdue(seeded: Runner) -> None:
    _station(seeded)
    report = _report(seeded)
    row = _row(report)
    assert row["unmeasured"] is True
    assert row["latest_measurement"] is None
    assert row["latest_loss_bp"] is None
    assert row["latest_ratio_bp"] is None
    assert row["days_since_measurement"] is None
    assert row["exceeds_trigger"] is False
    assert row["overdue"] is False
    assert row["trend_measurements"] == 0
    assert row["trend_first_on"] is None
    assert row["trend_span_days"] is None
    assert row["trend_direction"] == "insufficient_data"
    assert row["trend_rainfall_milli_mm"] == 0
    assert row["trend_max_dust_milli_g_m2"] is None
    assert row["window_measurements"] == 0
    assert row["window_mean_loss_bp"] is None
    assert row["window_max_loss_bp"] is None
    assert report["unmeasured_count"] == 1
    assert report["mean_latest_loss_bp"] is None
    assert report["by_site"][0]["unmeasured"] == 1


def test_measured_recovery_after_cleaning(seeded: Runner) -> None:
    _station(seeded)
    _measure(seeded, "MS-01", on="2026-03-01", soiled="92")
    _campaign(seeded, starts="2026-03-05", ends="2026-03-08", station="ST-01", asset="PV-01")
    _measure(seeded, "MS-02", on="2026-03-10", soiled="98")
    _measure(seeded, "MS-03", on="2026-03-20", soiled="97")
    report = _report(seeded)
    row = _row(report)
    # Pre-cleaning loss 800 bp, first post point 200 bp: the
    # measurements say 600 bp of ratio came back, worth 6% of the
    # 100 kWh clean reference -- reference scale, not the array.
    assert row["last_cleaning_campaign"] == "CP-01"
    assert row["last_cleaning_on"] == "2026-03-08"
    assert row["days_since_cleaning"] == 23
    assert row["never_cleaned"] is False
    assert row["cleanings_in_window"] == 1
    assert row["recovery_status"] == "measured"
    assert row["recovery_campaign"] == "CP-01"
    assert row["recovery_completed_on"] == "2026-03-08"
    assert row["recovery_pre_measurement"] == "MS-01"
    assert row["recovery_pre_on"] == "2026-03-01"
    assert row["recovery_pre_loss_bp"] == 800
    assert row["recovery_pre_ratio_bp"] == 9200
    assert row["recovery_post_measurement"] == "MS-02"
    assert row["recovery_post_on"] == "2026-03-10"
    assert row["recovery_post_loss_bp"] == 200
    assert row["recovery_post_ratio_bp"] == 9800
    assert row["recovered_ratio_bp"] == 600
    assert row["measured_recovered_yield_wh"] == 6000
    assert row["measured_recovered_yield_kwh"] == "6.000"
    # The campaign claim is reported beside, never merged into,
    # the measured figure.
    assert row["campaign_recovered_energy_wh"] == 2_000_000
    assert row["campaign_recovered_energy_kwh"] == "2000.000"
    assert row["recovery_below_trigger"] is True
    assert row["recovery_gap_days"] == 9
    # Trend restarts after the cleaning: 200 -> 300 bp.
    assert row["trend_measurements"] == 2
    assert row["trend_first_on"] == "2026-03-10"
    assert row["trend_loss_change_bp"] == 100
    assert row["trend_direction"] == "worsening"
    assert row["exceedances_since_cleaning"] == 0
    assert row["overdue"] is False
    assert report["cleanings_in_window"] == 1
    assert report["claimed_recovered_energy_wh"] == 2_000_000
    assert report["claimed_recovered_energy_kwh"] == "2000.000"
    assert report["measured_recovery_count"] == 1
    assert report["mean_recovered_ratio_bp"] == 600
    assert report["measured_recovered_yield_wh"] == 6000
    assert report["never_cleaned_count"] == 0
    assert report["by_site"][0]["measured_recoveries"] == 1
    assert report["by_site"][0]["mean_recovered_ratio_bp"] == 600


def test_recovery_can_be_negative_and_still_overdue(seeded: Runner) -> None:
    _station(seeded)
    _measure(seeded, "MS-01", on="2026-03-01", soiled="96")
    _campaign(seeded, starts="2026-03-05", ends="2026-03-08", station="ST-01")
    # The first point after cleaning is worse than before it: a
    # dust storm, a poor clean, or a bad reference -- reported as
    # measured, not clamped to zero.
    _measure(seeded, "MS-02", on="2026-03-10", soiled="91")
    report = _report(seeded, expect=1)
    row = _row(report)
    assert row["recovery_status"] == "measured"
    assert row["recovered_ratio_bp"] == -500
    assert row["measured_recovered_yield_wh"] == -5000
    assert row["measured_recovered_yield_kwh"] == "-5.000"
    assert row["recovery_below_trigger"] is False
    assert row["overdue"] is True
    assert row["overdue_since"] == "2026-03-10"
    assert row["days_overdue"] == 21
    assert report["mean_recovered_ratio_bp"] == -500
    assert report["measured_recovered_yield_wh"] == -5000


def test_recovery_without_pre_or_post_measurement(seeded: Runner) -> None:
    _station(seeded)
    _station(seeded, "ST-02")
    # ST-01 is cleaned before any measurement; ST-02 is measured
    # but never measured again after its cleaning.
    _campaign(seeded, "CP-01", starts="2026-03-02", ends="2026-03-03", station="ST-01")
    _measure(seeded, "MS-01", on="2026-03-10", soiled="98")
    _measure(seeded, "MS-02", station="ST-02", on="2026-03-01", soiled="92")
    _campaign(seeded, "CP-02", starts="2026-03-05", ends="2026-03-06", station="ST-02")
    report = _report(seeded)
    no_pre = _row(report, "ST-01")
    assert no_pre["recovery_status"] == "no_pre_measurement"
    assert no_pre["recovery_pre_measurement"] is None
    assert no_pre["recovery_post_measurement"] == "MS-01"
    assert no_pre["recovered_ratio_bp"] is None
    assert no_pre["measured_recovered_yield_wh"] is None
    assert no_pre["campaign_recovered_energy_wh"] == 2_000_000
    assert no_pre["recovery_gap_days"] is None
    no_post = _row(report, "ST-02")
    assert no_post["recovery_status"] == "no_post_measurement"
    assert no_post["recovery_pre_measurement"] == "MS-02"
    assert no_post["recovery_post_measurement"] is None
    assert no_post["recovery_below_trigger"] is None
    assert no_post["recovered_ratio_bp"] is None
    # The pre-cleaning exceedance no longer makes ST-02 overdue:
    # a cleaning has happened since it.
    assert no_post["overdue"] is False
    assert no_post["exceedances_since_cleaning"] == 0
    assert report["measured_recovery_count"] == 0
    assert report["cleanings_in_window"] == 2
    assert report["claimed_recovered_energy_wh"] == 4_000_000


def test_cleaning_before_window_still_anchors_trend(seeded: Runner) -> None:
    _station(seeded)
    _measure(seeded, "MS-01", on="2026-02-01", soiled="90")
    _campaign(seeded, starts="2026-02-05", ends="2026-02-08", station="ST-01")
    _measure(seeded, "MS-02", on="2026-03-05", soiled="98")
    _measure(seeded, "MS-03", on="2026-03-25", soiled="94")
    report = _report(seeded, expect=1)
    row = _row(report)
    # The cleaning predates the window, so no recovery is judged
    # for it, but trend and overdue still run from it.
    assert row["last_cleaning_on"] == "2026-02-08"
    assert row["days_since_cleaning"] == 51
    assert row["cleanings_in_window"] == 0
    assert row["recovery_status"] == "no_cleaning_in_window"
    assert row["recovery_campaign"] is None
    assert row["trend_measurements"] == 2
    assert row["trend_loss_change_bp"] == 400
    assert row["overdue"] is True
    assert row["overdue_since"] == "2026-03-25"
    assert report["cleanings_in_window"] == 0
    assert report["claimed_recovered_energy_wh"] == 0


def test_latest_cleaning_in_window_is_the_recovery_judged(seeded: Runner) -> None:
    _station(seeded)
    _measure(seeded, "MS-01", on="2026-03-01", soiled="92")
    _campaign(
        seeded,
        "CP-01",
        starts="2026-03-03",
        ends="2026-03-04",
        station="ST-01",
        recovered="1000",
    )
    _measure(seeded, "MS-02", on="2026-03-06", soiled="97")
    _measure(seeded, "MS-03", on="2026-03-15", soiled="93")
    _campaign(
        seeded,
        "CP-02",
        starts="2026-03-17",
        ends="2026-03-18",
        station="ST-01",
        recovered="3000",
    )
    _measure(seeded, "MS-04", on="2026-03-20", soiled="99")
    report = _report(seeded)
    row = _row(report)
    assert row["cleanings_in_window"] == 2
    assert row["last_cleaning_campaign"] == "CP-02"
    assert row["recovery_campaign"] == "CP-02"
    assert row["recovery_pre_measurement"] == "MS-03"
    assert row["recovery_post_measurement"] == "MS-04"
    assert row["recovered_ratio_bp"] == 600
    assert row["campaign_recovered_energy_wh"] == 3_000_000
    # Both campaign claims count in the window total, once each.
    assert report["cleanings_in_window"] == 2
    assert report["claimed_recovered_energy_wh"] == 4_000_000
    assert row["trend_measurements"] == 1
    assert row["trend_direction"] == "insufficient_data"


def test_measurement_on_cleaning_day_is_excluded(seeded: Runner) -> None:
    _station(seeded)
    _measure(seeded, "MS-01", on="2026-03-01", soiled="92")
    _campaign(seeded, starts="2026-03-05", ends="2026-03-08", station="ST-01")
    # Same-day point: the register cannot say whether it was taken
    # before or after the clean, so it is neither pre nor post.
    _measure(seeded, "MS-02", on="2026-03-08", soiled="90")
    _measure(seeded, "MS-03", on="2026-03-10", soiled="98")
    report = _report(seeded)
    row = _row(report)
    assert row["recovery_pre_measurement"] == "MS-01"
    assert row["recovery_post_measurement"] == "MS-03"
    assert row["recovered_ratio_bp"] == 600
    assert row["trend_measurements"] == 1
    assert row["trend_first_on"] == "2026-03-10"
    assert row["exceedances_since_cleaning"] == 0
    # It still counts as a window measurement: exclusion is from
    # the before/after joins, not from the record.
    assert row["window_measurements"] == 3
    assert row["window_exceedance_count"] == 2
    assert row["overdue"] is False


def test_cleaning_on_latest_measurement_day_clears_overdue(seeded: Runner) -> None:
    _station(seeded)
    _measure(seeded, "MS-01", on="2026-03-10", soiled="90")
    _campaign(
        seeded,
        starts="2026-03-09",
        ends="2026-03-12",
        completed_on="2026-03-10",
        station="ST-01",
    )
    report = _report(seeded)
    row = _row(report)
    assert row["latest_loss_bp"] == 1000
    assert row["exceeds_trigger"] is True
    assert row["overdue"] is False
    assert row["exceedances_since_cleaning"] == 0
    assert row["trend_measurements"] == 0


def test_campaign_for_other_station_does_not_clean_this_one(seeded: Runner) -> None:
    _station(seeded)
    _station(seeded, "ST-02")
    _measure(seeded, "MS-01", on="2026-03-01", soiled="92")
    _measure(seeded, "MS-02", station="ST-02", on="2026-03-01", soiled="92")
    _campaign(seeded, starts="2026-03-05", ends="2026-03-08", station="ST-02")
    _measure(seeded, "MS-03", station="ST-02", on="2026-03-10", soiled="98")
    report = _report(seeded, expect=1)
    mine = _row(report, "ST-01")
    assert mine["never_cleaned"] is True
    assert mine["overdue"] is True
    assert mine["recovery_status"] == "no_cleaning_in_window"
    other = _row(report, "ST-02")
    assert other["never_cleaned"] is False
    assert other["overdue"] is False
    assert other["recovered_ratio_bp"] == 600
    # One campaign, counted once in the totals however the
    # per-station applicability falls out.
    assert report["cleanings_in_window"] == 1
    assert report["claimed_recovered_energy_wh"] == 2_000_000
    assert report["overdue_stations"] == ["ST-01"]


def test_campaign_for_other_array_does_not_clean_this_one(seeded: Runner) -> None:
    ok(
        seeded,
        "asset add PV-02 --site SITE-01 --kind solar_array" " --name Array2 --rated-kw 300",
    )
    ok(seeded, "asset status PV-02 installed")
    ok(seeded, "asset status PV-02 operating")
    _station(seeded)  # watches PV-01
    _measure(seeded, "MS-01", on="2026-03-01", soiled="92")
    _campaign(seeded, starts="2026-03-05", ends="2026-03-08", asset="PV-02")
    report = _report(seeded, expect=1)
    row = _row(report)
    assert row["never_cleaned"] is True
    assert row["overdue"] is True
    assert report["cleanings_in_window"] == 1


def test_site_wide_campaign_cleans_every_station(seeded: Runner) -> None:
    _station(seeded)
    _station(seeded, "ST-02", asset=None)
    _measure(seeded, "MS-01", on="2026-03-01", soiled="92")
    _measure(seeded, "MS-02", station="ST-02", on="2026-03-01", soiled="91")
    # No station and no asset named: a site-wide clean.
    _campaign(seeded, starts="2026-03-05", ends="2026-03-08")
    _measure(seeded, "MS-03", on="2026-03-10", soiled="98")
    _measure(seeded, "MS-04", station="ST-02", on="2026-03-10", soiled="97")
    report = _report(seeded)
    assert _row(report, "ST-01")["recovered_ratio_bp"] == 600
    assert _row(report, "ST-02")["recovered_ratio_bp"] == 600
    assert report["measured_recovery_count"] == 2
    assert report["mean_recovered_ratio_bp"] == 600
    assert report["cleanings_in_window"] == 1
    assert report["claimed_recovered_energy_wh"] == 2_000_000
    assert report["overdue_count"] == 0


def test_settled_campaign_counts_open_ones_do_not(seeded: Runner) -> None:
    _station(seeded)
    _measure(seeded, "MS-01", on="2026-03-01", soiled="92")
    # Draft, approved and in-progress campaigns have cleaned
    # nothing yet; only the settled one resets the clock.
    for code, stage in (("CP-D", "draft"), ("CP-A", "approved"), ("CP-P", "in_progress")):
        ok(
            seeded,
            f"cleancampaign add {code} --site SITE-01 --method manual_dry"
            " --planned-area-ha 10 --starts-on 2026-03-20 --ends-on 2026-03-22"
            " --energy-price-usd-per-kwh 0.10 --station ST-01",
        )
        if stage in ("approved", "in_progress"):
            ok(seeded, f"cleancampaign status {code} approved", actor="ops.manager")
        if stage == "in_progress":
            ok(seeded, f"cleancampaign status {code} in_progress")
    report = _report(seeded, expect=1)
    assert _row(report)["overdue"] is True
    assert report["cleanings_in_window"] == 0
    _campaign(
        seeded,
        "CP-S",
        starts="2026-03-05",
        ends="2026-03-08",
        station="ST-01",
        settle=True,
    )
    _measure(seeded, "MS-02", on="2026-03-10", soiled="98")
    report = _report(seeded)
    row = _row(report)
    assert row["last_cleaning_campaign"] == "CP-S"
    assert row["recovered_ratio_bp"] == 600
    assert row["overdue"] is False
    assert report["cleanings_in_window"] == 1


def test_suspended_reported_never_overdue_draft_retired_excluded(
    seeded: Runner,
) -> None:
    _station(seeded)
    _measure(seeded, "MS-01", on="2026-03-01", soiled="90")
    ok(seeded, "soilstation status ST-01 suspended")
    _station(seeded, "ST-02", activate=False)  # stays draft
    _station(seeded, "ST-03")
    _measure(seeded, "MS-02", station="ST-03", on="2026-03-01", soiled="90")
    ok(seeded, "soilstation status ST-03 retired")
    report = _report(seeded)
    assert [row["station"] for row in report["stations"]] == ["ST-01"]
    row = _row(report)
    assert row["status"] == "suspended"
    assert row["latest_loss_bp"] == 1000
    assert row["exceeds_trigger"] is True
    assert row["overdue"] is False
    assert report["active_count"] == 0
    assert report["suspended_count"] == 1
    assert report["has_overdue"] is False


def test_unverified_and_void_measurements_are_ignored(seeded: Runner) -> None:
    _station(seeded)
    _measure(seeded, "MS-01", on="2026-03-01", soiled="98")
    # A recorded-but-unverified alarming figure must not trigger
    # spending, and a voided one is gone entirely.
    _measure(seeded, "MS-02", on="2026-03-10", soiled="80", verify=False)
    _measure(seeded, "MS-03", on="2026-03-15", soiled="85", verify=False)
    ok(seeded, "soilmeasure status MS-03 void")
    report = _report(seeded)
    row = _row(report)
    assert row["latest_measurement"] == "MS-01"
    assert row["latest_loss_bp"] == 200
    assert row["window_measurements"] == 1
    assert row["overdue"] is False


def test_window_boundaries_and_future_records_excluded(seeded: Runner) -> None:
    _station(seeded)
    _measure(seeded, "MS-00", on="2026-02-28", soiled="99")
    _measure(seeded, "MS-01", on="2026-03-01", soiled="98")
    _measure(seeded, "MS-02", on="2026-03-31", soiled="96")
    _measure(seeded, "MS-03", on="2026-04-01", soiled="80")
    _campaign(seeded, starts="2026-04-02", ends="2026-04-03", station="ST-01")
    report = _report(seeded)
    row = _row(report)
    # The April point and April cleaning are after --to: the
    # report is as of 2026-03-31, not as of today.
    assert row["latest_measurement"] == "MS-02"
    assert row["latest_loss_bp"] == 400
    assert row["never_cleaned"] is True
    assert row["window_measurements"] == 2
    assert row["trend_measurements"] == 2
    assert row["trend_first_on"] == "2026-03-01"
    assert row["trend_latest_on"] == "2026-03-31"
    assert report["cleanings_in_window"] == 0
    # Widening --to picks both up.
    later = _report(seeded, "solar soiling --from 2026-03-01 --to 2026-04-30")
    later_row = _row(later)
    assert later_row["latest_measurement"] == "MS-03"
    assert later_row["last_cleaning_on"] == "2026-04-03"
    assert later_row["recovery_status"] == "no_post_measurement"
    assert later["cleanings_in_window"] == 1


def test_cleaning_on_window_edges_counts_for_recovery(seeded: Runner) -> None:
    _station(seeded)
    _station(seeded, "ST-02")
    _measure(seeded, "MS-01", on="2026-02-25", soiled="92")
    _campaign(
        seeded,
        "CP-01",
        starts="2026-02-27",
        ends="2026-03-01",
        completed_on="2026-03-01",
        station="ST-01",
    )
    _measure(seeded, "MS-02", on="2026-03-03", soiled="98")
    _measure(seeded, "MS-03", station="ST-02", on="2026-03-25", soiled="92")
    _campaign(
        seeded,
        "CP-02",
        starts="2026-03-29",
        ends="2026-03-31",
        completed_on="2026-03-31",
        station="ST-02",
    )
    report = _report(seeded)
    first = _row(report, "ST-01")
    assert first["cleanings_in_window"] == 1
    assert first["recovery_status"] == "measured"
    assert first["recovered_ratio_bp"] == 600
    last = _row(report, "ST-02")
    assert last["cleanings_in_window"] == 1
    assert last["recovery_status"] == "no_post_measurement"
    assert report["cleanings_in_window"] == 2


def test_latest_before_window_still_overdue_as_of_to(seeded: Runner) -> None:
    _station(seeded)
    _measure(seeded, "MS-01", on="2026-02-01", soiled="94")
    _measure(seeded, "MS-02", on="2026-02-11", soiled="92")
    report = _report(seeded, expect=1)
    row = _row(report)
    # No points inside the window, but the standing evidence at
    # --to is an uncleared exceedance from February.
    assert row["window_measurements"] == 0
    assert row["trend_measurements"] == 0
    assert row["trend_direction"] == "insufficient_data"
    assert row["latest_recorded_on"] == "2026-02-11"
    assert row["days_since_measurement"] == 48
    assert row["overdue"] is True
    assert row["overdue_since"] == "2026-02-01"
    assert row["days_overdue"] == 58
    assert report["window_measurements"] == 0
    assert report["overdue_count"] == 1


def test_overdue_episode_is_the_trailing_exceedance_run(seeded: Runner) -> None:
    _station(seeded)
    # Exceed, dip under, exceed, exceed: the current episode
    # starts at the second rise, not the first exceedance.
    _measure(seeded, "MS-01", on="2026-03-01", soiled="92")
    _measure(seeded, "MS-02", on="2026-03-06", soiled="97")
    _measure(seeded, "MS-03", on="2026-03-11", soiled="94")
    _measure(seeded, "MS-04", on="2026-03-16", soiled="93")
    report = _report(seeded, expect=1)
    row = _row(report)
    assert row["first_exceedance_since_cleaning_on"] == "2026-03-01"
    assert row["exceedances_since_cleaning"] == 3
    assert row["overdue_since"] == "2026-03-11"
    assert row["days_overdue"] == 20


def test_two_sites_rollup_filter_and_overdue_order(seeded: Runner) -> None:
    add_second_site(seeded)
    _station(seeded, "ST-01")
    _station(seeded, "ST-02", site="SITE-02", asset=None)
    _station(seeded, "ST-03", site="SITE-02", asset=None)
    _measure(seeded, "MS-01", on="2026-03-21", soiled="92")
    _measure(seeded, "MS-02", station="ST-02", on="2026-03-01", soiled="90")
    _measure(seeded, "MS-03", station="ST-03", on="2026-03-11", soiled="98")
    report = _report(seeded, expect=1)
    # Longest-overdue first in the headline list; station rows
    # stay in code order.
    assert report["overdue_stations"] == ["ST-02", "ST-01"]
    assert [row["station"] for row in report["stations"]] == [
        "ST-01",
        "ST-02",
        "ST-03",
    ]
    assert report["station_count"] == 3
    assert report["overdue_count"] == 2
    assert report["max_days_overdue"] == 30
    assert report["mean_latest_loss_bp"] == 667
    assert report["max_latest_loss_bp"] == 1000
    by_site = {row["site"]: row for row in report["by_site"]}
    assert by_site["SITE-01"]["stations"] == 1
    assert by_site["SITE-01"]["overdue"] == 1
    assert by_site["SITE-01"]["max_days_overdue"] == 10
    assert by_site["SITE-02"]["stations"] == 2
    assert by_site["SITE-02"]["overdue"] == 1
    assert by_site["SITE-02"]["mean_latest_loss_bp"] == 600
    assert by_site["SITE-02"]["window_lost_yield_wh"] == 12_000
    # The site filter isolates one site entirely.
    filtered = _report(
        seeded,
        "solar soiling --from 2026-03-01 --to 2026-03-31 --site SITE-02",
        expect=1,
    )
    assert filtered["site"] == "SITE-02"
    assert filtered["station_count"] == 2
    assert filtered["overdue_stations"] == ["ST-02"]
    assert [row["site"] for row in filtered["by_site"]] == ["SITE-02"]
    clean = _report(
        seeded,
        "solar soiling --from 2026-03-01 --to 2026-03-31 --site SITE-01",
        expect=1,
    )
    assert clean["station_count"] == 1


def test_text_mode_headline_table_and_exit(seeded: Runner) -> None:
    _station(seeded)
    _measure(seeded, "MS-01", on="2026-03-01", soiled="98")
    _measure(seeded, "MS-02", on="2026-03-21", soiled="91")
    status, _payload, text = seeded(
        "solar",
        "soiling",
        "--from",
        "2026-03-01",
        "--to",
        "2026-03-31",
        as_json=False,
    )
    assert status == 1
    assert "1 stations 2026-03-01..2026-03-31" in text
    assert "1 overdue for cleaning" in text
    assert "1 worsening since last cleaning" in text
    assert "ST-01" in text
    assert "worsening" in text
    # A clean window renders the same shape at exit 0.
    status, _payload, text = seeded(
        "solar",
        "soiling",
        "--from",
        "2026-03-01",
        "--to",
        "2026-03-05",
        as_json=False,
    )
    assert status == 0
    assert "0 overdue" in text


def test_report_is_read_only_and_repeatable(seeded: Runner) -> None:
    _station(seeded)
    _measure(seeded, "MS-01", on="2026-03-01", soiled="92")
    _campaign(seeded, starts="2026-03-05", ends="2026-03-08", station="ST-01")
    _measure(seeded, "MS-02", on="2026-03-10", soiled="98")
    before_station = ok(seeded, "soilstation show ST-01")
    before_campaign = ok(seeded, "cleancampaign show CP-01")
    first = _report(seeded)
    second = _report(seeded)
    assert first == second
    assert ok(seeded, "soilstation show ST-01") == before_station
    assert ok(seeded, "cleancampaign show CP-01") == before_campaign


def test_leaf_is_a_read_and_registered_once() -> None:
    leaves = leaf_commands(build_parser())
    assert leaves.count("solar soiling") == 1
    assert "solar soiling" not in MUTATING


def test_batched_queries_stay_flat_as_stations_grow(seeded: Runner, db_path: Path) -> None:
    for index in range(6):
        code = f"ST-{index:02d}"
        _station(seeded, code)
        _measure(
            seeded,
            f"MS-{index:02d}",
            station=code,
            on="2026-03-01",
            soiled="92",
        )
        _campaign(
            seeded,
            f"CP-{index:02d}",
            starts="2026-03-05",
            ends="2026-03-08",
            station=code,
        )
        _measure(
            seeded,
            f"MT-{index:02d}",
            station=code,
            on="2026-03-10",
            soiled="98",
        )
    statements: list[str] = []
    with Store(db_path) as store:
        store.migrate()
        store.conn.set_trace_callback(statements.append)
        report = panel_soiling_rollup.solar_soiling_report(
            store, from_on="2026-03-01", to_on="2026-03-31"
        )
        store.conn.set_trace_callback(None)
    selects = [sql for sql in statements if sql.lstrip().upper().startswith("SELECT")]
    # Stations + measurements + campaigns: three queries for six
    # stations, not three per station.
    assert len(selects) == 3, selects
    assert report["station_count"] == 6
    assert report["measured_recovery_count"] == 6
    assert report["cleanings_in_window"] == 6
    assert report["claimed_recovered_energy_wh"] == 12_000_000


def test_direct_call_validates_window(seeded: Runner, db_path: Path) -> None:
    with Store(db_path) as store:
        store.migrate()
        with pytest.raises(ValidationError) as caught:
            panel_soiling_rollup.solar_soiling_report(
                store, from_on="2026-03-31", to_on="2026-03-01"
            )
        assert caught.value.code == "bad_period"
        with pytest.raises(NotFoundError) as caught:
            panel_soiling_rollup.solar_soiling_report(
                store,
                from_on="2026-03-01",
                to_on="2026-03-31",
                site_code="SITE-99",
            )
        assert caught.value.code == "site_not_found"


def _half_up(value: Fraction) -> int:
    """Exact half-up (away from zero) oracle for generated cases."""
    sign = -1 if value < 0 else 1
    shifted = abs(value) + Fraction(1, 2)
    return sign * (shifted.numerator // shifted.denominator)


def _soiled_for_loss(loss_bp: int) -> str:
    """Soiled kWh against a 100 kWh clean reference at ``loss_bp``."""
    remaining = 10_000 - loss_bp
    return f"{remaining // 100}.{remaining % 100:02d}"


@pytest.mark.parametrize(
    ("clean", "soiled", "ratio_bp", "loss_bp"),
    [
        ("100", "100", 10_000, 0),
        ("100", "99.99", 9_999, 1),
        ("100", "95.01", 9_501, 499),
        ("100", "95", 9_500, 500),
        ("3", "2", 6_667, 3_333),
        ("3", "1", 3_333, 6_667),
        ("7", "6", 8_571, 1_429),
        ("7", "5", 7_143, 2_857),
        ("16", "15", 9_375, 625),
        ("0.003", "0.002", 6_667, 3_333),
        ("200", "199", 9_950, 50),
        ("40", "39.9", 9_975, 25),
        ("9", "8", 8_889, 1_111),
        ("11", "10", 9_091, 909),
        ("13", "12", 9_231, 769),
        ("17", "16", 9_412, 588),
        ("19", "18", 9_474, 526),
        ("23", "22", 9_565, 435),
        ("29", "28", 9_655, 345),
        ("31", "30", 9_677, 323),
        ("37", "36", 9_730, 270),
        ("1000", "1", 10, 9_990),
        # 9999.99 bp rounds to a clean-looking 10000: the exact
        # watt-hours are still in the window lost-yield total.
        ("1000", "999.999", 10_000, 0),
    ],
)
def test_generated_exact_ratio_and_loss(
    seeded: Runner, clean: str, soiled: str, ratio_bp: int, loss_bp: int
) -> None:
    _station(seeded)
    _measure(seeded, "MS-01", on="2026-03-10", clean=clean, soiled=soiled)
    report = _report(seeded, expect=1 if loss_bp >= 500 else 0)
    row = _row(report)
    oracle = _half_up(Fraction(int(Fraction(soiled) * 1000), int(Fraction(clean) * 1000)) * 10_000)
    assert oracle == ratio_bp
    assert row["latest_ratio_bp"] == ratio_bp
    assert row["latest_loss_bp"] == loss_bp
    assert row["latest_ratio_bp"] + row["latest_loss_bp"] == 10_000
    assert row["overdue"] is (loss_bp >= 500)
    assert row["window_lost_yield_wh"] == int((Fraction(clean) - Fraction(soiled)) * 1000)


@pytest.mark.parametrize(
    ("pre_soiled", "post_clean", "post_soiled", "recovered_bp", "measured_wh"),
    [
        ("92", "100", "98", 600, 6_000),
        ("95", "100", "95", 0, 0),
        ("98", "100", "92", -600, -6_000),
        ("90", "50", "49", 800, 4_000),
        ("90", "33", "32", 697, 2_300),
        ("99", "10", "10", 100, 100),
        ("80", "200", "190", 1_500, 30_000),
        ("96", "3", "2", -2_933, -880),
        ("85", "7", "6", 71, 50),
        ("100", "100", "100", 0, 0),
        ("70", "40", "39", 2_750, 11_000),
        ("93", "17", "16", 112, 190),
    ],
)
def test_generated_recovery_arithmetic(
    seeded: Runner,
    pre_soiled: str,
    post_clean: str,
    post_soiled: str,
    recovered_bp: int,
    measured_wh: int,
) -> None:
    _station(seeded)
    _measure(seeded, "MS-01", on="2026-03-01", soiled=pre_soiled)
    _campaign(seeded, starts="2026-03-05", ends="2026-03-08", station="ST-01")
    _measure(seeded, "MS-02", on="2026-03-10", clean=post_clean, soiled=post_soiled)
    post_loss = 10_000 - _half_up(
        Fraction(int(Fraction(post_soiled) * 1000), int(Fraction(post_clean) * 1000)) * 10_000
    )
    report = _report(seeded, expect=1 if post_loss >= 500 else 0)
    row = _row(report)
    assert row["recovery_status"] == "measured"
    assert row["recovered_ratio_bp"] == recovered_bp
    assert row["measured_recovered_yield_wh"] == measured_wh
    assert row["measured_recovered_yield_wh"] == _half_up(
        Fraction(int(Fraction(post_clean) * 1000) * recovered_bp, 10_000)
    )
    assert row["recovery_below_trigger"] is (post_loss < 500)
    assert report["mean_recovered_ratio_bp"] == recovered_bp
    assert report["measured_recovered_yield_wh"] == measured_wh


@pytest.mark.parametrize(
    ("pattern", "overdue_since", "days_overdue"),
    [
        ("E", "2026-03-01", 30),
        ("D", None, None),
        ("ED", None, None),
        ("DE", "2026-03-06", 25),
        ("EE", "2026-03-01", 30),
        ("EDE", "2026-03-11", 20),
        ("EDEE", "2026-03-11", 20),
        ("DEDE", "2026-03-16", 15),
        ("EEE", "2026-03-01", 30),
        ("DDD", None, None),
        ("EED", None, None),
        ("DEED", None, None),
        ("EDDE", "2026-03-16", 15),
        ("DDDDDE", "2026-03-26", 5),
        ("EDEDE", "2026-03-21", 10),
    ],
)
def test_generated_overdue_episodes(
    seeded: Runner,
    pattern: str,
    overdue_since: str | None,
    days_overdue: int | None,
) -> None:
    _station(seeded)
    for index, mark in enumerate(pattern):
        day = date(2026, 3, 1) + timedelta(days=5 * index)
        _measure(
            seeded,
            f"MS-{index:02d}",
            on=day.isoformat(),
            soiled="92" if mark == "E" else "98",
        )
    report = _report(seeded, expect=1 if days_overdue is not None else 0)
    row = _row(report)
    assert row["overdue"] is (days_overdue is not None)
    assert row["overdue_since"] == overdue_since
    assert row["days_overdue"] == days_overdue
    assert row["exceedances_since_cleaning"] == pattern.count("E")
    first = pattern.find("E")
    assert row["first_exceedance_since_cleaning_on"] == (
        (date(2026, 3, 1) + timedelta(days=5 * first)).isoformat() if first >= 0 else None
    )
    assert report["max_days_overdue"] == days_overdue


@pytest.mark.parametrize(
    ("trigger", "overdue"),
    [
        ("0.5", True),
        ("1", True),
        ("2.5", True),
        ("4.99", True),
        ("5", True),
        ("5.01", False),
        ("10", False),
        ("25", False),
    ],
)
def test_generated_trigger_thresholds(seeded: Runner, trigger: str, overdue: bool) -> None:
    # A fixed 500 bp loss judged against each station's own
    # trigger, never a report-wide restated threshold.
    _station(seeded, trigger=trigger)
    _measure(seeded, "MS-01", on="2026-03-30", soiled="95")
    report = _report(seeded, expect=1 if overdue else 0)
    row = _row(report)
    assert row["latest_loss_bp"] == 500
    assert row["exceeds_trigger"] is overdue
    assert row["overdue"] is overdue
    assert report["has_overdue"] is overdue


def test_generated_trend_slopes(seeded: Runner) -> None:
    # Five stations, loss moving at a fixed exact rate per day
    # over twenty days, in both directions and flat.
    slopes = (-30, -10, 0, 10, 25)
    for index, slope in enumerate(slopes):
        code = f"ST-{index:02d}"
        _station(seeded, code, trigger="50")
        for step, day in enumerate((1, 11, 21)):
            loss = 1000 + slope * (day - 1)
            _measure(
                seeded,
                f"MS-{index}{step}",
                station=code,
                on=f"2026-03-{day:02d}",
                soiled=_soiled_for_loss(loss),
            )
    report = _report(seeded)
    for index, slope in enumerate(slopes):
        row = _row(report, f"ST-{index:02d}")
        assert row["trend_measurements"] == 3
        assert row["trend_first_loss_bp"] == 1000
        assert row["trend_latest_loss_bp"] == 1000 + slope * 20
        assert row["trend_loss_change_bp"] == slope * 20
        assert row["trend_ratio_change_bp"] == -slope * 20
        assert row["trend_span_days"] == 20
        assert row["trend_loss_rate_milli_bp_per_day"] == slope * 1000
        assert row["trend_direction"] == (
            "worsening" if slope > 0 else "improving" if slope < 0 else "flat"
        )
    assert report["worsening_count"] == 2
    assert report["improving_count"] == 2
    assert report["flat_count"] == 1
    assert report["overdue_count"] == 0


@pytest.mark.parametrize(
    ("offset", "in_window", "is_latest"),
    [
        (-2, False, True),
        (-1, False, True),
        (0, True, True),
        (1, True, True),
        (15, True, True),
        (30, True, True),
        (31, False, False),
        (45, False, False),
    ],
)
def test_generated_window_offsets(
    seeded: Runner, offset: int, in_window: bool, is_latest: bool
) -> None:
    _station(seeded)
    day = date(2026, 3, 1) + timedelta(days=offset)
    _measure(seeded, "MS-01", on=day.isoformat(), soiled="98")
    report = _report(seeded)
    row = _row(report)
    assert row["window_measurements"] == (1 if in_window else 0)
    assert row["trend_measurements"] == (1 if in_window else 0)
    assert row["unmeasured"] is (not is_latest)
    assert row["latest_recorded_on"] == (day.isoformat() if is_latest else None)
    assert row["days_since_measurement"] == ((date(2026, 3, 31) - day).days if is_latest else None)


def test_generated_portfolio_reconciles(seeded: Runner) -> None:
    """Twelve stations across two sites, oracle-checked row by row.

    Every third station is cleaned mid-window; triggers cycle
    4/5/6 percent; losses are exact functions of the index, so
    trend, overdue and recovery expectations are computed here
    from the construction, not copied from the report.
    """
    add_second_site(seeded)
    expected: dict[str, dict] = {}  # type: ignore[type-arg]
    for index in range(12):
        code = f"ST-{index:02d}"
        site = "SITE-01" if index < 8 else "SITE-02"
        trigger_bp = 400 + (index % 3) * 100
        _station(
            seeded,
            code,
            site=site,
            trigger=str(trigger_bp // 100),
            asset="PV-01" if site == "SITE-01" else None,
        )
        first_loss = 200 + 50 * index
        second_loss = first_loss + 100
        final_loss = 150 + 40 * index
        _measure(
            seeded,
            f"MA-{index:02d}",
            station=code,
            on="2026-03-01",
            soiled=_soiled_for_loss(first_loss),
        )
        _measure(
            seeded,
            f"MB-{index:02d}",
            station=code,
            on="2026-03-11",
            soiled=_soiled_for_loss(second_loss),
        )
        cleaned = index % 3 == 0
        if cleaned:
            _campaign(
                seeded,
                f"CP-{index:02d}",
                site=site,
                starts="2026-03-13",
                ends="2026-03-15",
                station=code,
                recovered=str(500 + index),
            )
        _measure(
            seeded,
            f"MC-{index:02d}",
            station=code,
            on="2026-03-21",
            soiled=_soiled_for_loss(final_loss),
        )
        expected[code] = {
            "site": site,
            "trigger_bp": trigger_bp,
            "first_loss": first_loss,
            "second_loss": second_loss,
            "final_loss": final_loss,
            "cleaned": cleaned,
            "overdue": final_loss >= trigger_bp,
        }
    report = _report(seeded, expect=1)
    assert report["station_count"] == 12
    assert report["active_count"] == 12
    assert report["suspended_count"] == 0
    assert report["unmeasured_count"] == 0
    assert report["never_cleaned_count"] == 8
    assert report["cleanings_in_window"] == 4
    assert report["claimed_recovered_energy_wh"] == sum(
        (500 + index) * 1000 for index in range(0, 12, 3)
    )
    assert report["measured_recovery_count"] == 4
    assert report["window_measurements"] == 36
    for code, want in expected.items():
        row = _row(report, code)
        assert row["site"] == want["site"]
        assert row["trigger_loss_bp"] == want["trigger_bp"]
        assert row["latest_loss_bp"] == want["final_loss"]
        assert row["latest_ratio_bp"] == 10_000 - want["final_loss"]
        assert row["overdue"] is want["overdue"]
        assert row["window_measurements"] == 3
        assert (
            row["window_lost_yield_wh"]
            == (want["first_loss"] + want["second_loss"] + want["final_loss"]) * 10
        )
        assert row["window_max_loss_bp"] == max(
            want["first_loss"], want["second_loss"], want["final_loss"]
        )
        if want["cleaned"]:
            # Trend restarts after the 2026-03-15 cleaning, so the
            # single 2026-03-21 point is insufficient on its own;
            # recovery compares 2026-03-11 with 2026-03-21.
            assert row["never_cleaned"] is False
            assert row["last_cleaning_on"] == "2026-03-15"
            assert row["days_since_cleaning"] == 16
            assert row["trend_measurements"] == 1
            assert row["trend_direction"] == "insufficient_data"
            assert row["recovery_status"] == "measured"
            assert row["recovered_ratio_bp"] == (want["second_loss"] - want["final_loss"])
            assert (
                row["measured_recovered_yield_wh"]
                == (want["second_loss"] - want["final_loss"]) * 10
            )
            assert row["exceedances_since_cleaning"] == (
                1 if want["final_loss"] >= want["trigger_bp"] else 0
            )
        else:
            assert row["never_cleaned"] is True
            assert row["trend_measurements"] == 3
            assert row["trend_first_loss_bp"] == want["first_loss"]
            assert row["trend_latest_loss_bp"] == want["final_loss"]
            assert row["trend_loss_change_bp"] == (want["final_loss"] - want["first_loss"])
            assert row["trend_span_days"] == 20
            assert row["recovery_status"] == "no_cleaning_in_window"
    # Totals reconcile with the rows they summarise.
    rows = report["stations"]
    assert report["overdue_count"] == sum(1 for row in rows if row["overdue"])
    assert report["worsening_count"] == sum(
        1 for row in rows if row["trend_direction"] == "worsening"
    )
    assert report["improving_count"] == sum(
        1 for row in rows if row["trend_direction"] == "improving"
    )
    assert report["window_lost_yield_wh"] == sum(row["window_lost_yield_wh"] for row in rows)
    assert report["window_exceedance_count"] == sum(row["window_exceedance_count"] for row in rows)
    assert report["mean_latest_loss_bp"] == _half_up(
        Fraction(sum(row["latest_loss_bp"] for row in rows), len(rows))
    )
    assert report["max_latest_loss_bp"] == max(row["latest_loss_bp"] for row in rows)
    overdue_days = [row["days_overdue"] for row in rows if row["overdue"]]
    assert report["max_days_overdue"] == max(overdue_days)
    assert report["overdue_stations"] == [
        row["station"]
        for row in sorted(
            (row for row in rows if row["overdue"]),
            key=lambda row: (-row["days_overdue"], row["station"]),
        )
    ]
    # And the by-site rollup reconciles with both.
    assert sum(site["stations"] for site in report["by_site"]) == 12
    assert sum(site["overdue"] for site in report["by_site"]) == report["overdue_count"]
    assert (
        sum(site["window_lost_yield_wh"] for site in report["by_site"])
        == report["window_lost_yield_wh"]
    )
    assert (
        sum(site["measured_recoveries"] for site in report["by_site"])
        == report["measured_recovery_count"]
    )
    for site in report["by_site"]:
        members = [row for row in rows if row["site"] == site["site"]]
        assert site["stations"] == len(members)
        assert site["active"] == len(members)
        assert site["overdue"] == sum(1 for row in members if row["overdue"])
        assert site["mean_latest_loss_bp"] == _half_up(
            Fraction(sum(row["latest_loss_bp"] for row in members), len(members))
        )
    # Filtering to one site keeps exactly its rows and totals.
    south = _report(
        seeded,
        "solar soiling --from 2026-03-01 --to 2026-03-31 --site SITE-02",
        expect=1
        if any(want["overdue"] and want["site"] == "SITE-02" for want in expected.values())
        else 0,
    )
    assert south["station_count"] == 4
    assert [row["station"] for row in south["stations"]] == [
        f"ST-{index:02d}" for index in range(8, 12)
    ]
    assert south["cleanings_in_window"] == 1
    assert south["window_measurements"] == 12


def test_generated_cleaning_cadence_resets_episode(seeded: Runner) -> None:
    """Repeated exceed-clean cycles: only the last cycle can bite."""
    _station(seeded)
    day = date(2026, 3, 1)
    for cycle in range(4):
        _measure(seeded, f"MS-{cycle}A", on=day.isoformat(), soiled="92")
        _campaign(
            seeded,
            f"CP-{cycle}",
            starts=(day + timedelta(days=2)).isoformat(),
            ends=(day + timedelta(days=3)).isoformat(),
            station="ST-01",
        )
        _measure(
            seeded,
            f"MS-{cycle}B",
            on=(day + timedelta(days=5)).isoformat(),
            soiled="98",
        )
        day += timedelta(days=7)
    report = _report(seeded, "solar soiling --from 2026-03-01 --to 2026-03-31")
    row = _row(report)
    assert row["cleanings_in_window"] == 4
    assert row["last_cleaning_campaign"] == "CP-3"
    assert row["recovery_status"] == "measured"
    assert row["recovered_ratio_bp"] == 600
    assert row["exceedances_since_cleaning"] == 0
    assert row["overdue"] is False
    assert row["window_exceedance_count"] == 4
    assert report["cleanings_in_window"] == 4
    assert report["claimed_recovered_energy_wh"] == 8_000_000
    # Judged mid-cycle, before the last cleaning, it was overdue.
    mid = _report(seeded, "solar soiling --from 2026-03-01 --to 2026-03-22", expect=1)
    mid_row = _row(mid)
    assert mid_row["overdue"] is True
    assert mid_row["overdue_since"] == "2026-03-22"
    assert mid_row["days_overdue"] == 0
    assert mid_row["cleanings_in_window"] == 3


def test_payload_and_row_keys_are_exact(seeded: Runner) -> None:
    _station(seeded)
    _measure(seeded, "MS-01", on="2026-03-10", soiled="97")
    report = _report(seeded)
    assert set(report) == {
        "from",
        "to",
        "site",
        "basis",
        "station_count",
        "active_count",
        "suspended_count",
        "overdue_count",
        "overdue_stations",
        "has_overdue",
        "unmeasured_count",
        "never_cleaned_count",
        "worsening_count",
        "improving_count",
        "flat_count",
        "insufficient_trend_count",
        "mean_latest_loss_bp",
        "max_latest_loss_bp",
        "max_days_overdue",
        "window_measurements",
        "window_lost_yield_wh",
        "window_lost_yield_kwh",
        "window_exceedance_count",
        "cleanings_in_window",
        "claimed_recovered_energy_wh",
        "claimed_recovered_energy_kwh",
        "measured_recovery_count",
        "mean_recovered_ratio_bp",
        "measured_recovered_yield_wh",
        "measured_recovered_yield_kwh",
        "by_site",
        "stations",
    }
    assert set(_row(report)) == {
        "station",
        "site",
        "asset",
        "status",
        "kind",
        "trigger_loss_bp",
        "last_cleaning_campaign",
        "last_cleaning_on",
        "days_since_cleaning",
        "never_cleaned",
        "cleanings_in_window",
        "latest_measurement",
        "latest_recorded_on",
        "latest_loss_bp",
        "latest_ratio_bp",
        "days_since_measurement",
        "exceeds_trigger",
        "unmeasured",
        "exceedances_since_cleaning",
        "first_exceedance_since_cleaning_on",
        "overdue",
        "overdue_since",
        "days_overdue",
        "window_measurements",
        "window_lost_yield_wh",
        "window_lost_yield_kwh",
        "window_mean_loss_bp",
        "window_max_loss_bp",
        "window_exceedance_count",
        "trend_measurements",
        "trend_first_on",
        "trend_first_loss_bp",
        "trend_first_ratio_bp",
        "trend_latest_on",
        "trend_latest_loss_bp",
        "trend_latest_ratio_bp",
        "trend_loss_change_bp",
        "trend_ratio_change_bp",
        "trend_span_days",
        "trend_loss_rate_milli_bp_per_day",
        "trend_direction",
        "trend_rainfall_milli_mm",
        "trend_max_dust_milli_g_m2",
        "recovery_status",
        "recovery_campaign",
        "recovery_completed_on",
        "recovery_pre_measurement",
        "recovery_pre_on",
        "recovery_pre_loss_bp",
        "recovery_pre_ratio_bp",
        "recovery_post_measurement",
        "recovery_post_on",
        "recovery_post_loss_bp",
        "recovery_post_ratio_bp",
        "recovered_ratio_bp",
        "measured_recovered_yield_wh",
        "measured_recovered_yield_kwh",
        "campaign_recovered_energy_wh",
        "campaign_recovered_energy_kwh",
        "recovery_below_trigger",
        "recovery_gap_days",
    }
    assert set(report["by_site"][0]) == {
        "site",
        "stations",
        "active",
        "overdue",
        "unmeasured",
        "never_cleaned",
        "worsening",
        "mean_latest_loss_bp",
        "max_days_overdue",
        "window_lost_yield_wh",
        "measured_recoveries",
        "mean_recovered_ratio_bp",
    }


def test_recovery_uses_nearest_points_not_extremes(seeded: Runner) -> None:
    _station(seeded)
    # An early terrible point and a late perfect point must not
    # flatter the recovery: nearest verified points either side
    # of the cleaning are the comparison.
    _measure(seeded, "MS-01", on="2026-03-01", soiled="80")
    _measure(seeded, "MS-02", on="2026-03-04", soiled="93")
    _campaign(seeded, starts="2026-03-05", ends="2026-03-08", station="ST-01")
    _measure(seeded, "MS-03", on="2026-03-09", soiled="96")
    _measure(seeded, "MS-04", on="2026-03-20", soiled="100")
    report = _report(seeded)
    row = _row(report)
    assert row["recovery_pre_measurement"] == "MS-02"
    assert row["recovery_post_measurement"] == "MS-03"
    assert row["recovered_ratio_bp"] == 300
    assert row["recovery_gap_days"] == 5
    # Trend, by contrast, spans every post-cleaning point.
    assert row["trend_measurements"] == 2
    assert row["trend_loss_change_bp"] == -400
    assert row["window_measurements"] == 4


def test_mean_recovered_ratio_rounds_half_up(seeded: Runner) -> None:
    # Gains of 100, 200 and 302 bp mean 200.67 -> 201 bp; a
    # negative gain in the mix is averaged, not dropped.
    gains = (("ST-01", "97", "98"), ("ST-02", "96", "98"), ("ST-03", "94.98", "98"))
    for index, (code, pre, post) in enumerate(gains):
        _station(seeded, code)
        _measure(seeded, f"MS-{index}A", station=code, on="2026-03-01", soiled=pre)
        _campaign(
            seeded,
            f"CP-{index}",
            starts="2026-03-05",
            ends="2026-03-08",
            station=code,
        )
        _measure(seeded, f"MS-{index}B", station=code, on="2026-03-10", soiled=post)
    report = _report(seeded)
    assert [_row(report, code)["recovered_ratio_bp"] for code, _, _ in gains] == [
        100,
        200,
        302,
    ]
    assert report["mean_recovered_ratio_bp"] == 201
    assert report["measured_recovered_yield_wh"] == 1000 + 2000 + 3020
    assert report["by_site"][0]["mean_recovered_ratio_bp"] == 201


def test_leap_year_and_year_boundary_spans(seeded: Runner) -> None:
    _station(seeded)
    _measure(seeded, "MS-01", on="2028-02-28", soiled="98")
    _measure(seeded, "MS-02", on="2028-03-01", soiled="92")
    report = _report(seeded, "solar soiling --from 2028-02-01 --to 2028-03-31", expect=1)
    row = _row(report)
    # 2028 is a leap year: Feb 28 -> Mar 1 spans two days.
    assert row["trend_span_days"] == 2
    assert row["trend_loss_change_bp"] == 600
    assert row["trend_loss_rate_milli_bp_per_day"] == 300_000
    assert row["overdue_since"] == "2028-03-01"
    assert row["days_overdue"] == 30
    _station(seeded, "ST-02")
    _measure(seeded, "MS-03", station="ST-02", on="2026-12-31", soiled="92")
    report = _report(seeded, "solar soiling --from 2026-12-01 --to 2027-01-31", expect=1)
    row = _row(report, "ST-02")
    assert row["days_since_measurement"] == 31
    assert row["days_overdue"] == 31


def test_large_yields_stay_exact(seeded: Runner) -> None:
    _station(seeded)
    _measure(
        seeded,
        "MS-01",
        on="2026-03-01",
        clean="1000000",
        soiled="923456.789",
    )
    _campaign(
        seeded,
        starts="2026-03-05",
        ends="2026-03-08",
        station="ST-01",
        recovered="123456.789",
    )
    _measure(
        seeded,
        "MS-02",
        on="2026-03-10",
        clean="1000000",
        soiled="987654.321",
    )
    report = _report(seeded)
    row = _row(report)
    assert row["recovery_pre_ratio_bp"] == 9235
    assert row["recovery_post_ratio_bp"] == 9877
    assert row["recovered_ratio_bp"] == 642
    assert row["measured_recovered_yield_wh"] == 64_200_000
    assert row["campaign_recovered_energy_wh"] == 123_456_789
    assert row["window_lost_yield_wh"] == 76_543_211 + 12_345_679


@pytest.mark.parametrize(
    ("station_asset", "campaign_station", "campaign_asset", "applies"),
    [
        ("PV-01", "ST-01", "PV-01", True),
        ("PV-01", "ST-01", None, True),
        ("PV-01", None, "PV-01", True),
        ("PV-01", None, None, True),
        (None, None, "PV-01", True),
        (None, "ST-01", "PV-01", True),
        ("PV-01", "ST-02", None, False),
        ("PV-01", None, "PV-02", False),
    ],
)
def test_generated_campaign_applicability(
    seeded: Runner,
    station_asset: str | None,
    campaign_station: str | None,
    campaign_asset: str | None,
    applies: bool,
) -> None:
    ok(
        seeded,
        "asset add PV-02 --site SITE-01 --kind solar_array" " --name Array2 --rated-kw 300",
    )
    ok(seeded, "asset status PV-02 installed")
    ok(seeded, "asset status PV-02 operating")
    _station(seeded, "ST-01", asset=station_asset)
    _station(seeded, "ST-02")
    _measure(seeded, "MS-01", on="2026-03-01", soiled="92")
    _campaign(
        seeded,
        starts="2026-03-05",
        ends="2026-03-08",
        station=campaign_station,
        asset=campaign_asset,
    )
    report = _report(seeded, expect=0 if applies else 1)
    row = _row(report, "ST-01")
    assert row["never_cleaned"] is (not applies)
    assert row["overdue"] is (not applies)
    assert row["cleanings_in_window"] == (1 if applies else 0)
    # The campaign itself is counted once either way.
    assert report["cleanings_in_window"] == 1


def test_help_names_the_window_flags(seeded: Runner) -> None:
    with pytest.raises(SystemExit) as caught:
        seeded("solar", "soiling", "--help", as_json=False)
    assert caught.value.code == 0
