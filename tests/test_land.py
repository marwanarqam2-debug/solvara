"""Land, biodiversity net gain and community benefit."""

from __future__ import annotations

import json
from pathlib import Path

from solvara.schema import SCHEMA_VERSION
from solvara.tables import TABLE_ORDER
from tests.conftest import (
    Runner,
    add_second_site,
    assert_cli_surface,
    entity_factory,
    err,
    err_status,
    ok,
    report_payload,
)

add_parcel = entity_factory(
    ("parcel", "add"),
    {
        "--site": "SITE-01",
        "--area-ha": "12.5",
        "--use": "habitat",
        "--land-grade": "3b",
        "--acquired-on": "2025-01-15",
    },
    "parcel",
    "PAR-01",
)
add_habitat = entity_factory(
    ("habitat", "add"),
    {
        "--parcel": "PAR-01",
        "--habitat-type": "grassland",
        "--baseline-units": "100",
        "--target-units": "125",
    },
    "habitat",
    "HAB-01",
)
add_survey = entity_factory(
    ("survey", "add"),
    {
        "--parcel": "PAR-01",
        "--survey-on": "2026-06-01",
        "--surveyor": "ecologist",
        "--species-count": "42",
        "--method": "transect",
    },
    "survey",
    "SUR-01",
)
add_work = entity_factory(
    ("landwork", "add"),
    {
        "--parcel": "PAR-01",
        "--work-type": "seeding",
        "--planned-on": "2026-03-01",
        "--contractor": "GreenWorks",
        "--cost": "2500.50",
    },
    "landwork",
    "LW-01",
)
add_fund = entity_factory(
    ("community", "fund-add"),
    {
        "--site": "SITE-01",
        "--annual-amount": "10000",
        "--start-year": "2026",
        "--currency": "GBP",
    },
    "community_fund",
    "FUND-01",
)
add_grant = entity_factory(
    ("community", "grant-add"),
    {
        "--fund": "FUND-01",
        "--beneficiary": "VillageHall",
        "--purpose": "RoofRepair",
        "--amount": "6000",
        "--application-on": "2026-03-01",
    },
    "community_grant",
    "GR-01",
)
add_grazing = entity_factory(
    ("grazing", "add"),
    {
        "--parcel": "PAR-01",
        "--grazier": "FarmerJo",
        "--livestock-type": "sheep",
        "--head-count": "80",
        "--starts-on": "2026-04-01",
        "--ends-on": "2027-04-01",
        "--rent": "1500",
    },
    "grazing",
    "GRZ-01",
)

_LAND_TABLES = {
    "land_parcels",
    "habitat_units",
    "biodiversity_surveys",
    "land_works",
    "community_funds",
    "community_grants",
    "grazing_agreements",
}


def show(run: Runner, text: str, key: str) -> dict:  # type: ignore[type-arg]
    return ok(run, text)[key]


def verified_survey(run: Runner, code: str = "SUR-01", **over: str) -> dict:  # type: ignore[type-arg]
    survey = add_survey(run, code, **over)
    ok(run, f"survey status {code} verified --on 2026-06-05", actor="verifier")
    return survey


def approved_grant(run: Runner, code: str = "GR-01", **over: str) -> dict:  # type: ignore[type-arg]
    grant = add_grant(run, code, **over)
    ok(run, f"community grant-status {code} approved --on 2026-03-10", actor="finance")
    return grant


def active_grazing(run: Runner, code: str = "GRZ-01", **over: str) -> dict:  # type: ignore[type-arg]
    agreement = add_grazing(run, code, **over)
    ok(run, f"grazing status {code} active")
    return agreement


def full_land_fixture(run: Runner) -> None:
    """One of every land row, each moved along its lifecycle."""
    add_parcel(run)
    add_habitat(run)
    verified_survey(run)
    add_work(run)
    add_fund(run)
    add_grant(run)
    add_grazing(run)


