"""Agrivoltaics: dual-use plots, crop cycles, light and soil."""

from __future__ import annotations

from tests.conftest import Runner, entity_factory, err, err_status, ok

add_parcel = entity_factory(
    ("parcel", "add"),
    {
        "--site": "SITE-01",
        "--area-ha": "12.5",
        "--use": "array",
        "--land-grade": "3b",
        "--acquired-on": "2025-01-15",
    },
    "parcel",
    "PAR-01",
)
add_plot = entity_factory(
    ("dualplot", "add"),
    {
        "--parcel": "PAR-01",
        "--kind": "mixed",
        "--area-ha": "8",
        "--array-coverage-percent": "40",
        "--panel-height-m": "2.5",
        "--min-light-percent": "60",
        "--target-moisture-percent": "30",
        "--min-yield-ratio-percent": "80",
        "--landowner": "FarmerJoe",
        "--revenue-share-percent": "10",
        "--asset": "PV-01",
    },
    "dual_use_plot",
    "PLOT-01",
)
add_cycle = entity_factory(
    ("cropcycle", "add"),
    {
        "--plot": "PLOT-01",
        "--crop": "wheat",
        "--season-year": "2026",
        "--sown-on": "2026-03-01",
        "--expected-harvest-on": "2026-08-01",
        "--reference-yield-t-ha": "8",
    },
    "crop_cycle",
    "CYC-01",
)
add_light = entity_factory(
    ("lightsched", "add"),
    {
        "--plot": "PLOT-01",
        "--starts-on": "2026-03-01",
        "--ends-on": "2026-09-01",
        "--tracker-mode": "single_axis",
        "--shade-percent": "30",
        "--light-share-percent": "65",
    },
    "light_schedule",
    "LS-01",
)
add_soil = entity_factory(
    ("soilrec", "add"),
    {
        "--plot": "PLOT-01",
        "--recorded-on": "2026-05-01",
        "--moisture-percent": "35",
        "--irrigation-mm": "12.5",
        "--rainfall-mm": "3",
        "--soil-temp-c": "18.5",
        "--method": "probe",
    },
    "soil_record",
    "SOIL-01",
)


def active_plot(seeded: Runner) -> dict:  # type: ignore[type-arg]
    add_parcel(seeded)
    plot = add_plot(seeded)
    assert plot["status"] == "draft" and plot["area_share_bp"] == 6400
    return ok(seeded, "dualplot status PLOT-01 active")["dual_use_plot"]


def test_plot_lifecycle_and_rollups(seeded: Runner) -> None:
    plot = active_plot(seeded)
    assert plot["status"] == "active"
    assert plot["asset"] == "PV-01" and plot["landowner"] == "FarmerJoe"
    assert plot["live_cycles"] == 0 and plot["landowner_outstanding_cents"] == 0
    listed = ok(seeded, "dualplot list --site SITE-01 --kind mixed")
    assert listed["count"] == 1
    assert ok(seeded, "dualplot list --status draft")["count"] == 0
    shown = ok(seeded, "dualplot show PLOT-01")["dual_use_plot"]
    assert shown["revenue_share_percent"] == "10.00%"
    # Suspend and reactivate; retirement is terminal.
    assert ok(seeded, "dualplot status PLOT-01 suspended")["dual_use_plot"]["status"] == (
        "suspended"
    )
    assert ok(seeded, "dualplot status PLOT-01 active")["dual_use_plot"]["status"] == "active"
    assert ok(seeded, "dualplot status PLOT-01 retired")["dual_use_plot"]["status"] == "retired"
    status, code = err_status(seeded, "dualplot status PLOT-01 active")
    assert (status, code) == (1, "bad_transition")
    # A retired plot takes no new field activity.
    status, code = err_status(
        seeded,
        "soilrec add SOIL-99 --plot PLOT-01 --recorded-on 2026-05-01"
        " --moisture-percent 35 --irrigation-mm 1 --rainfall-mm 0"
        " --soil-temp-c 18 --method probe",
    )
    assert (status, code) == (1, "plot_retired")


