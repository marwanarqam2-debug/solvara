"""Soiling stations/measurements, cleaning robots and campaigns."""

from __future__ import annotations

from tests.conftest import (
    Runner,
    add_second_site,
    entity_factory,
    err,
    err_status,
    ok,
)

add_station = entity_factory(
    ("soilstation", "add"),
    {
        "--site": "SITE-01",
        "--kind": "paired_module",
        "--tilt-deg": "25",
        "--trigger-loss-percent": "5",
        "--reference-capacity-kw": "10",
        "--asset": "PV-01",
    },
    "soiling_station",
    "ST-01",
)
add_measurement = entity_factory(
    ("soilmeasure", "add"),
    {
        "--station": "ST-01",
        "--recorded-on": "2026-03-01",
        "--clean-yield-kwh": "100",
        "--soiled-yield-kwh": "92",
        "--dust-density-g-m2": "1.250",
        "--rainfall-mm": "0",
        "--method": "paired_reference",
    },
    "soiling_measurement",
    "MS-01",
)
add_robot = entity_factory(
    ("cleanrobot", "add"),
    {
        "--site": "SITE-01",
        "--kind": "wet_wash",
        "--coverage-ha-day": "2.5",
        "--water-tank-l": "500",
        "--energy-per-ha-kwh": "1.5",
    },
    "cleaning_robot",
    "RB-01",
)
add_campaign = entity_factory(
    ("cleancampaign", "add"),
    {
        "--site": "SITE-01",
        "--method": "robot_wet",
        "--planned-area-ha": "10",
        "--starts-on": "2026-03-05",
        "--ends-on": "2026-03-08",
        "--energy-price-usd-per-kwh": "0.10",
        "--robot": "RB-01",
        "--asset": "PV-01",
        "--station": "ST-01",
    },
    "cleaning_campaign",
    "CP-01",
)


def active_station(run: Runner) -> dict:  # type: ignore[type-arg]
    station = add_station(run)
    assert station["status"] == "draft" and station["trigger_loss_bp"] == 500
    assert station["cleaning_due"] is False and station["latest_loss_bp"] is None
    return ok(run, "soilstation status ST-01 active")["soiling_station"]


def verified_measurement(run: Runner) -> dict:  # type: ignore[type-arg]
    active_station(run)
    measured = add_measurement(run)
    assert measured["loss_bp"] == 800 and measured["soiling_ratio_bp"] == 9200
    assert measured["exceeds_trigger"] is True and measured["lost_yield_kwh"] == "8.000"
    # The recorder cannot verify their own loss figure.
    status, code = err_status(run, "soilmeasure status MS-01 verified --on 2026-03-02")
    assert (status, code) == (1, "segregation_of_duties")
    verified = ok(run, "soilmeasure status MS-01 verified --on 2026-03-02", actor="qa.lead")[
        "soiling_measurement"
    ]
    assert verified["status"] == "verified" and verified["verified_by"] == "qa.lead"
    station = ok(run, "soilstation show ST-01")["soiling_station"]
    assert station["latest_loss_bp"] == 800 and station["cleaning_due"] is True
    assert station["verified_measurements"] == 1
    return verified


def active_robot(run: Runner, code: str = "RB-01", **over: str) -> dict:  # type: ignore[type-arg]
    robot = add_robot(run, code, **over)
    assert robot["status"] == "planned"
    return ok(run, f"cleanrobot status {code} active")["cleaning_robot"]


def test_station_and_measurement_lifecycle(seeded: Runner) -> None:
    verified_measurement(seeded)
    listed = ok(seeded, "soilmeasure list --station ST-01 --status verified")
    assert listed["count"] == 1
    assert ok(seeded, "soilstation list --site SITE-01 --kind paired_module")["count"] == 1
    # Verified is terminal; suspend/reactivate keeps the station live.
    assert err_status(seeded, "soilmeasure status MS-01 void")[1] == "bad_transition"
    assert ok(seeded, "soilstation status ST-01 suspended")["soiling_station"]["status"] == (
        "suspended"
    )
    # A suspended station takes no measurements.
    status, code = err_status(
        seeded,
        "soilmeasure add MS-02 --station ST-01 --recorded-on 2026-03-03"
        " --clean-yield-kwh 100 --soiled-yield-kwh 95 --dust-density-g-m2 1"
        " --rainfall-mm 2 --method paired_reference",
    )
    assert (status, code) == (1, "station_not_active")
    assert ok(seeded, "soilstation status ST-01 active")["soiling_station"]["status"] == "active"
    assert ok(seeded, "soilstation status ST-01 retired")["soiling_station"]["status"] == "retired"
    assert err_status(seeded, "soilstation status ST-01 active")[1] == "bad_transition"


