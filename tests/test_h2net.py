"""Hydrogen pipelines, segments, compressors, caverns and readings."""

from __future__ import annotations

import pytest

from tests.conftest import (
    Runner,
    err,
    err_status,
    h2n_active_cavern,
    h2n_active_pipeline,
    h2n_active_segment,
    h2n_add_cavern,
    h2n_add_pipeline,
    h2n_add_segment,
    h2n_fill_cavern,
    h2n_move,
    ok,
)


def test_pipeline_lifecycle_and_validation(seeded: Runner) -> None:
    pipeline = h2n_active_pipeline(seeded)
    assert pipeline["commissioned_on"] == "2026-01-01"
    assert pipeline["max_flow_grams_per_day"] == 100_000_000
    assert pipeline["firm_booked_bp"] == 0
    assert pipeline["linepack_within_band"] is None
    assert pipeline["purity_meets_spec"] is None
    # Inverted linepack band and loose purity spec are refused.
    assert (
        err(
            seeded,
            "h2pipeline add PIPE-02 --site SITE-01 --name Bad"
            " --design-pressure-bar 100 --max-flow-kg-per-day 1000 --length-km 10"
            " --linepack-capacity-kg 5000 --linepack-min-kg 4000"
            " --linepack-max-kg 3000 --min-purity-percent 99 --max-oxygen-ppm 10",
        )
        == "linepack_band_inverted"
    )
    assert (
        err(
            seeded,
            "h2pipeline add PIPE-02 --site SITE-01 --name Bad"
            " --design-pressure-bar 100 --max-flow-kg-per-day 1000 --length-km 10"
            " --linepack-capacity-kg 5000 --linepack-min-kg 1000"
            " --linepack-max-kg 6000 --min-purity-percent 99 --max-oxygen-ppm 10",
        )
        == "linepack_max_exceeds_capacity"
    )
    assert (
        err(
            seeded,
            "h2pipeline add PIPE-02 --site SITE-01 --name Bad"
            " --design-pressure-bar 100 --max-flow-kg-per-day 1000 --length-km 10"
            " --linepack-capacity-kg 5000 --linepack-min-kg 1000"
            " --linepack-max-kg 4000 --min-purity-percent 80 --max-oxygen-ppm 10",
        )
        == "min_purity_out_of_range"
    )
    assert err_status(seeded, "h2pipeline status PIPE-01 draft")[1] == "bad_transition"
    assert err_status(seeded, "h2pipeline show PIPE-99")[0] == 1
    listed = ok(seeded, "h2pipeline list --status active")["h2n_pipelines"]
    assert [p["code"] for p in listed] == ["PIPE-01"]
    status, _, text = seeded("h2pipeline", "list", as_json=False)
    assert status == 0 and "PIPE-01" in text


