"""Floating reservoirs, arrays, moorings, inverters and levels."""

from __future__ import annotations

from tests.conftest import (
    Runner,
    err,
    err_status,
    fpv_active_array,
    fpv_active_reservoir,
    fpv_add_array,
    fpv_add_mooring,
    fpv_add_reservoir,
    ok,
)


def test_reservoir_lifecycle_and_validation(seeded: Runner) -> None:
    reservoir = fpv_active_reservoir(seeded)
    assert reservoir["commissioned_on"] == "2026-01-01"
    assert reservoir["coverage_limit_m2"] == 40_000
    assert reservoir["coverage_bp"] == 0
    assert reservoir["level_within_band"] is None
    # Inverted level band and a band wider than the depth are refused.
    assert (
        err(
            seeded,
            "fpvreservoir add RES-02 --site SITE-01 --name Bad --kind lake"
            " --surface-area-m2 1000 --max-coverage-percent 40"
            " --min-level-m 14 --max-level-m 10 --max-depth-m 20",
        )
        == "level_band_inverted"
    )
    assert (
        err(
            seeded,
            "fpvreservoir add RES-02 --site SITE-01 --name Deep --kind lake"
            " --surface-area-m2 1000 --max-coverage-percent 40"
            " --min-level-m 0 --max-level-m 25 --max-depth-m 20",
        )
        == "level_band_exceeds_depth"
    )
    assert err_status(seeded, "fpvreservoir status RES-01 draft")[1] == "bad_transition"
    assert err_status(seeded, "fpvreservoir show RES-99")[0] == 1
    listed = ok(seeded, "fpvreservoir list --status active")["fpv_reservoirs"]
    assert [r["code"] for r in listed] == ["RES-01"]
    status, _, text = seeded("fpvreservoir", "list", as_json=False)
    assert status == 0 and "RES-01" in text


def test_array_coverage_cap_and_mooring_activation(seeded: Runner) -> None:
    fpv_add_reservoir(seeded)
    array = fpv_add_array(seeded)
    assert array["rated_power_w"] == 500_000
    assert array["coverage_bp"] == 800
    # 8000 m2 live plus 33000 m2 would pass the 40000 m2 cap.
    assert (
        err(
            seeded,
            "fpvarray add ARR-02 --reservoir RES-01 --name Wide"
            " --module-count 1000 --module-rated-w 500 --float-count 500"
            " --footprint-m2 33000 --tilt-deg 5 --azimuth-deg 180",
        )
        == "coverage_exceeds_cap"
    )
    # Arrays activate only on an active reservoir, held by a mooring.
    assert err_status(seeded, "fpvarray status ARR-01 active")[1] == "reservoir_not_active"
    ok(seeded, "fpvreservoir status RES-01 active --on 2026-01-01")
    assert err_status(seeded, "fpvarray status ARR-01 active")[1] == "array_no_active_mooring"
    fpv_add_mooring(seeded)
    ok(seeded, "fpvmooring status MOOR-01 active")
    active = ok(seeded, "fpvarray status ARR-01 active")["fpv_array"]
    assert active["active_moorings"] == 1
    assert active["mooring_rated_load_milli_kn"] == 50_000
    reservoir = ok(seeded, "fpvreservoir show RES-01")["fpv_reservoir"]
    assert reservoir["footprint_m2"] == 8000
    assert reservoir["coverage_headroom_m2"] == 32_000
    assert reservoir["rated_power_w"] == 500_000
    # Retirement is refused while the array is live.
    assert err_status(seeded, "fpvreservoir status RES-01 retired")[1] == (
        "reservoir_arrays_live"
    )


def test_mooring_line_and_inverter_bounds(seeded: Runner) -> None:
    fpv_active_array(seeded)
    # An anchor line shorter than the 20 m maximum depth cannot hold.
    assert (
        err(
            seeded,
            "fpvmooring add MOOR-02 --array ARR-01 --kind anchor_line"
            " --anchor-type screw --rated-load-kn 40 --line-length-m 15",
        )
        == "mooring_line_too_short"
    )
    # A shore line is exempt from the depth rule.
    shore = ok(
        seeded,
        "fpvmooring add MOOR-02 --array ARR-01 --kind shore_line"
        " --anchor-type shore --rated-load-kn 40 --line-length-m 15",
    )["fpv_mooring"]
    assert shore["latest_result"] is None
    inverter = ok(
        seeded,
        "fpvinverter add INV-01 --array ARR-01 --name FloatInv"
        " --rated-power-kw 400 --max-dc-voltage-v 1500"
        " --efficiency-percent 98 --platform central_float",
    )["fpv_inverter"]
    assert inverter["share_bp"] == 8000
    ok(seeded, "fpvinverter status INV-01 active")
    array = ok(seeded, "fpvarray show ARR-01")["fpv_array"]
    assert array["inverter_cover_bp"] == 8000
    # Total inverter capacity may not exceed the 500 kW DC rating.
    assert (
        err(
            seeded,
            "fpvinverter add INV-02 --array ARR-01 --name Extra"
            " --rated-power-kw 200 --max-dc-voltage-v 1500"
            " --efficiency-percent 98 --platform string_float",
        )
        == "inverter_capacity_exceeds_array"
    )
    assert (
        err(
            seeded,
            "fpvarray add ARR-09 --reservoir RES-01 --name Tilted"
            " --module-count 10 --module-rated-w 500 --float-count 5"
            " --footprint-m2 100 --tilt-deg 90 --azimuth-deg 180",
        )
        == "tilt_out_of_range"
    )


def test_water_levels_flagged_and_verified(seeded: Runner) -> None:
    fpv_active_reservoir(seeded)
    level = ok(
        seeded,
        "fpvlevel add LVL-01 --reservoir RES-01 --recorded-on 2026-01-10"
        " --level-m 12.5 --temperature-c 18",
    )["fpv_water_level"]
    assert level["within_band"] is True
    assert level["change_milli_m"] is None
    # One live record per reservoir per day.
    assert (
        err(
            seeded,
            "fpvlevel add LVL-02 --reservoir RES-01 --recorded-on 2026-01-10"
            " --level-m 12 --temperature-c 18",
        )
        == "level_exists"
    )
    # Verification is second-person.
    assert err(seeded, "fpvlevel status LVL-01 verified --on 2026-01-11") == (
        "segregation_of_duties"
    )
    ok(seeded, "fpvlevel status LVL-01 verified --on 2026-01-11", actor="qa.lead")
    # Above the 14 m band top: flagged as evidence, never refused.
    high = ok(
        seeded,
        "fpvlevel add LVL-02 --reservoir RES-01 --recorded-on 2026-01-12"
        " --level-m 15 --temperature-c 17",
    )["fpv_water_level"]
    assert high["within_band"] is False
    assert high["above_band_milli_m"] == 1000
    assert high["change_milli_m"] == 2500
    ok(seeded, "fpvlevel status LVL-02 verified --on 2026-01-13", actor="qa.lead")
    reservoir = ok(seeded, "fpvreservoir show RES-01")["fpv_reservoir"]
    assert reservoir["latest_level_milli_m"] == 15_000
    assert reservoir["level_within_band"] is False
    # The reservoir report exits 1 on the out-of-band level.
    status, payload, _ = seeded("fpvreservoir", "report", "--as-of", "2026-01-14")
    assert status == 1
    assert payload["fpv_reservoir_report"]["level_out_of_band_count"] == 1  # type: ignore[index]