def test_station_validation_and_retire_guards(seeded: Runner) -> None:
    # Asset must be a solar array at the site; percents are exact.
    assert (
        err(
            seeded,
            "soilstation add ST-02 --site SITE-01 --kind optical --tilt-deg 25"
            " --trigger-loss-percent 5 --reference-capacity-kw 10 --asset BAT-01",
        )
        == "asset_not_array"
    )
    assert (
        err(
            seeded,
            "soilstation add ST-02 --site SITE-01 --kind optical --tilt-deg 95"
            " --trigger-loss-percent 5 --reference-capacity-kw 10",
        )
        == "tilt_out_of_range"
    )
    assert (
        err(
            seeded,
            "soilstation add ST-02 --site SITE-01 --kind optical --tilt-deg 25"
            " --trigger-loss-percent 0 --reference-capacity-kw 10",
        )
        == "bad_threshold"
    )
    assert (
        err(
            seeded,
            "soilstation add ST-02 --site SITE-99 --kind optical --tilt-deg 25"
            " --trigger-loss-percent 5 --reference-capacity-kw 10",
        )
        == "site_not_found"
    )
    active_station(seeded)
    add_measurement(seeded)
    # Retirement is refused while a measurement is unverified, and a
    # duplicate live station/date/method measurement is refused.
    assert err_status(seeded, "soilstation status ST-01 retired")[1] == (
        "station_measurements_open"
    )
    assert (
        err(
            seeded,
            "soilmeasure add MS-02 --station ST-01 --recorded-on 2026-03-01"
            " --clean-yield-kwh 100 --soiled-yield-kwh 90 --dust-density-g-m2 1"
            " --rainfall-mm 0 --method paired_reference",
        )
        == "measurement_duplicate"
    )
    # Soiled cannot out-yield clean; fractional watt-hours refused.
    status, code = err_status(
        seeded,
        "soilmeasure add MS-02 --station ST-01 --recorded-on 2026-03-02"
        " --clean-yield-kwh 100 --soiled-yield-kwh 101 --dust-density-g-m2 1"
        " --rainfall-mm 0 --method iv_curve",
    )
    assert (status, code) == (2, "soiled_above_clean")
    assert (
        err(
            seeded,
            "soilmeasure add MS-02 --station ST-01 --recorded-on 2026-03-02"
            " --clean-yield-kwh 100.0001 --soiled-yield-kwh 90"
            " --dust-density-g-m2 1 --rainfall-mm 0 --method iv_curve",
        )
        == "fractional_unit"
    )
    # Voiding frees the slot and the retirement guard.
    assert ok(seeded, "soilmeasure status MS-01 void")["soiling_measurement"]["status"] == "void"
    assert ok(seeded, "soilstation status ST-01 retired")["soiling_station"]["status"] == "retired"


def test_robot_kind_and_tank_rules(seeded: Runner) -> None:
    assert (
        err(
            seeded,
            "cleanrobot add RB-02 --site SITE-01 --kind dry_brush"
            " --coverage-ha-day 3 --water-tank-l 100 --energy-per-ha-kwh 1",
        )
        == "dry_robot_tank"
    )
    assert (
        err(
            seeded,
            "cleanrobot add RB-02 --site SITE-01 --kind wet_wash"
            " --coverage-ha-day 3 --water-tank-l 0 --energy-per-ha-kwh 1",
        )
        == "wet_robot_tank"
    )
    robot = active_robot(seeded)
    assert robot["coverage_ha_day"] == "2.500" and robot["water_tank_l"] == "500.000"
    assert ok(seeded, "cleanrobot list --kind wet_wash")["count"] == 1
    assert ok(seeded, "cleanrobot status RB-01 maintenance")["cleaning_robot"]["status"] == (
        "maintenance"
    )
    assert ok(seeded, "cleanrobot status RB-01 active")["cleaning_robot"]["status"] == "active"


