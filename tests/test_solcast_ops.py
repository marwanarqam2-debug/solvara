"""Solar-forecasting stations, calibrations and forecast runs."""

from __future__ import annotations

from tests.conftest import Runner, err, err_status, ok

STATION = (
    "solstation add {code} --site {site} --sensor-kind {kind}"
    " --installed-on {installed}"
    " --calibration-interval-days {interval}"
    " --accuracy-class {accuracy} --latitude-mdeg {lat}"
    " --longitude-mdeg {lon} --tilt-deg {tilt}"
    " --azimuth-deg {azimuth} --sample-interval-s {sample}"
)
CALIB = (
    "solcalib add {code} --station {station} --method {method}"
    " --calibrated-on {calibrated} --reference-ref {reference}"
    " --drift-bp {drift} --uncertainty-bp {uncertainty}"
    " --result {result}"
)
RUN = (
    "solrun add {code} --station {station} --model-ref {model}"
    " --model-version {version} --issued-at {issued}"
    " --valid-from {valid_from} --valid-to {valid_to}"
    " --step-minutes {step} --peak-ghi-milli {peak}"
    " --mean-ghi-milli {mean} --clear-sky-index-bp {csi}"
)


def _station_fields(**over: str) -> dict[str, str]:
    fields = {
        "code": "SOL-01",
        "site": "SITE-01",
        "kind": "pyranometer",
        "installed": "2026-01-01",
        "interval": "365",
        "accuracy": "first_class",
        "lat": "30044",
        "lon": "31236",
        "tilt": "30",
        "azimuth": "180",
        "sample": "60",
    }
    fields.update(over)
    return fields


def add_station(run: Runner, code: str = "SOL-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, STATION.format(**_station_fields(code=code, **over)))["solcast_station"]


def _calib_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "station": "SOL-01",
        "method": "field",
        "calibrated": "2026-01-01",
        "reference": "REF-9",
        "drift": "120",
        "uncertainty": "150",
        "result": "pass",
    }
    fields.update(over)
    return fields