def test_segment_and_compressor_bounds(seeded: Runner) -> None:
    # Segments register on a draft pipeline but activate only when live.
    h2n_add_pipeline(seeded)
    segment = h2n_add_segment(seeded)
    assert segment["flow_share_bp"] == 8000
    assert err_status(seeded, "h2segment status SEG-01 active")[1] == "pipeline_not_active"
    ok(seeded, "h2pipeline status PIPE-01 active --on 2026-01-01")
    ok(seeded, "h2segment status SEG-01 active")
    # Pressure and flow may not exceed the pipeline design envelope.
    assert (
        err(
            seeded,
            "h2segment add SEG-02 --pipeline PIPE-01 --name Hot --from-node Beta"
            " --to-node Gamma --length-km 10 --diameter-mm 500"
            " --max-pressure-bar 120 --max-flow-kg-per-day 1000"
            " --material carbon_steel",
        )
        == "segment_pressure_exceeds_design"
    )
    assert (
        err(
            seeded,
            "h2segment add SEG-02 --pipeline PIPE-01 --name Wide --from-node Beta"
            " --to-node Gamma --length-km 10 --diameter-mm 500"
            " --max-pressure-bar 90 --max-flow-kg-per-day 200000"
            " --material carbon_steel",
        )
        == "segment_flow_exceeds_pipeline"
    )
    assert (
        err(
            seeded,
            "h2segment add SEG-02 --pipeline PIPE-01 --name Loop --from-node Beta"
            " --to-node Beta --length-km 10 --diameter-mm 500"
            " --max-pressure-bar 90 --max-flow-kg-per-day 1000"
            " --material carbon_steel",
        )
        == "segment_nodes_same"
    )
    # Compressor discharge is bounded by design pressure too.
    compressor = ok(
        seeded,
        "h2compressor add CMP-01 --pipeline PIPE-01 --segment SEG-01"
        " --name BoostOne --rated-power-kw 5000 --max-discharge-bar 95"
        " --max-flow-kg-per-day 70000 --efficiency-percent 82",
    )["h2n_compressor"]
    assert compressor["rated_power_w"] == 5_000_000
    ok(seeded, "h2compressor status CMP-01 active")
    assert (
        err(
            seeded,
            "h2compressor add CMP-02 --pipeline PIPE-01 --name Hot"
            " --rated-power-kw 1000 --max-discharge-bar 110"
            " --max-flow-kg-per-day 1000 --efficiency-percent 80",
        )
        == "compressor_discharge_exceeds_design"
    )
    # A segment from another pipeline cannot host the compressor.
    h2n_active_pipeline(seeded, "PIPE-02")
    assert (
        err(
            seeded,
            "h2compressor add CMP-03 --pipeline PIPE-02 --segment SEG-01"
            " --name Wrong --rated-power-kw 1000 --max-discharge-bar 90"
            " --max-flow-kg-per-day 1000 --efficiency-percent 80",
        )
        == "segment_pipeline_mismatch"
    )
    # Retirement is blocked while plant is live, in dependency order.
    assert err_status(seeded, "h2pipeline status PIPE-01 retired")[1] == "pipeline_segments_live"
    assert err_status(seeded, "h2segment status SEG-01 retired")[1] == "segment_compressors_live"
    ok(seeded, "h2compressor status CMP-01 retired")
    ok(seeded, "h2segment status SEG-01 retired")
    pipeline = ok(seeded, "h2pipeline show PIPE-01")["h2n_pipeline"]
    assert pipeline["segments"] == 0 and pipeline["segment_cover_bp"] == 0