def completed_campaign(run: Runner) -> dict:  # type: ignore[type-arg]
    verified_measurement(run)
    active_robot(run)
    campaign = add_campaign(run)
    assert campaign["status"] == "draft" and campaign["net_benefit_cents"] is None
    # Approval is second-person.
    assert err_status(run, "cleancampaign status CP-01 approved")[1] == "segregation_of_duties"
    approved = ok(run, "cleancampaign status CP-01 approved", actor="ops.manager")[
        "cleaning_campaign"
    ]
    assert approved["approved_by"] == "ops.manager"
    assert ok(run, "cleancampaign status CP-01 in_progress")["cleaning_campaign"]["status"] == (
        "in_progress"
    )
    done = ok(
        run,
        "cleancampaign status CP-01 completed --cleaned-area-ha 9.5"
        " --water-used-l 1200 --cost-usd 80 --recovered-energy-kwh 2000",
        actor="field.tech",
    )["cleaning_campaign"]
    # 2000 kWh at $0.10 = $200 recovered against $80 cost.
    assert done["recovered_value_cents"] == 20000 and done["net_benefit_cents"] == 12000
    assert done["payback_bp"] == 25000 and done["worthwhile"] is True
    assert done["cost_per_ha_cents"] == 842 and done["water_per_ha_milli_l"] == 126316
    return done


def test_campaign_settlement_segregation(seeded: Runner) -> None:
    completed_campaign(seeded)
    # Neither creator nor completer may confirm settlement.
    assert err_status(seeded, "cleancampaign status CP-01 settled")[1] == ("segregation_of_duties")
    assert (
        err_status(seeded, "cleancampaign status CP-01 settled", actor="field.tech")[1]
        == "segregation_of_duties"
    )
    # Failed settlement leaves the campaign completed (rollback).
    shown = ok(seeded, "cleancampaign show CP-01")["cleaning_campaign"]
    assert shown["status"] == "completed" and shown["settled_by"] is None
    settled = ok(
        seeded, "cleancampaign status CP-01 settled --on 2026-03-10", actor="finance.lead"
    )["cleaning_campaign"]
    assert settled["status"] == "settled" and settled["settled_by"] == "finance.lead"
    robot = ok(seeded, "cleanrobot show RB-01")["cleaning_robot"]
    assert robot["completed_campaigns"] == 1 and robot["cleaned_area_ha"] == "9.500"
    assert robot["water_used_l"] == "1200.000" and robot["open_campaigns"] == 0


def test_campaign_validation_and_actuals(seeded: Runner) -> None:
    verified_measurement(seeded)
    active_robot(seeded)
    active_robot(seeded, "RB-02", **{"--kind": "dry_brush", "--water-tank-l": "0"})
    # Method/robot matching: dry robot cannot wet-wash, manual takes none.
    assert (
        err(
            seeded,
            "cleancampaign add CP-02 --site SITE-01 --method robot_wet"
            " --planned-area-ha 5 --starts-on 2026-03-05 --ends-on 2026-03-06"
            " --energy-price-usd-per-kwh 0.10 --robot RB-02",
        )
        == "robot_kind_mismatch"
    )
    assert (
        err(
            seeded,
            "cleancampaign add CP-02 --site SITE-01 --method manual_wet"
            " --planned-area-ha 5 --starts-on 2026-03-05 --ends-on 2026-03-06"
            " --energy-price-usd-per-kwh 0.10 --robot RB-01",
        )
        == "robot_not_allowed"
    )
    assert (
        err(
            seeded,
            "cleancampaign add CP-02 --site SITE-01 --method robot_dry"
            " --planned-area-ha 5 --starts-on 2026-03-06 --ends-on 2026-03-05"
            " --energy-price-usd-per-kwh 0.10 --robot RB-02",
        )
        == "bad_period"
    )
    add_campaign(seeded)
    # A second overlapping campaign for the same robot cannot approve.
    add_campaign(seeded, "CP-02", **{"--starts-on": "2026-03-06", "--ends-on": "2026-03-09"})
    ok(seeded, "cleancampaign status CP-01 approved", actor="ops.manager")
    assert (
        err_status(seeded, "cleancampaign status CP-02 approved", actor="ops.manager")[1]
        == "robot_double_booked"
    )
    # Robot retirement is refused while campaigns are open.
    assert err_status(seeded, "cleanrobot status RB-01 retired")[1] == "robot_campaigns_open"
    ok(seeded, "cleancampaign status CP-01 in_progress")
    # Completion needs every actual, within plan, wet water positive.
    assert err_status(seeded, "cleancampaign status CP-01 completed")[1] == "actuals_required"
    assert (
        err(
            seeded,
            "cleancampaign status CP-01 completed --cleaned-area-ha 11"
            " --water-used-l 10 --cost-usd 1 --recovered-energy-kwh 1",
        )
        == "cleaned_above_planned"
    )
    assert (
        err(
            seeded,
            "cleancampaign status CP-01 completed --cleaned-area-ha 5"
            " --water-used-l 0 --cost-usd 1 --recovered-energy-kwh 1",
        )
        == "wet_campaign_no_water"
    )
    # Failed completions roll back: still in progress, no actuals.
    shown = ok(seeded, "cleancampaign show CP-01")["cleaning_campaign"]
    assert shown["status"] == "in_progress" and shown["cleaned_area_milli_ha"] is None
    # Dry campaign records zero water.
    ok(seeded, "cleancampaign status CP-02 cancelled")
    add_campaign(
        seeded,
        "CP-03",
        **{
            "--method": "robot_dry",
            "--robot": "RB-02",
            "--starts-on": "2026-03-12",
            "--ends-on": "2026-03-13",
        },
    )
    ok(seeded, "cleancampaign status CP-03 approved", actor="ops.manager")
    ok(seeded, "cleancampaign status CP-03 in_progress")
    assert (
        err(
            seeded,
            "cleancampaign status CP-03 completed --cleaned-area-ha 5"
            " --water-used-l 10 --cost-usd 1 --recovered-energy-kwh 1",
        )
        == "dry_campaign_water"
    )


