"""PV production lines, stations, batches, flash tests and defects."""

from __future__ import annotations

from tests.conftest import (
    Runner,
    err,
    err_status,
    ok,
    pvm_active_line,
    pvm_active_station,
    pvm_add_batch,
    pvm_add_flash,
    pvm_add_line,
    pvm_add_station,
    pvm_completed_batch,
    pvm_producing_batch,
)


def test_line_and_station_lifecycle(seeded: Runner) -> None:
    line = pvm_active_line(seeded)
    assert line["opened_on"] == "2026-01-01" and line["yield_bp"] is None
    assert (
        err(
            seeded,
            "pvline add LINE-01 --site SITE-01 --name Again"
            " --technology hjt --capacity-modules-per-day 10"
            " --target-yield-percent 90",
        )
        == "duplicate_code"
    )
    assert (
        err_status(
            seeded,
            "pvline add LINE-02 --site SITE-99 --name X"
            " --technology hjt --capacity-modules-per-day 10"
            " --target-yield-percent 90",
        )[1]
        == "site_not_found"
    )
    assert err_status(seeded, "pvline status LINE-01 draft")[1] == "bad_transition"
    station = pvm_active_station(seeded)
    assert station["daily_capacity"] == 960 and station["status"] == "active"
    # Sequence is unique among live stations; throughput capped by line.
    assert err(
        seeded,
        "pvstation add ST-02 --line LINE-01 --name Other"
        " --kind stringer --sequence 7 --throughput-per-hour 10",
    ) == ("station_sequence_duplicate")
    assert (
        err_status(
            seeded,
            "pvstation add ST-02 --line LINE-01 --name Big"
            " --kind stringer --sequence 2"
            " --throughput-per-hour 100",
        )[1]
        == "station_over_capacity"
    )
    # Retiring frees the sequence for a replacement station.
    ok(seeded, "pvstation status ST-FLASH maintenance")
    ok(seeded, "pvstation status ST-FLASH retired")
    replacement = pvm_add_station(seeded, "ST-FLASH2")
    assert replacement["sequence"] == 7
    listed = ok(seeded, "pvstation list --line LINE-01 --kind flash_test")
    assert listed["count"] == 2
    assert ok(seeded, "pvline list --site SITE-01 --status active")["count"] == 1


def test_batch_flash_and_completion(seeded: Runner) -> None:
    pvm_active_line(seeded)
    pvm_active_station(seeded)
    batch = pvm_producing_batch(seeded)
    assert batch["started_on"] == "2026-01-05" and batch["nameplate_w"] == 55000
    # Flash arithmetic is exact: sample split and power range checked.
    assert err_status(
        seeded,
        "pvflash add FLASH-09 --batch BATCH-01"
        " --station ST-FLASH --tested-on 2026-01-10"
        " --sample-modules 10 --passed-modules 9"
        " --failed-modules 0 --mean-power-w 552"
        " --min-power-w 545 --max-power-w 560",
    )[1] == ("flash_sample_mismatch")
    assert err_status(
        seeded,
        "pvflash add FLASH-09 --batch BATCH-01"
        " --station ST-FLASH --tested-on 2026-01-10"
        " --sample-modules 10 --passed-modules 10"
        " --failed-modules 0 --mean-power-w 570"
        " --min-power-w 545 --max-power-w 560",
    )[1] == ("flash_power_out_of_range")
    # Completion needs verified coverage of the whole plan.
    assert err(seeded, "pvbatch status BATCH-01 completed --on 2026-01-15") == (
        "batch_not_fully_tested"
    )
    flash = pvm_add_flash(seeded)
    assert flash["pass_bp"] == 9900 and flash["below_nameplate"] is False
    assert err(seeded, "pvbatch status BATCH-01 completed --on 2026-01-15") == (
        "batch_not_fully_tested"
    )
    # Verification is second-person and not before the test date.
    assert err_status(seeded, "pvflash status FLASH-01 verified")[1] == ("segregation_of_duties")
    assert (
        err_status(seeded, "pvflash status FLASH-01 verified --on 2026-01-09", actor="qa.lead")[1]
        == "verified_before_tested"
    )
    verified = ok(seeded, "pvflash status FLASH-01 verified --on 2026-01-11", actor="qa.lead")[
        "pvm_flash_test"
    ]
    assert verified["verified_by"] == "qa.lead"
    # No further sampling beyond the plan once fully tested.
    assert err(
        seeded,
        "pvflash add FLASH-02 --batch BATCH-01"
        " --station ST-FLASH --tested-on 2026-01-12"
        " --sample-modules 1 --passed-modules 1 --failed-modules 0"
        " --mean-power-w 552 --min-power-w 545 --max-power-w 560",
    ) == ("flash_over_plan")
    completed = ok(seeded, "pvbatch status BATCH-01 completed --on 2026-01-15")["pvm_batch"]
    assert completed["yield_bp"] == 9900 and completed["available_modules"] == 99
    line = ok(seeded, "pvline show LINE-01")["pvm_line"]
    assert line["yield_bp"] == 9900 and line["yield_below_target"] is False