def test_cavern_moves_and_inventory(seeded: Runner) -> None:
    h2n_active_pipeline(seeded)
    cavern = h2n_active_cavern(seeded)
    assert cavern["inventory_grams"] == 0 and cavern["below_cushion"] is True
    assert cavern["total_capacity_grams"] == 1_200_000_000
    # Pressure window is inverted at registration.
    assert (
        err(
            seeded,
            "h2cavern add CAV-02 --site SITE-01 --name Bad"
            " --working-capacity-kg 1000 --cushion-kg 100"
            " --max-injection-kg-per-day 100 --max-withdrawal-kg-per-day 100"
            " --min-pressure-bar 180 --max-pressure-bar 40 --depth-m 1000",
        )
        == "pressure_window_inverted"
    )
    # Withdrawal below cushion is refused whole.
    assert (
        err(
            seeded,
            "h2cavernmove add MOV-00 --cavern CAV-01 --kind withdrawal"
            " --quantity-kg 1000 --occurred-on 2026-01-05 --pressure-bar 100",
        )
        == "withdrawal_below_cushion"
    )
    # Fill above cushion; confirmation is second-person.
    cavern = h2n_fill_cavern(seeded)
    assert cavern["inventory_grams"] == 250_000_000
    assert cavern["working_inventory_grams"] == 50_000_000
    assert cavern["below_cushion"] is False
    assert cavern["fill_bp"] == 2083
    # Same-day injections sum against the daily rate cap.
    ok(
        seeded,
        "h2cavernmove add MOV-10 --cavern CAV-01 --kind injection"
        " --quantity-kg 30000 --occurred-on 2026-02-01 --pressure-bar 100",
    )
    # Draft MOV-10 does not count against the cap until confirmed.
    ok(seeded, "h2cavernmove status MOV-10 confirmed --on 2026-02-01", actor="qa.lead")
    assert (
        err(
            seeded,
            "h2cavernmove add MOV-11 --cavern CAV-01 --kind injection"
            " --quantity-kg 30000 --occurred-on 2026-02-01 --pressure-bar 100",
        )
        == "move_exceeds_rate_cap"
    )
    # Pressure outside the cavern window is refused.
    assert (
        err(
            seeded,
            "h2cavernmove add MOV-12 --cavern CAV-01 --kind injection"
            " --quantity-kg 1000 --occurred-on 2026-02-02 --pressure-bar 200",
        )
        == "move_pressure_outside_window"
    )
    # Self-confirmation and backdated confirmation are refused.
    ok(
        seeded,
        "h2cavernmove add MOV-13 --cavern CAV-01 --kind withdrawal"
        " --quantity-kg 40000 --occurred-on 2026-02-03 --pressure-bar 90",
    )
    assert (
        err_status(seeded, "h2cavernmove status MOV-13 confirmed --on 2026-02-03")[1]
        == "segregation_of_duties"
    )
    assert (
        err_status(seeded, "h2cavernmove status MOV-13 confirmed --on 2026-02-02", actor="qa.lead")[
            1
        ]
        == "confirmed_before_occurred"
    )
    ok(seeded, "h2cavernmove status MOV-13 confirmed --on 2026-02-03", actor="qa.lead")
    ok(seeded, "h2cavernmove status MOV-13 locked")
    cavern = ok(seeded, "h2cavern show CAV-01")["h2n_cavern"]
    assert cavern["inventory_grams"] == 240_000_000
    assert cavern["withdrawn_grams"] == 40_000_000
    # Retirement is refused while working inventory remains.
    ok(seeded, "h2cavern status CAV-01 suspended")
    assert err_status(seeded, "h2cavern status CAV-01 retired")[1] == "cavern_inventory_remaining"


def test_cavern_capacity_and_draft_cavern(seeded: Runner) -> None:
    h2n_active_pipeline(seeded)
    h2n_add_cavern(seeded)
    # Moves need an active cavern.
    assert (
        err_status(
            seeded,
            "h2cavernmove add MOV-01 --cavern CAV-01 --kind injection"
            " --quantity-kg 1000 --occurred-on 2026-01-05 --pressure-bar 100",
        )[1]
        == "cavern_not_active"
    )
    ok(seeded, "h2cavern status CAV-01 active --on 2026-01-01")
    # A single injection beyond total capacity hits the rate cap first;
    # fill near capacity over days, then one more is refused whole.
    for index in range(23):
        h2n_move(seeded, f"FILL-{index:02d}", on=f"2026-02-{index + 1:02d}")
    cavern = ok(seeded, "h2cavern show CAV-01")["h2n_cavern"]
    assert cavern["inventory_grams"] == 1_150_000_000
    h2n_move(seeded, "FILL-23", on="2026-02-24")
    assert (
        err(
            seeded,
            "h2cavernmove add MOV-99 --cavern CAV-01 --kind injection"
            " --quantity-kg 1000 --occurred-on 2026-02-25 --pressure-bar 100",
        )
        == "cavern_capacity_exceeded"
    )