def add_calib(run: Runner, code: str = "CAL-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, CALIB.format(**_calib_fields(code, **over)))["solcast_calibration"]


def verified_calib(run: Runner, code: str = "CAL-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_calib(run, code, **over)
    return ok(run, f"solcalib status {code} verified --on 2026-01-02", actor="chief.engineer")[
        "solcast_calibration"
    ]


def active_station(run: Runner) -> dict:  # type: ignore[type-arg]
    add_station(run)
    verified_calib(run)
    return ok(
        run,
        "solstation status SOL-01 active --on 2026-01-03",
        actor="chief.engineer",
    )["solcast_station"]


def _run_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "station": "SOL-01",
        "model": "SOLAR-NWP",
        "version": "4.2",
        "issued": "2026-06-01T00:00:00Z",
        "valid_from": "2026-06-01T06:00:00Z",
        "valid_to": "2026-06-01T18:00:00Z",
        "step": "60",
        "peak": "950000",
        "mean": "520000",
        "csi": "8200",
    }
    fields.update(over)
    return fields


def add_run(run: Runner, code: str = "RUN-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, RUN.format(**_run_fields(code, **over)))["solcast_run"]


def published_run(run: Runner, code: str = "RUN-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_run(run, code, **over)
    return ok(run, f"solrun status {code} published --on 2026-06-01", actor="chief.engineer")[
        "solcast_run"
    ]


def test_station_envelope_and_derived_figures(seeded: Runner) -> None:
    station = add_station(seeded)
    assert station["status"] == "draft"
    assert station["site"] == "SITE-01"
    assert station["samples_per_day"] == 1440
    assert station["calibrations"] == 0
    assert station["calibration_expires_on"] is None
    assert station["mean_mape_bp"] is None
    shown = ok(seeded, "solstation show SOL-01")["solcast_station"]
    assert shown["code"] == "SOL-01"
    listed = ok(seeded, "solstation list --sensor-kind pyranometer")
    assert [row["code"] for row in listed["solcast_stations"]] == ["SOL-01"]
    assert ok(seeded, "solstation list --status active")["solcast_stations"] == []


def test_station_range_and_kind_guards(seeded: Runner) -> None:
    cases = [
        ({"lat": "90001"}, "solcast_latitude_mdeg_out_of_range"),
        ({"lon": "-180001"}, "solcast_longitude_mdeg_out_of_range"),
        ({"tilt": "91"}, "solcast_tilt_deg_out_of_range"),
        ({"azimuth": "360"}, "solcast_azimuth_deg_out_of_range"),
        ({"sample": "0"}, "solcast_sample_interval_s_out_of_range"),
        ({"interval": "29"}, "solcast_calibration_interval_days_out_of_range"),
        (
            {"kind": "pyrheliometer", "tilt": "0"},
            "solcast_pyrheliometer_tilt",
        ),
        (
            {"kind": "sky_imager", "sample": "600"},
            "solcast_sky_imager_interval",
        ),
    ]
    for over, code in cases:
        status, error = err_status(seeded, STATION.format(**_station_fields(**over)))
        assert (status, error) == (2, code), over
    assert err(seeded, STATION.format(**_station_fields(site="SITE-99"))) == ("site_not_found")


def test_station_duplicate_orientation_conflicts(seeded: Runner) -> None:
    add_station(seeded)
    assert err(seeded, STATION.format(**_station_fields(code="SOL-02"))) == (
        "solcast_station_duplicate_orientation"
    )
    # A different orientation is a different instrument position.
    add_station(seeded, "SOL-02", azimuth="90")
    add_station(seeded, "SOL-03", kind="reference_cell")


def test_activation_needs_second_person_and_covering_calibration(
    seeded: Runner,
) -> None:
    add_station(seeded)
    # Same actor cannot approve their own station.
    assert err(seeded, "solstation status SOL-01 active --on 2026-01-03") == (
        "segregation_of_duties"
    )
    # Second person, but no calibration covers the date yet.
    assert (
        err(
            seeded,
            "solstation status SOL-01 active --on 2026-01-03",
            actor="chief.engineer",
        )
        == "solcast_calibration_not_covering"
    )
    # A recorded (unverified) calibration is not cover.
    add_calib(seeded)
    assert (
        err(
            seeded,
            "solstation status SOL-01 active --on 2026-01-03",
            actor="chief.engineer",
        )
        == "solcast_calibration_not_covering"
    )
    ok(seeded, "solcalib status CAL-01 verified --on 2026-01-02", actor="chief.engineer")
    station = ok(
        seeded,
        "solstation status SOL-01 active --on 2026-01-03",
        actor="chief.engineer",
    )["solcast_station"]
    assert station["status"] == "active"
    assert station["approved_by"] == "chief.engineer"
    assert station["calibration_expires_on"] == "2027-01-01"
    assert station["verified_calibrations"] == 1


def test_activation_after_calibration_expiry_refused(seeded: Runner) -> None:
    add_station(seeded)
    verified_calib(seeded)
    assert (
        err(
            seeded,
            "solstation status SOL-01 active --on 2027-06-01",
            actor="chief.engineer",
        )
        == "solcast_calibration_not_covering"
    )


def test_suspend_and_return_rechecks_cover(seeded: Runner) -> None:
    active_station(seeded)
    ok(seeded, "solstation status SOL-01 suspended --on 2026-06-01")
    back = ok(seeded, "solstation status SOL-01 active --on 2026-06-02")
    assert back["solcast_station"]["status"] == "active"
    ok(seeded, "solstation status SOL-01 suspended --on 2026-06-03")
    assert err(seeded, "solstation status SOL-01 active --on 2027-06-01") == (
        "solcast_calibration_not_covering"
    )


def test_retire_guards(seeded: Runner) -> None:
    active_station(seeded)
    assert err(seeded, "solstation status SOL-01 retired --on 2026-06-01") == (
        "segregation_of_duties"
    )
    add_calib(seeded, "CAL-02", calibrated="2026-06-01")
    assert (
        err(
            seeded,
            "solstation status SOL-01 retired --on 2026-06-02",
            actor="chief.engineer",
        )
        == "solcast_calibrations_unverified"
    )
    ok(seeded, "solcalib status CAL-02 void --on 2026-06-02")
    retired = ok(
        seeded,
        "solstation status SOL-01 retired --on 2026-06-03",
        actor="chief.engineer",
    )["solcast_station"]
    assert retired["status"] == "retired"
    assert retired["retired_by"] == "chief.engineer"
    # The orientation frees up once retired.
    add_station(seeded, "SOL-02")
    assert err(seeded, CALIB.format(**_calib_fields("CAL-03"))) == ("solcast_station_retired")


def test_calibration_expiry_is_derived_from_interval(seeded: Runner) -> None:
    add_station(seeded, interval="180")
    calib = add_calib(seeded)
    assert calib["expires_on"] == "2026-06-30"
    assert calib["valid_days"] == 180
    assert calib["abs_drift_bp"] == 120
    assert calib["covers_station"] is False
    verified = ok(
        seeded, "solcalib status CAL-01 verified --on 2026-01-02", actor="chief.engineer"
    )["solcast_calibration"]
    assert verified["covers_station"] is True


def test_calibration_result_must_agree_with_numbers(seeded: Runner) -> None:
    add_station(seeded)
    cases = [
        ({"drift": "501"}, "solcast_calibration_pass_inconsistent"),
        ({"uncertainty": "301"}, "solcast_calibration_pass_inconsistent"),
        (
            {"drift": "1001", "result": "conditional"},
            "solcast_calibration_conditional_inconsistent",
        ),
        ({"drift": "2001", "result": "fail"}, "solcast_drift_bp_out_of_range"),
        ({"uncertainty": "-1"}, "solcast_uncertainty_bp_out_of_range"),
        ({"calibrated": "2025-12-31"}, "solcast_calibrated_before_installed"),
    ]
    for over, code in cases:
        assert err(seeded, CALIB.format(**_calib_fields("CAL-01", **over))) == code
    # A fail may carry any drift; it simply never covers the station.
    failed = add_calib(seeded, drift="1800", result="fail")
    assert failed["result"] == "fail"


def test_calibration_duplicate_day_and_void(seeded: Runner) -> None:
    add_station(seeded)
    verified_calib(seeded)
    assert err(seeded, CALIB.format(**_calib_fields("CAL-02"))) == (
        "solcast_calibration_duplicate_day"
    )
    # Voiding a verified calibration is second-person against verifier.
    assert (
        err(seeded, "solcalib status CAL-01 void --on 2026-02-01", actor="chief.engineer")
        == "segregation_of_duties"
    )
    voided = ok(seeded, "solcalib status CAL-01 void --on 2026-02-01")["solcast_calibration"]
    assert voided["status"] == "void"
    assert voided["verified_by"] is None
    # The day frees up after voiding.
    add_calib(seeded, "CAL-02")
    listed = ok(seeded, "solcalib list --station SOL-01 --status recorded")
    assert [row["code"] for row in listed["solcast_calibrations"]] == ["CAL-02"]


def test_calibration_verify_second_person_and_dating(seeded: Runner) -> None:
    add_station(seeded)
    add_calib(seeded)
    assert err(seeded, "solcalib status CAL-01 verified --on 2026-01-02") == (
        "segregation_of_duties"
    )
    assert (
        err(
            seeded,
            "solcalib status CAL-01 verified --on 2025-12-31",
            actor="chief.engineer",
        )
        == "solcast_verified_before_calibrated"
    )


def test_run_envelope_and_derived_steps(seeded: Runner) -> None:
    active_station(seeded)
    run = add_run(seeded)
    assert run["status"] == "draft"
    assert run["window_minutes"] == 720
    assert run["steps"] == 12
    assert run["scores"] == 0
    assert run["verified_mape_bp"] is None
    listed = ok(seeded, "solrun list --station SOL-01 --model-ref SOLAR-NWP")
    assert [row["code"] for row in listed["solcast_runs"]] == ["RUN-01"]


def test_run_needs_active_station(seeded: Runner) -> None:
    add_station(seeded)
    assert err(seeded, RUN.format(**_run_fields("RUN-01"))) == ("solcast_station_not_active")


def test_run_window_and_summary_guards(seeded: Runner) -> None:
    active_station(seeded)
    cases = [
        (
            {"valid_to": "2026-06-01T06:00:00Z"},
            "solcast_run_window_inverted",
        ),
        (
            {"valid_to": "2026-06-09T06:00:00Z", "step": "1440"},
            "solcast_run_window_too_long",
        ),
        ({"step": "45"}, "solcast_step_minutes_unsupported"),
        (
            {"valid_to": "2026-06-01T18:30:00Z"},
            "solcast_run_window_not_stepped",
        ),
        (
            {"issued": "2026-06-01T18:00:00Z"},
            "solcast_run_issued_after_window",
        ),
        (
            {"issued": "2026-05-29T00:00:00Z"},
            "solcast_run_issued_too_early",
        ),
        ({"peak": "1500001"}, "solcast_peak_ghi_milli_out_of_range"),
        ({"mean": "960000"}, "solcast_mean_above_peak"),
        ({"csi": "12001"}, "solcast_clear_sky_index_out_of_range"),
    ]
    for over, code in cases:
        assert err(seeded, RUN.format(**_run_fields("RUN-01", **over))) == code, over


def test_run_publish_second_person_and_overlap(seeded: Runner) -> None:
    active_station(seeded)
    published_run(seeded)
    add_run(
        seeded,
        "RUN-02",
        issued="2026-06-01T01:00:00Z",
        valid_from="2026-06-01T12:00:00Z",
        valid_to="2026-06-02T00:00:00Z",
    )
    assert err(seeded, "solrun status RUN-02 published --on 2026-06-01") == (
        "segregation_of_duties"
    )
    assert (
        err(
            seeded,
            "solrun status RUN-02 published --on 2026-06-01",
            actor="chief.engineer",
        )
        == "solcast_run_published_overlap"
    )
    # A different model may publish over the same window.
    add_run(seeded, "RUN-03", model="SOLAR-ML")
    ok(seeded, "solrun status RUN-03 published --on 2026-06-01", actor="chief.engineer")
    # Superseding the first issue frees the model window.
    ok(seeded, "solrun status RUN-01 superseded --on 2026-06-01")
    published = ok(
        seeded,
        "solrun status RUN-02 published --on 2026-06-01",
        actor="chief.engineer",
    )["solcast_run"]
    assert published["status"] == "published"
    assert published["published_by"] == "chief.engineer"


def test_run_void_clears_publication(seeded: Runner) -> None:
    active_station(seeded)
    published_run(seeded)
    voided = ok(seeded, "solrun status RUN-01 void --on 2026-06-02")["solcast_run"]
    assert voided["status"] == "void"
    assert voided["published_by"] is None
    assert err(seeded, "solrun status RUN-01 published --on 2026-06-02") == ("bad_transition")
