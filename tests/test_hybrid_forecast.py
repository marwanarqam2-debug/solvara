"""Combined hybrid forecasting and metered output intervals."""

from __future__ import annotations

from tests.conftest import Runner, err, ok
from tests.test_hybrid import active_plant

FORECAST = (
    "hybforecast add {code} --plant HYB-01 --period-start {start}"
    " --horizon-hours {horizon} --solar-forecast-kwh {solar}"
    " --wind-forecast-kwh {wind} --confidence-percent {confidence}"
)
INTERVAL = (
    "hybinterval add {code} --plant HYB-01 --interval-start {start}"
    " --solar-output-kwh {solar} --wind-output-kwh {wind} --exported-kwh {exported}"
)


def forecast(run: Runner, code: str = "FC-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "start": "2026-06-01T00:00:00Z",
        "horizon": "2",
        "solar": "1000",
        "wind": "800",
        "confidence": "80",
        **over,
    }
    return ok(run, FORECAST.format(code=code, **fields))["hyb_forecast"]


def test_combined_forecast_derives_expected_curtailment(seeded: Runner) -> None:
    active_plant(seeded)  # 500+500 kW nameplate, 800 kW shared limit
    row = forecast(seeded)
    assert row["combined_wh"] == 1_800_000 and row["solar_share_bp"] == 5556
    # Two hours at the 800 kW limit carry 1600 kWh of the 1800.
    assert row["exportable_wh"] == 1_600_000
    assert row["expected_curtailed_wh"] == 200_000
    assert row["expected_curtailment_bp"] == 1111
    assert row["capacity_factor_bp"] == 9000 and row["limit_utilisation_bp"] == 10_000
    assert row["confidence_bp"] == 8000 and row["status"] == "recorded"
    listed = ok(seeded, "hybforecast list --plant HYB-01 --status recorded")["hyb_forecasts"]
    assert [item["code"] for item in listed] == ["FC-01"]


def test_forecast_validation_and_uniqueness(seeded: Runner) -> None:
    active_plant(seeded)
    forecast(seeded)
    assert (
        err(
            seeded,
            FORECAST.format(
                code="FC-02",
                start="2026-06-01T00:00:00Z",
                horizon="2",
                solar="10",
                wind="10",
                confidence="50",
            ),
        )
        == "forecast_exists"
    )
    # Solar alone may not exceed 500 kW over the horizon.
    assert (
        err(
            seeded,
            FORECAST.format(
                code="FC-02",
                start="2026-06-02T00:00:00Z",
                horizon="2",
                solar="1001",
                wind="0",
                confidence="50",
            ),
        )
        == "energy_exceeds_nameplate"
    )
    assert (
        err(
            seeded,
            FORECAST.format(
                code="FC-02",
                start="2026-06-02T00:30:00Z",
                horizon="2",
                solar="10",
                wind="10",
                confidence="50",
            ),
        )
        == "period_not_aligned"
    )
    assert (
        err(
            seeded,
            FORECAST.format(
                code="FC-02",
                start="2026-06-02T00:00:00Z",
                horizon="0",
                solar="10",
                wind="10",
                confidence="50",
            ),
        )
        == "horizon_out_of_range"
    )
    assert (
        err(
            seeded,
            FORECAST.format(
                code="FC-02",
                start="2026-06-02T00:00:00Z",
                horizon="169",
                solar="10",
                wind="10",
                confidence="50",
            ),
        )
        == "horizon_out_of_range"
    )
    assert (
        err(
            seeded,
            FORECAST.format(
                code="FC-02",
                start="2026-06-02T00:00:00Z",
                horizon="2",
                solar="0",
                wind="0",
                confidence="50",
            ),
        )
        == "forecast_empty"
    )
    assert (
        err(
            seeded,
            FORECAST.format(
                code="FC-02",
                start="2026-06-02T00:00:00Z",
                horizon="2",
                solar="10",
                wind="10",
                confidence="101",
            ),
        )
        == "confidence_out_of_range"
    )
    # Voiding frees the period for a corrected forecast.
    ok(seeded, "hybforecast status FC-01 void")
    assert forecast(seeded, code="FC-02")["status"] == "recorded"


def test_forecast_verification_is_second_person(seeded: Runner) -> None:
    active_plant(seeded)
    forecast(seeded)
    assert err(seeded, "hybforecast status FC-01 verified --on 2026-06-01") == (
        "segregation_of_duties"
    )
    assert (
        err(seeded, "hybforecast status FC-01 verified --on 2026-05-31", actor="assurance.lead")
        == "verified_before_period"
    )
    verified = ok(
        seeded, "hybforecast status FC-01 verified --on 2026-06-01", actor="assurance.lead"
    )["hyb_forecast"]
    assert verified["verified_by"] == "assurance.lead"
    plant = ok(seeded, "hybplant show HYB-01")["hyb_plant"]
    assert plant["verified_forecasts"] == 1


def test_interval_derives_clipping(seeded: Runner) -> None:
    active_plant(seeded)
    row = ok(
        seeded,
        INTERVAL.format(
            code="INT-01", start="2026-06-01T11:00:00Z", solar="450", wind="350", exported="800"
        ),
    )["hyb_interval"]
    assert row["generated_wh"] == 800_000 and row["clipped_wh"] == 0
    row = ok(
        seeded,
        INTERVAL.format(
            code="INT-02", start="2026-06-01T12:00:00Z", solar="500", wind="400", exported="800"
        ),
    )["hyb_interval"]
    assert row["generated_wh"] == 900_000 and row["clipped_wh"] == 100_000
    assert row["clipping_bp"] == 1111 and row["limit_utilisation_bp"] == 10_000
    assert row["capacity_factor_bp"] == 9000 and row["solar_share_bp"] == 5556
    ok(seeded, "hybinterval status INT-02 verified --on 2026-06-01", actor="assurance.lead")
    plant = ok(seeded, "hybplant show HYB-01")["hyb_plant"]
    assert plant["verified_generated_wh"] == 900_000
    assert plant["verified_exported_wh"] == 800_000
    assert plant["verified_clipped_wh"] == 100_000 and plant["clipping_bp"] == 1111


def test_interval_validation(seeded: Runner) -> None:
    active_plant(seeded)
    base = {"start": "2026-06-01T11:00:00Z", "solar": "450", "wind": "350", "exported": "800"}
    assert err(seeded, INTERVAL.format(code="INT-01", **{**base, "exported": "801"})) == (
        "export_exceeds_generation"
    )
    assert (
        err(seeded, INTERVAL.format(code="INT-01", **{**base, "solar": "500", "exported": "801"}))
        == "export_exceeds_limit"
    )
    assert err(seeded, INTERVAL.format(code="INT-01", **{**base, "solar": "501"})) == (
        "energy_exceeds_nameplate"
    )
    assert (
        err(seeded, INTERVAL.format(code="INT-01", **{**base, "start": "2026-06-01T11:15:00Z"}))
        == "period_not_aligned"
    )
    ok(seeded, INTERVAL.format(code="INT-01", **base))
    assert err(seeded, INTERVAL.format(code="INT-02", **base)) == "interval_exists"
    assert err(seeded, "hybinterval status INT-01 verified --on 2026-06-01") == (
        "segregation_of_duties"
    )
