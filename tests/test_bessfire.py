"""BESS enclosures, suppression, thermal detection and gas monitoring."""

from __future__ import annotations

from tests.conftest import (
    Runner,
    bf_active_enclosure,
    bf_active_suppression,
    bf_add_gas,
    bf_add_suppression,
    bf_add_thermal,
    err,
    err_status,
    ok,
)


def test_enclosure_bounds_and_asset_kind(seeded: Runner) -> None:
    # Capacity past the battery asset refused whole, not clamped.
    assert err_status(
        seeded,
        "bfenclosure add ENC-01 --asset BAT-01 --name C1 --chemistry lfp"
        " --rack-count 10 --capacity-kwh 1500 --separation-m 3"
        " --fire-rating-minutes 60 --commissioned-on 2025-06-01",
    ) == (2, "capacity_past_asset")
    # A solar array is not a battery enclosure host.
    assert (
        err(
            seeded,
            "bfenclosure add ENC-01 --asset PV-01 --name C1 --chemistry lfp"
            " --rack-count 10 --capacity-kwh 800 --separation-m 3"
            " --fire-rating-minutes 60 --commissioned-on 2025-06-01",
        )
        == "asset_not_battery"
    )
    assert (
        err(
            seeded,
            "bfenclosure add ENC-01 --asset BAT-01 --name C1 --chemistry lfp"
            " --rack-count 0 --capacity-kwh 800 --separation-m 3"
            " --fire-rating-minutes 60 --commissioned-on 2025-06-01",
        )
        == "non_positive_value"
    )
    enclosure = bf_active_enclosure(seeded)
    assert enclosure["capacity_wh"] == 800_000
    assert enclosure["capacity_per_rack_wh"] == 80_000
    assert enclosure["separation_m"] == "3.500"
    assert enclosure["active_suppression"] == 0
    # Duplicate code and bad transition are typed conflicts.
    assert err(seeded, "bfenclosure status ENC-01 active") == "already_in_status"
    assert err(seeded, "bfenclosure status ENC-01 planned") == "bad_transition"
    assert err_status(seeded, "bfenclosure show ENC-99") == (1, "enclosure_not_found")


def test_suppression_coverage_single_kind_and_test_date(seeded: Runner) -> None:
    bf_active_enclosure(seeded)
    # Coverage past 100% refused, not clamped.
    assert (
        err(
            seeded,
            "bfsuppression add SUP-01 --enclosure ENC-01 --kind clean_agent"
            " --agent-kg 120 --coverage-percent 101 --discharge-seconds 30"
            " --installed-on 2025-06-15 --last-test-on 2026-01-15",
        )
        == "coverage_out_of_range"
    )
    # Test before install refused.
    assert (
        err(
            seeded,
            "bfsuppression add SUP-01 --enclosure ENC-01 --kind clean_agent"
            " --agent-kg 120 --coverage-percent 95 --discharge-seconds 30"
            " --installed-on 2025-06-15 --last-test-on 2025-06-01",
        )
        == "tested_before_install"
    )
    suppression = bf_active_suppression(seeded)
    assert suppression["next_test_on"] == "2027-01-15"
    assert suppression["agent_kg"] == "120.000"
    # One live system of a kind per enclosure.
    assert (
        err(
            seeded,
            "bfsuppression add SUP-02 --enclosure ENC-01 --kind clean_agent"
            " --agent-kg 60 --coverage-percent 50 --discharge-seconds 20"
            " --installed-on 2025-07-01 --last-test-on 2026-01-15",
        )
        == "suppression_kind_taken"
    )
    # A different kind may coexist; enclosure cannot retire under either.
    bf_add_suppression(seeded, "SUP-02", **{"--kind": "aerosol"})
    assert err(seeded, "bfenclosure status ENC-01 retired") == "enclosure_suppression_live"
    ok(seeded, "bfsuppression status SUP-01 retired")
    ok(seeded, "bfsuppression status SUP-02 retired")
    ok(seeded, "bfenclosure status ENC-01 retired")
    # Retired enclosure takes no new suppression.
    assert (
        err(
            seeded,
            "bfsuppression add SUP-03 --enclosure ENC-01 --kind co2"
            " --agent-kg 60 --coverage-percent 50 --discharge-seconds 20"
            " --installed-on 2025-07-01 --last-test-on 2026-01-15",
        )
        == "enclosure_retired"
    )