def test_campaign_robot_and_station_resolution(seeded: Runner) -> None:
    verified_measurement(seeded)
    active_robot(seeded)
    base = (
        "cleancampaign add CP-09 --site SITE-01 --planned-area-ha 5"
        " --starts-on 2026-03-05 --ends-on 2026-03-06"
        " --energy-price-usd-per-kwh 0.10"
    )
    # A robot method without a robot is refused.
    assert err(seeded, f"{base} --method robot_wet") == "robot_required"
    add_second_site(seeded)
    active_robot(seeded, "RB-02", **{"--site": "SITE-02"})
    assert err(seeded, f"{base} --method robot_wet --robot RB-02") == ("robot_site_mismatch")
    # Station at another site likewise.
    add_station(seeded, "ST-02", **{"--site": "SITE-02", "--asset": ""})
    ok(seeded, "soilstation status ST-02 active")
    assert err(seeded, f"{base} --method robot_wet --robot RB-01 --station ST-02") == (
        "station_site_mismatch"
    )
    # A campaign need not name a station.
    campaign = add_campaign(seeded, "CP-01", **{"--station": ""})
    assert campaign["station"] is None
    # Retired robot cannot be booked; a robot retired after drafting
    # blocks approval.
    add_robot(seeded, "RB-03")
    ok(seeded, "cleanrobot status RB-03 retired")
    assert err(seeded, f"{base} --method robot_wet --robot RB-03") == "robot_retired"
    ok(seeded, "cleanrobot status RB-01 maintenance")
    assert (
        err(seeded, "cleancampaign status CP-01 approved", actor="ops.manager")
        == "robot_not_active"
    )


def test_campaign_completion_and_settlement_timing(seeded: Runner) -> None:
    verified_measurement(seeded)
    active_robot(seeded)
    add_campaign(seeded)
    ok(seeded, "cleancampaign status CP-01 approved", actor="ops.manager")
    ok(seeded, "cleancampaign status CP-01 in_progress")
    assert (
        err(
            seeded,
            "cleancampaign status CP-01 completed --on 2026-03-01"
            " --cleaned-area-ha 9.5 --water-used-l 1200 --cost-usd 80"
            " --recovered-energy-kwh 2000",
            actor="field.tech",
        )
        == "completed_before_start"
    )
    ok(
        seeded,
        "cleancampaign status CP-01 completed --on 2026-03-08"
        " --cleaned-area-ha 9.5 --water-used-l 1200 --cost-usd 80"
        " --recovered-energy-kwh 2000",
        actor="field.tech",
    )
    assert (
        err(
            seeded,
            "cleancampaign status CP-01 settled --on 2026-03-07",
            actor="finance.lead",
        )
        == "settled_before_completed"
    )
    settled = ok(
        seeded, "cleancampaign status CP-01 settled --on 2026-03-08", actor="finance.lead"
    )["cleaning_campaign"]
    assert settled["status"] == "settled" and settled["settled_on"] == "2026-03-08"