def test_plot_validation_and_area_guards(seeded: Runner) -> None:
    add_parcel(seeded)
    # Area beyond the parcel, fractional milli-hectares, bad percents.
    assert (
        err(
            seeded,
            "dualplot add PLOT-02 --parcel PAR-01 --kind crop --area-ha 20"
            " --array-coverage-percent 40 --panel-height-m 2.5 --min-light-percent 60"
            " --target-moisture-percent 30 --min-yield-ratio-percent 80"
            " --landowner FarmerJoe --revenue-share-percent 10",
        )
        == "plot_exceeds_parcel"
    )
    status, code = err_status(
        seeded,
        "dualplot add PLOT-02 --parcel PAR-01 --kind crop --area-ha 8.0001"
        " --array-coverage-percent 40 --panel-height-m 2.5 --min-light-percent 60"
        " --target-moisture-percent 30 --min-yield-ratio-percent 80"
        " --landowner FarmerJoe --revenue-share-percent 10",
    )
    assert (status, code) == (2, "fractional_unit")
    assert (
        err(
            seeded,
            "dualplot add PLOT-02 --parcel PAR-01 --kind crop --area-ha 8"
            " --array-coverage-percent 140 --panel-height-m 2.5 --min-light-percent 60"
            " --target-moisture-percent 30 --min-yield-ratio-percent 80"
            " --landowner FarmerJoe --revenue-share-percent 10",
        )
        == "percent_out_of_range"
    )
    # Crop plot with no light promise; livestock plot with a yield promise.
    assert (
        err(
            seeded,
            "dualplot add PLOT-02 --parcel PAR-01 --kind crop --area-ha 8"
            " --array-coverage-percent 40 --panel-height-m 2.5 --min-light-percent 0"
            " --target-moisture-percent 30 --min-yield-ratio-percent 80"
            " --landowner FarmerJoe --revenue-share-percent 10",
        )
        == "min_light_required"
    )
    assert err(
        seeded,
        "dualplot add PLOT-02 --parcel PAR-01 --kind livestock --area-ha 8"
        " --array-coverage-percent 40 --panel-height-m 2.5 --min-light-percent 0"
        " --target-moisture-percent 30 --min-yield-ratio-percent 80"
        " --landowner FarmerJoe --revenue-share-percent 10",
    ) == ("yield_promise_on_livestock")
    # Asset guards: battery is not an array; unknown parcel/asset.
    assert err(
        seeded,
        "dualplot add PLOT-02 --parcel PAR-01 --kind crop --area-ha 8"
        " --array-coverage-percent 40 --panel-height-m 2.5 --min-light-percent 60"
        " --target-moisture-percent 30 --min-yield-ratio-percent 80"
        " --landowner FarmerJoe --revenue-share-percent 10 --asset BAT-01",
    ) == ("asset_not_array")
    status, code = err_status(seeded, "dualplot show PLOT-404")
    assert (status, code) == (1, "dual_use_plot_not_found")
    # Two plots may be drafted, but activation keeps the parcel area.
    add_plot(seeded)
    add_plot(seeded, "PLOT-02", **{"--area-ha": "6"})
    ok(seeded, "dualplot status PLOT-01 active")
    status, code = err_status(seeded, "dualplot status PLOT-02 active")
    assert (status, code) == (1, "plot_area_exceeded")
    # Rollback: the failed activation left PLOT-02 a draft.
    assert ok(seeded, "dualplot show PLOT-02")["dual_use_plot"]["status"] == "draft"