def test_thermal_classification_severity_floor_and_verify(seeded: Runner) -> None:
    bf_active_enclosure(seeded)
    # 92.5C at 3C/min is an alarm: minor understates it.
    assert (
        err(
            seeded,
            "bfthermal add TH-01 --enclosure ENC-01 --source cell_sensor"
            " --detected-on 2026-02-01 --rack-ref RACK-3 --peak-temp-c 92.5"
            " --rise-c-min 3.0 --severity minor",
        )
        == "severity_below_floor"
    )
    thermal = bf_add_thermal(seeded)
    assert thermal["classification"] == "alarm"
    assert thermal["peak_temp_c"] == "92.5"
    # Same rack and day cannot be filed twice.
    assert (
        err(
            seeded,
            "bfthermal add TH-02 --enclosure ENC-01 --source bms"
            " --detected-on 2026-02-01 --rack-ref RACK-3 --peak-temp-c 95"
            " --rise-c-min 3.0 --severity major",
        )
        == "thermal_event_exists"
    )
    # Runaway by rate of rise alone, whatever the peak.
    runaway = bf_add_thermal(
        seeded,
        "TH-02",
        **{
            "--rack-ref": "RACK-4",
            "--peak-temp-c": "70",
            "--rise-c-min": "12.0",
            "--severity": "critical",
        },
    )
    assert runaway["classification"] == "runaway"
    # Watch band needs only minor.
    watch = bf_add_thermal(
        seeded,
        "TH-03",
        **{
            "--rack-ref": "RACK-5",
            "--peak-temp-c": "45",
            "--rise-c-min": "0.5",
            "--severity": "minor",
        },
    )
    assert watch["classification"] == "watch"
    # Verification is second-person and cannot predate detection.
    assert err(seeded, "bfthermal status TH-01 verified --on 2026-02-02") == (
        "segregation_of_duties"
    )
    assert (
        err(seeded, "bfthermal status TH-01 verified --on 2026-01-01", actor="ops.two")
        == "verified_before_recorded"
    )
    verified = ok(seeded, "bfthermal status TH-01 verified --on 2026-02-02", actor="ops.two")[
        "bf_thermal_event"
    ]
    assert verified["verified_by"] == "ops.two"
    # Enclosure cannot retire with unverified thermal events open.
    assert err(seeded, "bfenclosure status ENC-01 retired") == "enclosure_thermal_unverified"
    ok(seeded, "bfthermal status TH-02 void")
    ok(seeded, "bfthermal status TH-03 void")
    enclosure = ok(seeded, "bfenclosure show ENC-01")["bf_enclosure"]
    assert enclosure["unverified_thermal"] == 0


def test_gas_exceedance_derived_and_verified(seeded: Runner) -> None:
    bf_active_enclosure(seeded)
    reading = bf_add_gas(seeded, **{"--concentration-ppm": "1250"})
    assert reading["exceeds_threshold"] is True
    assert reading["headroom_ppm"] == -250
    assert reading["threshold_ratio_bp"] == 12500
    # One live reading per sensor, gas and day.
    assert (
        err(
            seeded,
            "bfgas add GAS-02 --enclosure ENC-01 --gas hydrogen --sensor GS-1"
            " --sampled-on 2026-02-01 --concentration-ppm 10 --threshold-ppm 1000",
        )
        == "gas_reading_exists"
    )
    assert err(seeded, "bfgas status GAS-01 verified --on 2026-02-02") == ("segregation_of_duties")
    ok(seeded, "bfgas status GAS-01 verified --on 2026-02-02", actor="ops.two")
    enclosure = ok(seeded, "bfenclosure show ENC-01")["bf_enclosure"]
    assert enclosure["gas_exceedances"] == 1
    listed = ok(seeded, "bfgas list --enclosure ENC-01 --gas hydrogen")["bf_gas_readings"]
    assert [row["code"] for row in listed] == ["GAS-01"]
    # Negative concentration is a validation error, never clamped to 0.
    assert (
        err_status(
            seeded,
            "bfgas add GAS-03 --enclosure ENC-01 --gas voc --sensor GS-2"
            " --sampled-on 2026-02-01 --concentration-ppm -5 --threshold-ppm 100",
        )[0]
        == 2
    )