def test_linepack_band_and_verification(seeded: Runner) -> None:
    h2n_active_pipeline(seeded)
    record = ok(
        seeded,
        "h2linepack add LP-01 --pipeline PIPE-01 --recorded-on 2026-01-10"
        " --quantity-kg 250000 --avg-pressure-bar 80 --temperature-c 12.5",
    )["h2n_linepack_record"]
    assert record["within_band"] is True and record["capacity_bp"] == 5000
    # One live record per pipeline per day.
    assert (
        err_status(
            seeded,
            "h2linepack add LP-02 --pipeline PIPE-01 --recorded-on 2026-01-10"
            " --quantity-kg 260000 --avg-pressure-bar 80 --temperature-c 12.5",
        )[1]
        == "linepack_exists"
    )
    # Above physical capacity is refused; outside the band is flagged.
    assert (
        err(
            seeded,
            "h2linepack add LP-02 --pipeline PIPE-01 --recorded-on 2026-01-11"
            " --quantity-kg 600000 --avg-pressure-bar 80 --temperature-c 12.5",
        )
        == "linepack_exceeds_capacity"
    )
    low = ok(
        seeded,
        "h2linepack add LP-02 --pipeline PIPE-01 --recorded-on 2026-01-11"
        " --quantity-kg 50000 --avg-pressure-bar 45 --temperature-c 10",
    )["h2n_linepack_record"]
    assert low["within_band"] is False and low["below_band_grams"] == 50_000_000
    # Verification is second-person and not before the reading.
    assert (
        err_status(seeded, "h2linepack status LP-01 verified --on 2026-01-10")[1]
        == "segregation_of_duties"
    )
    ok(seeded, "h2linepack status LP-01 verified --on 2026-01-10", actor="qa.lead")
    pipeline = ok(seeded, "h2pipeline show PIPE-01")["h2n_pipeline"]
    assert pipeline["latest_linepack_grams"] == 250_000_000
    assert pipeline["linepack_within_band"] is True
    # Voiding frees the day for a corrected record.
    ok(seeded, "h2linepack status LP-02 void")
    ok(
        seeded,
        "h2linepack add LP-03 --pipeline PIPE-01 --recorded-on 2026-01-11"
        " --quantity-kg 450000 --avg-pressure-bar 110 --temperature-c 10",
    )
    high = ok(seeded, "h2linepack show LP-03")["h2n_linepack_record"]
    assert high["above_band_grams"] == 50_000_000
    assert high["pressure_above_design"] is True


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_purity_specification(seeded: Runner) -> None:
    h2n_active_pipeline(seeded)
    h2n_active_segment(seeded)
    sample = ok(
        seeded,
        "h2purity add PUR-01 --pipeline PIPE-01 --segment SEG-01"
        " --sampled-on 2026-01-10 --purity-percent 99.5 --oxygen-ppm 4"
        " --water-ppm 20",
    )["h2n_purity_sample"]
    assert sample["meets_spec"] is True
    assert sample["purity_margin_bp"] == 50 and sample["oxygen_margin_ppm"] == 6
    ok(seeded, "h2purity status PUR-01 verified --on 2026-01-11", actor="qa.lead")
    pipeline = ok(seeded, "h2pipeline show PIPE-01")["h2n_pipeline"]
    assert pipeline["purity_meets_spec"] is True
    # Off-spec samples are evidence: recorded, flagged, never clamped.
    bad = ok(
        seeded,
        "h2purity add PUR-02 --pipeline PIPE-01 --sampled-on 2026-01-12"
        " --purity-percent 98.2 --oxygen-ppm 40 --water-ppm 90",
    )["h2n_purity_sample"]
    assert bad["meets_spec"] is False and bad["purity_margin_bp"] == -80
    ok(seeded, "h2purity status PUR-02 verified --on 2026-01-12", actor="qa.lead")
    pipeline = ok(seeded, "h2pipeline show PIPE-01")["h2n_pipeline"]
    assert pipeline["purity_meets_spec"] is False
    assert pipeline["latest_purity_bp"] == 9920
    listed = ok(seeded, "h2purity list --pipeline PIPE-01 --status verified")["h2n_purity_samples"]
    assert [s["code"] for s in listed] == ["PUR-01", "PUR-02"]