def test_crop_cycle_harvest_second_person_and_yield_math(seeded: Runner) -> None:
    active_plot(seeded)
    cycle = add_cycle(seeded)
    assert cycle["status"] == "planned" and cycle["yield_ratio_bp"] is None
    # Overlapping live cycle refused; harvest needs the growing state.
    assert (
        err(
            seeded,
            "cropcycle add CYC-02 --plot PLOT-01 --crop barley"
            " --season-year 2026 --sown-on 2026-04-01"
            " --expected-harvest-on 2026-09-01 --reference-yield-t-ha 6",
        )
        == "cycle_overlap"
    )
    ok(seeded, "cropcycle status CYC-01 sown")
    status, code = err_status(
        seeded, "cropcycle status CYC-01 harvested --actual-yield-t-ha 7.2", actor="agri.lead"
    )
    assert (status, code) == (1, "bad_transition")
    ok(seeded, "cropcycle status CYC-01 growing")
    # Yield is required at harvest and forbidden before it.
    assert err(seeded, "cropcycle status CYC-01 harvested", actor="agri.lead") == (
        "actual_yield_required"
    )
    # Segregation: the recorder cannot record their own harvest.
    status, code = err_status(
        seeded, "cropcycle status CYC-01 harvested" " --on 2026-08-05 --actual-yield-t-ha 7.2"
    )
    assert (status, code) == (1, "segregation_of_duties")
    harvested = ok(
        seeded,
        "cropcycle status CYC-01 harvested --on 2026-08-05 --actual-yield-t-ha 7.2",
        actor="agri.lead",
    )["crop_cycle"]
    assert harvested["yield_ratio_bp"] == 9000
    assert harvested["yield_variance_bp"] == -1000
    assert harvested["meets_min_yield"] is True
    assert harvested["total_yield_milli_t"] == 57_600
    assert harvested["harvested_by"] == "agri.lead"
    # A following season no longer overlaps the harvested cycle.
    add_cycle(
        seeded,
        "CYC-02",
        **{
            "--season-year": "2027",
            "--sown-on": "2027-03-01",
            "--expected-harvest-on": "2027-08-01",
        },
    )
    assert ok(seeded, "cropcycle list --plot PLOT-01")["count"] == 2
    assert ok(seeded, "dualplot show PLOT-01")["dual_use_plot"]["harvested_cycles"] == 1


def test_crop_cycle_validation(seeded: Runner) -> None:
    active_plot(seeded)
    assert err(
        seeded,
        "cropcycle add CYC-02 --plot PLOT-01 --crop wheat"
        " --season-year 2025 --sown-on 2026-03-01"
        " --expected-harvest-on 2026-08-01 --reference-yield-t-ha 8",
    ) == ("season_mismatch")
    assert (
        err(
            seeded,
            "cropcycle add CYC-02 --plot PLOT-01 --crop wheat"
            " --season-year 2026 --sown-on 2026-08-01"
            " --expected-harvest-on 2026-03-01 --reference-yield-t-ha 8",
        )
        == "bad_period"
    )
    assert err(
        seeded,
        "cropcycle add CYC-02 --plot PLOT-01 --crop wheat"
        " --season-year 2026 --sown-on 2026-03-01"
        " --expected-harvest-on 2026-08-01 --reference-yield-t-ha 0",
    ) == ("non_positive_value")
    # Suspended plot takes no new cycles.
    ok(seeded, "dualplot status PLOT-01 suspended")
    status, code = err_status(
        seeded,
        "cropcycle add CYC-02 --plot PLOT-01 --crop wheat --season-year 2026"
        " --sown-on 2026-03-01 --expected-harvest-on 2026-08-01"
        " --reference-yield-t-ha 8",
    )
    assert (status, code) == (1, "plot_not_active")


def test_light_schedule_approval_and_promise(seeded: Runner) -> None:
    active_plot(seeded)
    light = add_light(seeded)
    assert light["meets_min_light"] is True and light["light_margin_bp"] == 500
    # Creator cannot approve; second person can.
    status, code = err_status(seeded, "lightsched status LS-01 active")
    assert (status, code) == (1, "segregation_of_duties")
    approved = ok(seeded, "lightsched status LS-01 active --on 2026-03-02", actor="agri.lead")
    assert approved["light_schedule"]["approved_by"] == "agri.lead"
    # Overlapping active schedule refused at approval.
    add_light(
        seeded,
        "LS-02",
        **{"--starts-on": "2026-06-01", "--ends-on": "2026-12-01"},
    )
    status, code = err_status(seeded, "lightsched status LS-02 active", actor="agri.lead")
    assert (status, code) == (1, "light_overlap")
    # Below-promise schedule drafts but cannot activate.
    add_light(
        seeded,
        "LS-03",
        **{
            "--starts-on": "2027-03-01",
            "--ends-on": "2027-09-01",
            "--shade-percent": "50",
            "--light-share-percent": "50",
        },
    )
    status, code = err_status(seeded, "lightsched status LS-03 active", actor="agri.lead")
    assert (status, code) == (1, "light_below_promise")
    # Supersede the active schedule, then the overlap clears.
    ok(seeded, "lightsched status LS-01 superseded")
    ok(seeded, "lightsched status LS-02 active", actor="agri.lead")
    assert ok(seeded, "lightsched list --status active")["count"] == 1


