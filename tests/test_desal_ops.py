"""Desalination brine, storage, quality, energy, production, offtake."""

from __future__ import annotations

from solvara.schema import SCHEMA_VERSION
from tests.conftest import (
    Runner,
    des_active_plant,
    des_active_train,
    des_add_outfall,
    err,
    err_status,
    ok,
)


def _active_outfall(run: Runner) -> None:
    des_active_plant(run)
    des_add_outfall(run)
    ok(run, "desoutfall status OUT-01 active")


def test_brine_daily_cap_and_salinity_flag(seeded: Runner) -> None:
    _active_outfall(seeded)
    brine = (
        "desbrine add BRN-01 --plant DES-01 --outfall OUT-01"
        " --disposed-on 2026-02-01 --volume-m3 12000"
        " --salinity-mg-l 75000 --temperature-c 28"
    )
    record = ok(seeded, brine)["des_brine"]
    # Past the 70000 mg/l cap is flagged, never clamped.
    assert record["over_salinity_cap"] is True
    assert record["outfall_day_share_bp"] == 8000
    # The day total may not pass the 15000 m3/day outfall rating.
    assert (
        err(seeded, brine.replace("BRN-01", "BRN-02").replace("12000", "4000"))
        == "brine_exceeds_outfall"
    )
    verify = "desbrine status BRN-01 verified --on 2026-02-02"
    assert err_status(seeded, verify)[1] == "segregation_of_duties"
    assert ok(seeded, verify, actor="qa.lead")["des_brine"]["status"] == "verified"


def test_tank_moves_apply_on_confirmation(seeded: Runner) -> None:
    des_active_plant(seeded)
    ok(
        seeded,
        "destank add TNK-01 --plant DES-01 --name ProductTank"
        " --kind product --capacity-m3 20000",
    )
    ok(seeded, "destank status TNK-01 active")
    move = (
        "destankmove add MOV-01 --tank TNK-01 --kind fill"
        " --quantity-m3 5000 --occurred-on 2026-02-01"
    )
    ok(seeded, move)
    # Draft moves do not move the level.
    tank = ok(seeded, "destank show TNK-01")["des_tank"]
    assert tank["level_milli_m3"] == 0 and tank["draft_moves"] == 1
    confirm = "destankmove status MOV-01 confirmed --on 2026-02-01"
    assert err_status(seeded, confirm)[1] == "segregation_of_duties"
    ok(seeded, confirm, actor="qa.lead")
    tank = ok(seeded, "destank show TNK-01")["des_tank"]
    assert tank["level_milli_m3"] == 5_000_000
    assert tank["fill_bp"] == 2500
    # Overfill and underflow are refused whole at confirmation.
    ok(seeded, move.replace("MOV-01", "MOV-02").replace("5000", "16000"))
    assert (
        err_status(
            seeded,
            "destankmove status MOV-02 confirmed --on 2026-02-01",
            actor="qa.lead",
        )[1]
        == "tank_overfill"
    )
    ok(
        seeded,
        move.replace("MOV-01", "MOV-03").replace("fill", "draw").replace("5000", "6000"),
    )
    assert (
        err_status(
            seeded,
            "destankmove status MOV-03 confirmed --on 2026-02-01",
            actor="qa.lead",
        )[1]
        == "tank_underflow"
    )
    # A tank holding water cannot retire.
    assert err_status(seeded, "destank status TNK-01 retired")[1] == ("tank_not_empty")


def test_quality_limits_and_verification(seeded: Runner) -> None:
    des_active_plant(seeded)
    sample = (
        "desquality add QLT-01 --plant DES-01 --point product"
        " --sampled-on 2026-02-01 --tds-mg-l 320 --ph 7.4"
        " --turbidity-ntu 0.3 --chlorine-mg-l 0.5"
    )
    assert ok(seeded, sample)["des_quality"]["within_limits"] is True
    bad = sample.replace("QLT-01", "QLT-02").replace("320", "900")
    assert ok(seeded, bad)["des_quality"]["within_limits"] is False
    feed = sample.replace("QLT-01", "QLT-03").replace("product", "feed").replace("320", "35000")
    assert ok(seeded, feed)["des_quality"]["within_limits"] is None
    ok(seeded, "desquality status QLT-02 verified --on 2026-02-02", actor="qa.lead")
    plant = ok(seeded, "desplant show DES-01")["des_plant"]
    assert plant["quality_failures"] == 1
    status, payload, _ = seeded("desplant", "report")
    assert status == 1
    assert payload["des_plant_report"]["has_plant_concern"] is True  # type: ignore[index]