def test_defects_qc_hold_rework_and_scrap(seeded: Runner) -> None:
    pvm_active_line(seeded)
    pvm_active_station(seeded)
    pvm_producing_batch(seeded)
    # A critical defect forces the running batch onto QC hold.
    defect = ok(
        seeded,
        "pvdefect add DEF-01 --batch BATCH-01 --station ST-FLASH"
        " --defect-class microcrack --severity critical --quantity 3"
        " --disposition scrap --detected-on 2026-01-08",
    )["pvm_defect"]
    assert defect["batch_placed_on_qc_hold"] is True
    assert ok(seeded, "pvbatch show BATCH-01")["pvm_batch"]["status"] == "qc_hold"
    # Defect quantity across live defects may not exceed the plan.
    assert (
        err(
            seeded,
            "pvdefect add DEF-02 --batch BATCH-01"
            " --defect-class pid --severity major --quantity 98"
            " --disposition rework --detected-on 2026-01-08",
        )
        == "defect_over_plan"
    )
    rework = ok(
        seeded,
        "pvdefect add DEF-02 --batch BATCH-01"
        " --defect-class solder_joint --severity minor --quantity 5"
        " --disposition rework --detected-on 2026-01-08",
    )["pvm_defect"]
    assert rework["batch_placed_on_qc_hold"] is False
    # Resolution is second-person; scrap/rework totals derive from it.
    assert err_status(seeded, "pvdefect status DEF-01 resolved")[1] == ("segregation_of_duties")
    ok(seeded, "pvdefect status DEF-01 contained")
    ok(seeded, "pvdefect status DEF-01 resolved --on 2026-01-09", actor="qa.lead")
    ok(seeded, "pvdefect status DEF-02 resolved --on 2026-01-09", actor="qa.lead")
    batch = ok(seeded, "pvbatch show BATCH-01")["pvm_batch"]
    assert batch["scrapped_modules"] == 3 and batch["reworked_modules"] == 5
    assert batch["scrap_bp"] == 300 and batch["open_defect_modules"] == 0
    # Station cannot retire with open defects; batch cannot complete
    # while a critical defect is open.
    ok(
        seeded,
        "pvdefect add DEF-03 --batch BATCH-01 --station ST-FLASH"
        " --defect-class hot_spot --severity critical --quantity 1"
        " --disposition scrap --detected-on 2026-01-09",
    )
    assert err(seeded, "pvstation status ST-FLASH retired") == ("station_defects_open")
    pvm_add_flash(seeded)
    ok(seeded, "pvflash status FLASH-01 verified --on 2026-01-11", actor="qa.lead")
    ok(seeded, "pvbatch status BATCH-01 in_production")
    assert err(seeded, "pvbatch status BATCH-01 completed --on 2026-01-15") == (
        "batch_critical_defect_open"
    )
    listed = ok(seeded, "pvdefect list --batch BATCH-01 --severity critical")
    assert listed["count"] == 2


def test_batch_guards(seeded: Runner) -> None:
    # A batch cannot start on a draft line.
    pvm_add_line(seeded)
    pvm_add_batch(seeded)
    assert err(seeded, "pvbatch status BATCH-01 in_production") == "line_not_active"
    ok(seeded, "pvline status LINE-01 active --on 2026-01-01")
    pvm_producing_batch(seeded, "BATCH-02")
    # The line cannot retire under an open batch.
    ok(seeded, "pvline status LINE-01 suspended")
    assert err(seeded, "pvline status LINE-01 retired") == "line_batches_open"
    # Warranty and degradation bounds are validated, never clamped.
    assert err_status(
        seeded,
        "pvbatch add BATCH-09 --line LINE-01 --model X"
        " --module-power-w 550 --planned-modules 10"
        " --warranty-years 41"
        " --degradation-percent-per-year 0.5",
    )[1] == ("warranty_out_of_range")
    assert err_status(
        seeded,
        "pvbatch add BATCH-09 --line LINE-01 --model X"
        " --module-power-w 550 --planned-modules 10"
        " --warranty-years 25"
        " --degradation-percent-per-year 11",
    )[1] == ("degradation_out_of_range")


def test_completed_batch_factory(seeded: Runner) -> None:
    batch = pvm_completed_batch(seeded)
    assert batch["status"] == "completed" and batch["completed_on"] == "2026-01-15"
    assert batch["test_coverage_bp"] == 10000