def test_parcel_register_lifecycle_and_rollups(seeded: Runner) -> None:
    parcel = add_parcel(seeded)
    assert parcel["area_milli_ha"] == 12_500 and parcel["area_ha"] == "12.500"
    assert parcel["status"] == "acquired" and parcel["habitat_count"] == 0
    assert parcel["net_gain_bp"] is None and parcel["latest_survey_on"] is None
    add_parcel(seeded, "PAR-02", **{"--use": "array", "--area-ha": "37.5", "--land-grade": "2"})
    listed = ok(seeded, "parcel list --site SITE-01")["parcels"]
    assert [row["code"] for row in listed] == ["PAR-01", "PAR-02"]
    assert ok(seeded, "parcel list --use array")["count"] == 1
    assert ok(seeded, "parcel list --land-grade 3b")["count"] == 1
    assert ok(seeded, "parcel list --status acquired")["count"] == 2
    ok(seeded, "parcel status PAR-01 managed")
    ok(seeded, "parcel status PAR-01 restoration")
    moved = ok(seeded, "parcel status PAR-01 managed")["parcel"]
    assert moved["status"] == "managed"
    assert err(seeded, "parcel status PAR-01 acquired") == "bad_transition"
    assert err(seeded, "parcel status PAR-01 managed") == "already_in_status"
    register = report_payload(seeded, "parcel_register", "parcel register --site SITE-01")
    assert register["parcel_count"] == 2
    assert register["total_area_milli_ha"] == 50_000
    assert register["habitat_area_milli_ha"] == 12_500
    by_use = {row["current_use"]: row for row in register["by_use"]}
    assert by_use["habitat"]["share_bp"] == 2_500
    assert by_use["array"]["area_ha"] == "37.500"
    assert {row["land_grade"] for row in register["by_grade"]} == {"2", "3b"}
    assert {row["status"] for row in register["by_status"]} == {"acquired", "managed"}


def test_parcel_validation_and_return_guards(seeded: Runner) -> None:
    assert (
        err(
            seeded,
            "parcel add PAR-01 --site SITE-99 --area-ha 1 --use habitat"
            " --land-grade 3b --acquired-on 2025-01-15",
        )
        == "site_not_found"
    )
    status, code = err_status(
        seeded,
        "parcel add PAR-01 --site SITE-01 --area-ha 0 --use habitat"
        " --land-grade 3b --acquired-on 2025-01-15",
    )
    assert (status, code) == (2, "non_positive_value")
    add_parcel(seeded)
    assert (
        err(
            seeded,
            "parcel add PAR-01 --site SITE-01 --area-ha 1 --use access"
            " --land-grade 4 --acquired-on 2025-02-01",
        )
        == "duplicate_code"
    )
    assert err(seeded, "parcel show PAR-99") == "land_parcel_not_found"
    # Open works and active grazing each block returning the parcel.
    add_work(seeded)
    assert err(seeded, "parcel status PAR-01 returned") == "parcel_works_open"
    ok(seeded, "landwork status LW-01 cancelled")
    active_grazing(seeded)
    assert err(seeded, "parcel status PAR-01 returned") == "parcel_grazing_active"
    ok(seeded, "grazing status GRZ-01 terminated")
    returned = ok(seeded, "parcel status PAR-01 returned")["parcel"]
    assert returned["status"] == "returned"
    assert err(seeded, "parcel status PAR-01 managed") == "bad_transition"
    # A returned parcel takes no new obligations of any kind.
    for text in (
        "habitat add HAB-01 --parcel PAR-01 --habitat-type grassland"
        " --baseline-units 10 --target-units 12",
        "survey add SUR-01 --parcel PAR-01 --survey-on 2026-06-01"
        " --surveyor ecologist --species-count 3 --method quadrat",
        "landwork add LW-02 --parcel PAR-01 --work-type fencing"
        " --planned-on 2026-05-01 --contractor GreenWorks --cost 100",
        "grazing add GRZ-02 --parcel PAR-01 --grazier FarmerJo"
        " --livestock-type sheep --head-count 10 --starts-on 2026-05-01"
        " --ends-on 2027-05-01 --rent 100",
    ):
        assert err(seeded, text) == "parcel_returned", text