def test_light_schedule_validation(seeded: Runner) -> None:
    active_plot(seeded)
    # Light claimed beyond the unshaded remainder is refused, not clamped.
    status, code = err_status(
        seeded,
        "lightsched add LS-02 --plot PLOT-01 --starts-on 2026-03-01"
        " --ends-on 2026-09-01 --tracker-mode fixed --shade-percent 30"
        " --light-share-percent 80",
    )
    assert (status, code) == (2, "light_exceeds_unshaded")
    assert (
        err(
            seeded,
            "lightsched add LS-02 --plot PLOT-01 --starts-on 2026-03-01"
            " --ends-on 2026-09-01 --tracker-mode stow --shade-percent 0"
            " --light-share-percent 60",
        )
        == "stow_shade_required"
    )
    assert (
        err(
            seeded,
            "lightsched add LS-02 --plot PLOT-01 --starts-on 2026-09-01"
            " --ends-on 2026-03-01 --tracker-mode fixed --shade-percent 30"
            " --light-share-percent 60",
        )
        == "bad_period"
    )


def test_soil_record_verification_and_duplicates(seeded: Runner) -> None:
    active_plot(seeded)
    soil = add_soil(seeded)
    assert soil["below_target"] is False and soil["water_in_milli_mm"] == 15_500
    # Same plot/date/method duplicates; another method is fine.
    status, code = err_status(
        seeded,
        "soilrec add SOIL-02 --plot PLOT-01 --recorded-on 2026-05-01"
        " --moisture-percent 20 --irrigation-mm 0 --rainfall-mm 0"
        " --soil-temp-c 18 --method probe",
    )
    assert (status, code) == (1, "soil_duplicate")
    dry = add_soil(
        seeded,
        "SOIL-02",
        **{"--method": "manual", "--moisture-percent": "20"},
    )
    assert dry["below_target"] is True and dry["moisture_margin_bp"] == -1000
    # Verification is second-person and cannot predate the record.
    status, code = err_status(seeded, "soilrec status SOIL-01 verified --on 2026-05-02")
    assert (status, code) == (1, "segregation_of_duties")
    assert (
        err(seeded, "soilrec status SOIL-01 verified --on 2026-04-01", actor="agri.lead")
        == "verified_before_recorded"
    )
    verified = ok(seeded, "soilrec status SOIL-01 verified --on 2026-05-02", actor="agri.lead")
    assert verified["soil_record"]["verified_by"] == "agri.lead"
    # Verified records are terminal; voiding a recorded one frees
    # its plot/date/method slot again.
    status, code = err_status(seeded, "soilrec status SOIL-01 void")
    assert (status, code) == (1, "bad_transition")
    ok(seeded, "soilrec status SOIL-02 void")
    add_soil(seeded, "SOIL-03", **{"--method": "manual"})
    assert ok(seeded, "soilrec list --plot PLOT-01")["count"] == 3


def test_soil_validation(seeded: Runner) -> None:
    active_plot(seeded)
    assert (
        err(
            seeded,
            "soilrec add SOIL-02 --plot PLOT-01 --recorded-on 2026-05-01"
            " --moisture-percent 120 --irrigation-mm 0 --rainfall-mm 0"
            " --soil-temp-c 18 --method probe",
        )
        == "percent_out_of_range"
    )
    assert (
        err(
            seeded,
            "soilrec add SOIL-02 --plot PLOT-01 --recorded-on 2026-05-01"
            " --moisture-percent 20 --irrigation-mm -1 --rainfall-mm 0"
            " --soil-temp-c 18 --method probe",
        )
        == "negative_value"
    )
    assert (
        err(
            seeded,
            "soilrec add SOIL-02 --plot PLOT-01 --recorded-on 2026-05-01"
            " --moisture-percent 20 --irrigation-mm 0 --rainfall-mm 0"
            " --soil-temp-c 99 --method probe",
        )
        == "temp_out_of_range"
    )
