"""Desalination plants, trains, membranes, cleanings, intake/outfall."""

from __future__ import annotations

from tests.conftest import (
    Runner,
    des_active_plant,
    des_active_train,
    des_add_outfall,
    des_add_plant,
    des_add_train,
    err,
    err_status,
    ok,
)

MEMBRANE = (
    "desmembrane add MEM-01 --train TR-01 --kind spiral_wound"
    " --element-count 240 --area-m2 9600 --installed-on 2026-01-01"
    " --design-life-months 60 --max-pressure-bar 70"
)


def test_plant_lifecycle_and_validation(seeded: Runner) -> None:
    plant = des_active_plant(seeded)
    assert plant["commissioned_on"] == "2026-01-01"
    assert plant["train_cover_bp"] == 0
    assert plant["storage_fill_bp"] is None
    # Feed source must suit the technology; recovery is capped at 95%.
    bad = (
        "desplant add DES-02 --site SITE-01 --name Bad --kind seawater_ro"
        " --feed-source borehole --design-capacity-m3-day 1000"
        " --recovery-target-percent 45 --sec-target-kwh-m3 3"
        " --max-brine-salinity-mg-l 70000"
    )
    assert err(seeded, bad) == "feed_kind_mismatch"
    assert err(seeded, bad.replace("borehole", "sea").replace("45", "99")) == (
        "recovery_target_out_of_range"
    )
    assert err_status(seeded, "desplant status DES-01 draft")[1] == "bad_transition"
    assert err_status(seeded, "desplant show DES-99")[0] == 1
    listed = ok(seeded, "desplant list --status active")["des_plants"]
    assert [r["code"] for r in listed] == ["DES-01"]
    status, _, text = seeded("desplant", "list", as_json=False)
    assert status == 0 and "DES-01" in text


def test_train_capacity_and_activation(seeded: Runner) -> None:
    des_add_plant(seeded)
    des_add_train(seeded)
    # Live train capacity may not pass the 10000 m3/day design.
    over = (
        "destrain add TR-02 --plant DES-01 --name Wide --kind ro"
        " --capacity-m3-day 5000 --vessel-count 10 --max-pressure-bar 80"
    )
    assert err(seeded, over) == "train_capacity_exceeds_plant"
    # Trains activate only on an active plant.
    assert err_status(seeded, "destrain status TR-01 active")[1] == ("plant_not_active")
    ok(seeded, "desplant status DES-01 active --on 2026-01-01")
    train = ok(seeded, "destrain status TR-01 active")["des_train"]
    assert train["active_membranes"] == 0
    plant = ok(seeded, "desplant show DES-01")["des_plant"]
    assert plant["train_capacity_m3_day"] == 6000
    assert plant["train_cover_bp"] == 6000
    # Retirement is refused while the train is live.
    assert err_status(seeded, "desplant status DES-01 retired")[1] == ("plant_gear_live")


def test_membrane_bounds_and_cleaning(seeded: Runner) -> None:
    des_active_train(seeded)
    # Membrane pressure rating may not exceed the train's 80 bar.
    assert err(seeded, MEMBRANE.replace("bar 70", "bar 83")) == ("membrane_pressure_exceeds_train")
    membrane = ok(seeded, MEMBRANE)["des_membrane"]
    assert membrane["replace_by"] == "2031-01-01"
    assert membrane["area_per_element_milli_m2"] == 40_000
    assert membrane["latest_flux_recovery_bp"] is None
    ok(seeded, "desmembrane status MEM-01 active")
    # CIP needs its chemical named; backwash takes none.
    clean = "desclean add CLN-01 --membrane MEM-01 --kind cip" " --planned-on 2026-02-01"
    assert err(seeded, clean) == "chemical_required"
    ok(seeded, clean + " --chemical CitricAcid")
    ok(seeded, "desclean status CLN-01 in_progress")
    # Completion is second-person and needs measured flux recovery.
    done = "desclean status CLN-01 completed --on 2026-02-02"
    assert err_status(seeded, done + " --flux-recovery-percent 92")[1] == ("segregation_of_duties")
    assert err(seeded, done, actor="qa.lead") == "flux_recovery_required"
    cleaned = ok(seeded, done + " --flux-recovery-percent 92", actor="qa.lead")["des_cleaning"]
    assert cleaned["flux_recovery_bp"] == 9200
    membrane = ok(seeded, "desmembrane show MEM-01")["des_membrane"]
    assert membrane["completed_cleanings"] == 1
    assert membrane["latest_flux_recovery_bp"] == 9200
    train = ok(seeded, "destrain show TR-01")["des_train"]
    assert train["active_membrane_area_milli_m2"] == 9_600_000


def test_intake_outfall_bounds(seeded: Runner) -> None:
    des_active_plant(seeded)
    intake = (
        "desintake add INT-01 --plant DES-01 --name IntakeOne"
        " --kind open_ocean --max-flow-m3-day 25000 --screen-mm 3"
        " --depth-m 12"
    )
    ok(seeded, intake)
    ok(seeded, "desintake status INT-01 active")
    # A second intake past four times design capacity is refused.
    assert (
        err(
            seeded,
            intake.replace("INT-01", "INT-02").replace("25000", "20000"),
        )
        == "intake_flow_exceeds_plant"
    )
    # Diffusers need ports; other outfalls may not carry them.
    outfall = (
        "desoutfall add OUT-01 --plant DES-01 --name OutfallOne"
        " --kind diffuser --max-brine-m3-day 15000"
        " --diffuser-ports 0 --min-dilution 10"
    )
    assert err(seeded, outfall) == "diffuser_ports_required"
    des_add_outfall(seeded)
    ok(seeded, "desoutfall status OUT-01 active")
    plant = ok(seeded, "desplant show DES-01")["des_plant"]
    assert plant["active_intake_flow_m3_day"] == 25000
    assert plant["active_outfall_capacity_m3_day"] == 15000
    listed = ok(seeded, "desoutfall list --plant DES-01")["des_outfalls"]
    assert [r["code"] for r in listed] == ["OUT-01"]