def test_habitat_net_gain_math_and_lifecycle(seeded: Runner) -> None:
    add_parcel(seeded)
    habitat = add_habitat(seeded)
    assert habitat["current_units_milli"] == 100_000  # defaults to baseline
    assert habitat["net_gain_bp"] == 0 and habitat["target_gain_bp"] == 2_500
    assert habitat["progress_bp"] == 0 and habitat["shortfall_units_milli"] == 25_000
    assert habitat["units_per_ha_milli"] == 8_000_000
    # Achieved is refused below target, even straight from baseline.
    assert err(seeded, "habitat status HAB-01 achieved") == "bad_transition"
    managed = ok(seeded, "habitat status HAB-01 managed --current-units 112.5 --condition good")[
        "habitat"
    ]
    assert managed["net_gain_bp"] == 1_250 and managed["progress_bp"] == 5_000
    assert managed["condition"] == "good"
    assert err(seeded, "habitat status HAB-01 achieved") == "habitat_below_target"
    achieved = ok(seeded, "habitat status HAB-01 achieved --current-units 130")["habitat"]
    assert achieved["net_gain_bp"] == 3_000 and achieved["progress_bp"] == 12_000
    assert achieved["shortfall_units_milli"] == 0
    # Regression and remediation both route back through managed.
    ok(seeded, "habitat status HAB-01 failed --current-units 90 --condition poor")
    failed = show(seeded, "habitat show HAB-01", "habitat")
    assert failed["net_gain_bp"] == -1_000 and failed["progress_bp"] == -4_000
    ok(seeded, "habitat status HAB-01 managed --current-units 100")
    listed = ok(seeded, "habitat list --parcel PAR-01 --status managed")["habitats"]
    assert [row["code"] for row in listed] == ["HAB-01"]
    assert ok(seeded, "habitat list --habitat-type woodland")["count"] == 0
    parcel = show(seeded, "parcel show PAR-01", "parcel")
    assert parcel["baseline_units_milli"] == 100_000
    assert parcel["net_gain_bp"] == 0


def test_habitat_validation_edges(seeded: Runner) -> None:
    add_parcel(seeded)
    assert (
        err(
            seeded,
            "habitat add HAB-01 --parcel PAR-01 --habitat-type grassland"
            " --baseline-units 100 --target-units 99.999",
        )
        == "target_below_baseline"
    )
    assert (
        err(
            seeded,
            "habitat add HAB-01 --parcel PAR-01 --habitat-type grassland"
            " --baseline-units -1 --target-units 10",
        )
        == "negative_value"
    )
    assert (
        err(
            seeded,
            "habitat add HAB-01 --parcel PAR-01 --habitat-type grassland"
            " --baseline-units 10 --target-units 10 --current-units -0.5",
        )
        == "negative_value"
    )
    # Flat target and zero baseline: progress holds, gain is undefined.
    flat = add_habitat(
        seeded,
        "HAB-FLAT",
        **{"--baseline-units": "50", "--target-units": "50", "--current-units": "50"},
    )
    assert flat["progress_bp"] == 10_000 and flat["target_gain_bp"] == 0
    dipped = ok(seeded, "habitat status HAB-FLAT managed --current-units 45")["habitat"]
    assert dipped["progress_bp"] == -1_000 and dipped["net_gain_bp"] == -1_000
    zero = add_habitat(
        seeded,
        "HAB-ZERO",
        **{"--baseline-units": "0", "--target-units": "10", "--habitat-type": "wetland"},
    )
    assert zero["net_gain_bp"] is None and zero["target_gain_bp"] is None
    assert err(seeded, "habitat status HAB-ZERO managed --current-units -1") == "negative_value"
    assert err(seeded, "habitat show HAB-99") == "habitat_unit_not_found"