def test_energy_link_and_production_day(seeded: Runner) -> None:
    des_active_train(seeded)
    link = (
        "deslink add LNK-01 --plant DES-01 --name SolarLink"
        " --source solar_pv --contracted-power-kw 2000"
        " --max-daily-energy-kwh 30000"
    )
    ok(seeded, link)
    # A daily cap past one day at contracted power is refused.
    assert (
        err(
            seeded,
            link.replace("LNK-01", "LNK-02").replace("30000", "60000"),
        )
        == "daily_energy_exceeds_power"
    )
    ok(seeded, "deslink status LNK-01 active")
    prod = (
        "desprod add PRD-01 --plant DES-01 --train TR-01"
        " --energy-link LNK-01 --period-on 2026-02-01 --feed-m3 11000"
        " --permeate-m3 5000 --brine-m3 6000 --energy-kwh 15000"
        " --renewable-kwh 12000"
    )
    record = ok(seeded, prod)["des_production"]
    assert record["recovery_bp"] == 4545
    assert record["sec_milli_kwh_m3"] == 3000
    assert record["sec_over_target"] is False
    assert record["renewable_share_bp"] == 8000
    # One record per train per day; mass balance is enforced.
    assert err(seeded, prod.replace("PRD-01", "PRD-02")) == "production_exists"
    assert (
        err(
            seeded,
            prod.replace("PRD-01", "PRD-02")
            .replace("2026-02-01", "2026-02-02")
            .replace("brine-m3 6000", "brine-m3 7000"),
        )
        == "production_mass_balance"
    )
    confirm = "desprod status PRD-01 confirmed --on 2026-02-02"
    assert err_status(seeded, confirm)[1] == "segregation_of_duties"
    ok(seeded, confirm, actor="qa.lead")
    report = ok(seeded, "desprod report")["des_production_report"]
    assert report["confirmed_count"] == 1
    assert report["permeate_milli_m3"] == 5_000_000
    assert report["recovery_bp"] == 4545
    assert report["has_production_concern"] is False
    link_row = ok(seeded, "deslink show LNK-01")["des_energy_link"]
    assert link_row["confirmed_energy_wh"] == 15_000_000


def test_offtake_deliveries_and_reports(seeded: Runner) -> None:
    des_active_plant(seeded)
    offtake = (
        "desofftake add OFF-01 --plant DES-01 --buyer CityWater"
        " --kind municipal --contracted-m3-day 8000"
        " --price-usd-per-m3 1.20 --starts-on 2026-01-01"
        " --ends-on 2027-01-01"
    )
    contract = ok(seeded, offtake)["des_offtake"]
    assert contract["contract_days"] == 365
    assert contract["contracted_total_milli_m3"] == 2_920_000_000
    # Overlapping contracts for one buyer, and contracting past
    # design capacity in a window, are both refused.
    assert err(seeded, offtake.replace("OFF-01", "OFF-02")) == "offtake_overlap"
    assert (
        err(
            seeded,
            offtake.replace("OFF-01", "OFF-02").replace("CityWater", "MineCo"),
        )
        == "offtake_exceeds_plant"
    )
    ok(seeded, "desofftake status OFF-01 active")
    delivery = (
        "desdelivery add DLV-01 --offtake OFF-01" " --delivered-on 2026-02-01 --volume-m3 5000"
    )
    row = ok(seeded, delivery)["des_delivery"]
    assert row["amount_cents"] == 600_000
    assert (
        err(seeded, delivery.replace("DLV-01", "DLV-02").replace("5000", "4000"))
        == "delivery_exceeds_contracted"
    )
    assert (
        err(
            seeded,
            delivery.replace("DLV-01", "DLV-02").replace("2026-02-01", "2027-02-01"),
        )
        == "delivery_outside_window"
    )
    ok(
        seeded,
        "desdelivery status DLV-01 confirmed --on 2026-02-02",
        actor="qa.lead",
    )
    contract = ok(seeded, "desofftake show OFF-01")["des_offtake"]
    assert contract["delivered_milli_m3"] == 5_000_000
    assert contract["delivered_value_cents"] == 600_000
    report = ok(seeded, "desofftake report")["des_offtake_report"]
    assert report["active_count"] == 1
    assert report["has_offtake_concern"] is False


def test_schema_and_cli_surface(seeded: Runner) -> None:
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    for group in (
        "desplant",
        "destrain",
        "desmembrane",
        "desclean",
        "desintake",
        "desoutfall",
        "desbrine",
        "destank",
        "destankmove",
        "deslink",
        "desprod",
        "desquality",
        "desofftake",
        "desdelivery",
    ):
        status, _, text = seeded(group, "list", as_json=False)
        assert status == 0, group
        assert text.strip(), group
