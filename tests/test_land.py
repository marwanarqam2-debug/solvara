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


def test_survey_second_person_and_evidence(seeded: Runner) -> None:
    add_parcel(seeded)
    survey = add_survey(seeded, **{"--notable-species": "skylark"})
    assert survey["status"] == "draft" and survey["counts_as_evidence"] is False
    assert survey["has_notable_species"] is True
    assert survey["species_per_ha_milli"] == 3_360
    # The recorder cannot verify their own survey.
    assert err(seeded, "survey status SUR-01 verified --on 2026-06-05") == "segregation_of_duties"
    assert (
        err(seeded, "survey status SUR-01 verified --on 2026-05-31", actor="verifier")
        == "verified_before_survey"
    )
    assert err(seeded, "survey status SUR-01 locked", actor="verifier") == "bad_transition"
    verified = ok(seeded, "survey status SUR-01 verified --on 2026-06-05", actor="verifier")[
        "survey"
    ]
    assert verified["verified_by"] == "verifier" and verified["counts_as_evidence"] is True
    locked = ok(seeded, "survey status SUR-01 locked", actor="verifier")["survey"]
    assert locked["status"] == "locked"
    assert err(seeded, "survey status SUR-01 verified", actor="verifier") == "bad_transition"
    parcel = show(seeded, "parcel show PAR-01", "parcel")
    assert parcel["latest_survey_on"] == "2026-06-01" and parcel["survey_count"] == 1
    assert ok(seeded, "survey list --method transect --status locked")["count"] == 1
    assert ok(seeded, "survey list --parcel PAR-01")["count"] == 1


def test_survey_validation(seeded: Runner) -> None:
    add_parcel(seeded)
    assert (
        err(
            seeded,
            "survey add SUR-01 --parcel PAR-01 --survey-on 2025-01-14"
            " --surveyor ecologist --species-count 3 --method quadrat",
        )
        == "survey_before_acquisition"
    )
    assert (
        err(
            seeded,
            "survey add SUR-01 --parcel PAR-01 --survey-on 2026-06-01"
            " --surveyor ecologist --species-count -1 --method quadrat",
        )
        == "negative_value"
    )
    assert err(seeded, "survey show SUR-99") == "biodiversity_survey_not_found"


def test_land_work_lifecycle_second_person(seeded: Runner) -> None:
    add_parcel(seeded)
    work = add_work(seeded)
    assert work["cost_cents"] == 250_050 and work["cost"] == "2500.50"
    assert work["open"] is True and work["days_late"] is None
    # Completion needs in_progress first, then a second person.
    assert err(seeded, "landwork status LW-01 completed", actor="checker") == "bad_transition"
    ok(seeded, "landwork status LW-01 in_progress")
    assert err(seeded, "landwork status LW-01 completed --on 2026-03-20") == "segregation_of_duties"
    assert (
        err(seeded, "landwork status LW-01 completed --on 2026-02-28", actor="checker")
        == "completed_before_planned"
    )
    done = ok(seeded, "landwork status LW-01 completed --on 2026-03-20", actor="checker")[
        "landwork"
    ]
    assert done["completed_by"] == "checker" and done["days_late"] == 19
    assert done["open"] is False
    assert err(seeded, "landwork status LW-01 cancelled") == "bad_transition"
    parcel = show(seeded, "parcel show PAR-01", "parcel")
    assert parcel["completed_works_cents"] == 250_050 and parcel["open_works"] == 0
    assert ok(seeded, "landwork list --work-type seeding --status completed")["count"] == 1


def test_land_work_validation_and_ledger(seeded: Runner) -> None:
    add_parcel(seeded)
    assert (
        err(
            seeded,
            "landwork add LW-01 --parcel PAR-01 --work-type fencing"
            " --planned-on 2025-01-01 --contractor GreenWorks --cost 100",
        )
        == "work_before_acquisition"
    )
    assert (
        err(
            seeded,
            "landwork add LW-01 --parcel PAR-01 --work-type fencing"
            " --planned-on 2026-03-01 --contractor GreenWorks --cost -5",
        )
        == "negative_value"
    )
    add_work(seeded)
    ok(seeded, "landwork status LW-01 in_progress")
    ok(seeded, "landwork status LW-01 completed --on 2026-03-10", actor="checker")
    add_work(
        seeded,
        "LW-02",
        **{"--work-type": "fencing", "--planned-on": "2026-04-01", "--cost": "1000"},
    )
    add_work(
        seeded,
        "LW-03",
        **{"--work-type": "planting", "--planned-on": "2026-05-01", "--cost": "500"},
    )
    ok(seeded, "landwork status LW-03 cancelled")
    ledger = report_payload(seeded, "works_ledger", "landwork ledger --parcel PAR-01")
    assert ledger["count"] == 3
    assert ledger["completed_cents"] == 250_050
    assert ledger["open_cents"] == 100_000 and ledger["cancelled_cents"] == 50_000
    assert [entry["code"] for entry in ledger["entries"]] == ["LW-01", "LW-02", "LW-03"]
    assert {row["work_type"] for row in ledger["by_type"]} == {
        "seeding",
        "fencing",
        "planting",
    }
    window = report_payload(
        seeded, "works_ledger", "landwork ledger --from 2026-04-01 --to 2026-04-30"
    )
    assert [entry["code"] for entry in window["entries"]] == ["LW-02"]
    assert err(seeded, "landwork ledger --from 2026-05-01 --to 2026-04-01") == "bad_period"
    done_only = report_payload(seeded, "works_ledger", "landwork ledger --status completed")
    assert [entry["code"] for entry in done_only["entries"]] == ["LW-01"]
    assert err(seeded, "landwork show LW-99") == "land_work_not_found"


def test_community_fund_and_grant_cap(seeded: Runner) -> None:
    fund = add_fund(seeded)
    assert fund["annual_amount_cents"] == 1_000_000 and fund["currency"] == "GBP"
    assert fund["grant_count"] == 0 and fund["committed_cents"] == 0
    grant = add_grant(seeded)
    assert grant["share_of_annual_bp"] == 6_000 and grant["application_year"] == 2026
    # The applicant cannot approve their own grant.
    assert (
        err(seeded, "community grant-status GR-01 approved --on 2026-03-10")
        == "segregation_of_duties"
    )
    assert (
        err(
            seeded,
            "community grant-status GR-01 approved --on 2026-02-01",
            actor="finance",
        )
        == "decided_before_application"
    )
    approved = ok(seeded, "community grant-status GR-01 approved --on 2026-03-10", actor="finance")[
        "community_grant"
    ]
    assert approved["decided_by"] == "finance"
    # A second grant that would breach the annual cap cannot be approved.
    add_grant(
        seeded,
        "GR-02",
        **{"--beneficiary": "Playground", "--amount": "4000.01", "--application-on": "2026-04-01"},
    )
    assert (
        err(
            seeded,
            "community grant-status GR-02 approved --on 2026-04-10",
            actor="finance",
        )
        == "fund_annual_cap"
    )
    # Exactly filling the cap is allowed, in a different application year
    # the same amount would also fit; here rejection frees nothing.
    add_grant(
        seeded,
        "GR-03",
        **{"--beneficiary": "Playground", "--amount": "4000", "--application-on": "2026-04-02"},
    )
    ok(seeded, "community grant-status GR-03 approved --on 2026-04-10", actor="finance")
    rejected = ok(seeded, "community grant-status GR-02 rejected --on 2026-04-11", actor="finance")[
        "community_grant"
    ]
    assert rejected["status"] == "rejected"
    assert err(seeded, "community grant-status GR-02 approved", actor="finance") == "bad_transition"
    # Payment does not double-count against the cap.
    assert (
        err(
            seeded,
            "community grant-status GR-01 paid --on 2026-03-01",
            actor="finance",
        )
        == "paid_before_decision"
    )
    paid = ok(seeded, "community grant-status GR-01 paid --on 2026-03-20", actor="finance")[
        "community_grant"
    ]
    assert paid["paid_by"] == "finance" and paid["status"] == "paid"
    fund = show(seeded, "community fund-show FUND-01", "community_fund")
    assert fund["committed_cents"] == 1_000_000 and fund["paid_cents"] == 600_000
    assert fund["pending_cents"] == 0 and fund["grant_count"] == 3
    assert ok(seeded, "community grant-list --fund FUND-01 --status paid")["count"] == 1
    assert ok(seeded, "community grant-list --beneficiary Playground")["count"] == 2
    assert ok(seeded, "community fund-list --site SITE-01 --status active")["count"] == 1


def test_community_fund_lifecycle_and_validation(seeded: Runner) -> None:
    assert (
        err(
            seeded,
            "community fund-add FUND-01 --site SITE-01 --annual-amount 100"
            " --start-year 2026 --currency GB",
        )
        == "bad_currency"
    )
    assert (
        err(
            seeded,
            "community fund-add FUND-01 --site SITE-01 --annual-amount 100" " --start-year 1800",
        )
        == "bad_year"
    )
    add_fund(seeded)
    assert (
        err(
            seeded,
            "community grant-add GR-01 --fund FUND-01 --beneficiary Hall"
            " --purpose Roof --amount 100 --application-on 2025-12-31",
        )
        == "application_before_fund"
    )
    assert (
        err(
            seeded,
            "community grant-add GR-01 --fund FUND-01 --beneficiary Hall"
            " --purpose Roof --amount 10000.01 --application-on 2026-03-01",
        )
        == "grant_above_annual"
    )
    add_grant(seeded)
    # Closing is refused with an open grant; pausing blocks decisions.
    assert err(seeded, "community fund-status FUND-01 closed") == "fund_grants_open"
    ok(seeded, "community fund-status FUND-01 paused")
    assert (
        err(
            seeded,
            "community grant-add GR-02 --fund FUND-01 --beneficiary Hall"
            " --purpose Roof --amount 100 --application-on 2026-05-01",
        )
        == "fund_not_active"
    )
    assert (
        err(seeded, "community grant-status GR-01 approved", actor="finance") == "fund_not_active"
    )
    ok(seeded, "community fund-status FUND-01 active")
    ok(seeded, "community grant-status GR-01 approved --on 2026-03-10", actor="finance")
    ok(seeded, "community fund-status FUND-01 paused")
    assert err(seeded, "community grant-status GR-01 paid", actor="finance") == "fund_not_active"
    ok(seeded, "community fund-status FUND-01 active")
    ok(seeded, "community grant-status GR-01 paid --on 2026-03-20", actor="finance")
    closed = ok(seeded, "community fund-status FUND-01 closed")["community_fund"]
    assert closed["status"] == "closed"
    assert err(seeded, "community fund-status FUND-01 active") == "bad_transition"
    assert err(seeded, "community fund-show FUND-99") == "community_fund_not_found"
    assert err(seeded, "community grant-show GR-99") == "community_grant_not_found"


def test_grazing_overlap_and_lifecycle(seeded: Runner) -> None:
    add_parcel(seeded)
    agreement = active_grazing(seeded)
    assert agreement["term_days"] == 365 and agreement["rent_per_head_cents"] == 1_875
    assert agreement["head_per_ha_milli"] == 6_400
    # An overlapping draft may be prepared but not activated.
    add_grazing(
        seeded,
        "GRZ-02",
        **{"--starts-on": "2026-10-01", "--ends-on": "2027-10-01", "--grazier": "Other"},
    )
    assert err(seeded, "grazing status GRZ-02 active") == "grazing_overlap"
    # A successor starting exactly at the incumbent's end does not overlap.
    add_grazing(
        seeded,
        "GRZ-03",
        **{"--starts-on": "2027-04-01", "--ends-on": "2028-04-01", "--grazier": "Next"},
    )
    ok(seeded, "grazing status GRZ-03 active")
    # Expiry before the term ends is refused; termination is available.
    add_parcel(seeded, "PAR-02", **{"--use": "grazing"})
    add_grazing(
        seeded,
        "GRZ-LONG",
        **{
            "--parcel": "PAR-02",
            "--starts-on": "2026-04-01",
            "--ends-on": "2099-04-01",
        },
    )
    ok(seeded, "grazing status GRZ-LONG active")
    assert err(seeded, "grazing status GRZ-LONG expired") == "not_ended"
    ok(seeded, "grazing status GRZ-02 terminated")
    assert err(seeded, "grazing status GRZ-02 active") == "bad_transition"
    parcel = show(seeded, "parcel show PAR-01", "parcel")
    assert parcel["active_grazing"] == 2
    assert ok(seeded, "grazing list --parcel PAR-01 --status active")["count"] == 2
    assert ok(seeded, "grazing list --livestock-type cattle")["count"] == 0
    summary = report_payload(seeded, "grazing_summary", "grazing summary --as-of 2026-06-01")
    assert summary["active_count"] == 2 and summary["head_count"] == 160
    assert summary["rent_cents"] == 300_000 and summary["sites"][0]["site"] == "SITE-01"
    later = report_payload(seeded, "grazing_summary", "grazing summary --as-of 2027-06-01")
    assert [row["code"] for row in later["agreements"]] == ["GRZ-LONG", "GRZ-03"]


def test_grazing_validation(seeded: Runner) -> None:
    add_parcel(seeded, "PAR-ARRAY", **{"--use": "array"})
    assert (
        err(
            seeded,
            "grazing add GRZ-01 --parcel PAR-ARRAY --grazier FarmerJo"
            " --livestock-type sheep --head-count 10 --starts-on 2026-04-01"
            " --ends-on 2027-04-01 --rent 100",
        )
        == "parcel_not_grazable"
    )
    add_parcel(seeded)
    assert (
        err(
            seeded,
            "grazing add GRZ-01 --parcel PAR-01 --grazier FarmerJo"
            " --livestock-type sheep --head-count 10 --starts-on 2026-04-01"
            " --ends-on 2026-04-01 --rent 100",
        )
        == "bad_period"
    )
    assert (
        err(
            seeded,
            "grazing add GRZ-01 --parcel PAR-01 --grazier FarmerJo"
            " --livestock-type sheep --head-count 0 --starts-on 2026-04-01"
            " --ends-on 2027-04-01 --rent 100",
        )
        == "non_positive_value"
    )
    assert (
        err(
            seeded,
            "grazing add GRZ-01 --parcel PAR-01 --grazier FarmerJo"
            " --livestock-type sheep --head-count 10 --starts-on 2025-01-01"
            " --ends-on 2027-04-01 --rent 100",
        )
        == "grazing_before_acquisition"
    )
    assert err(seeded, "grazing show GRZ-99") == "grazing_agreement_not_found"


def test_net_gain_summary_per_site(seeded: Runner) -> None:
    add_second_site(seeded)
    add_parcel(seeded)
    add_habitat(seeded)
    ok(seeded, "habitat status HAB-01 managed --current-units 112.5")
    add_parcel(seeded, "PAR-02", **{"--site": "SITE-02", "--use": "grazing"})
    add_habitat(
        seeded,
        "HAB-02",
        **{"--parcel": "PAR-02", "--baseline-units": "200", "--target-units": "220"},
    )
    ok(seeded, "habitat status HAB-02 managed --current-units 210")
    # SITE-02 gains 5%, below the 10% floor: exit 1 overall.
    report = report_payload(seeded, "net_gain_summary", "habitat net-gain", expect=1)
    assert report["below_required"] is True and report["below_required_count"] == 1
    assert report["baseline_units_milli"] == 300_000
    assert report["current_units_milli"] == 322_500
    assert report["net_gain_bp"] == 750
    sites = {row["site"]: row for row in report["sites"]}
    assert sites["SITE-01"]["meets_required"] is True
    assert sites["SITE-01"]["net_gain_bp"] == 1_250
    assert sites["SITE-02"]["meets_required"] is False
    assert sites["SITE-02"]["shortfall_units_milli"] == 10_000
    # A 5% requirement passes both; a single-site view passes SITE-01.
    relaxed = report_payload(
        seeded, "net_gain_summary", "habitat net-gain --required-gain-percent 5"
    )
    assert relaxed["below_required"] is False
    one = report_payload(seeded, "net_gain_summary", "habitat net-gain --site SITE-01")
    assert one["site_count"] == 1 and one["net_gain_bp"] == 1_250
    assert err(seeded, "habitat net-gain --required-gain-percent -1") == "bad_threshold"
    assert err(seeded, "habitat net-gain --site SITE-99") == "site_not_found"
    # A failed habitat stays in the baseline denominator.
    ok(seeded, "habitat status HAB-02 failed --current-units 180")
    after = report_payload(seeded, "net_gain_summary", "habitat net-gain --site SITE-02", expect=1)
    assert after["sites"][0]["baseline_units_milli"] == 200_000
    assert after["sites"][0]["failed_count"] == 1
    assert after["net_gain_bp"] == -1_000


def test_survey_recency_report(seeded: Runner) -> None:
    add_parcel(seeded)  # acquired 2025-01-15, never surveyed
    add_parcel(seeded, "PAR-02", **{"--acquired-on": "2026-11-01", "--use": "grazing"})
    add_parcel(seeded, "PAR-03", **{"--use": "access"})
    verified_survey(seeded, "SUR-03", **{"--parcel": "PAR-03"})
    add_parcel(seeded, "PAR-04", **{"--use": "other"})
    add_survey(seeded, "SUR-04", **{"--parcel": "PAR-04"})  # draft only
    add_parcel(seeded, "PAR-05", **{"--use": "array"})
    ok(seeded, "parcel status PAR-05 returned")
    report = report_payload(
        seeded, "survey_recency", "survey recency --as-of 2026-12-01 --months 12", expect=1
    )
    assert report["parcel_count"] == 4  # returned parcel excluded
    assert report["stale_count"] == 2
    assert report["never_surveyed_count"] == 3
    rows = {row["parcel"]: row for row in report["parcels"]}
    assert rows["PAR-01"]["stale"] is True and rows["PAR-01"]["due_on"] == "2026-01-15"
    assert rows["PAR-02"]["stale"] is False  # acquired inside the interval
    assert rows["PAR-03"]["stale"] is False and rows["PAR-03"]["due_on"] == "2027-06-01"
    assert rows["PAR-04"]["stale"] is True  # a draft is not evidence
    assert rows["PAR-03"]["months_since_evidence"] == 6
    fresh = report_payload(
        seeded, "survey_recency", "survey recency --as-of 2026-01-15 --months 12"
    )
    assert fresh["stale_count"] == 0
    assert err(seeded, "survey recency --as-of 2026-12-01 --months 0") == "non_positive_value"


def test_fund_utilisation_report(seeded: Runner) -> None:
    add_fund(seeded)
    approved_grant(seeded)
    ok(seeded, "community grant-status GR-01 paid --on 2026-03-20", actor="finance")
    add_grant(
        seeded,
        "GR-02",
        **{"--beneficiary": "Playground", "--amount": "1000", "--application-on": "2026-05-01"},
    )
    add_grant(
        seeded,
        "GR-03",
        **{"--beneficiary": "Library", "--amount": "500", "--application-on": "2027-01-15"},
    )
    report = report_payload(seeded, "fund_utilisation", "community utilisation --year 2026")
    assert report["fund_count"] == 1
    assert report["committed_cents"] == 600_000 and report["paid_cents"] == 600_000
    assert report["remaining_cents"] == 400_000
    fund = report["funds"][0]
    assert fund["utilisation_bp"] == 6_000 and fund["pending_cents"] == 100_000
    assert fund["grant_count"] == 2
    assert fund["beneficiaries"] == ["Playground", "VillageHall"]
    next_year = report_payload(
        seeded, "fund_utilisation", "community utilisation --year 2027 --fund FUND-01"
    )
    assert next_year["funds"][0]["pending_cents"] == 50_000
    assert next_year["funds"][0]["remaining_cents"] == 1_000_000
    add_fund(seeded, "FUND-02", **{"--annual-amount": "5000"})
    only = report_payload(
        seeded, "fund_utilisation", "community utilisation --year 2026 --fund FUND-02"
    )
    assert [row["fund"] for row in only["funds"]] == ["FUND-02"]
    assert err(seeded, "community utilisation --year 1800") == "bad_year"
    assert err(seeded, "community utilisation --year 2026 --fund FUND-99") == (
        "community_fund_not_found"
    )


def test_land_reports_empty(seeded: Runner) -> None:
    gain = report_payload(seeded, "net_gain_summary", "habitat net-gain --site SITE-01", expect=1)
    assert gain["site_count"] == 1 and gain["net_gain_bp"] is None
    assert gain["below_required"] is True
    register = report_payload(seeded, "parcel_register", "parcel register")
    assert register["parcel_count"] == 0 and register["by_use"] == []
    recency = report_payload(seeded, "survey_recency", "survey recency --as-of 2026-12-01")
    assert recency["parcel_count"] == 0 and recency["stale_found"] is False
    utilisation = report_payload(seeded, "fund_utilisation", "community utilisation --year 2026")
    assert utilisation["fund_count"] == 0 and utilisation["committed_cents"] == 0
    ledger = report_payload(seeded, "works_ledger", "landwork ledger")
    assert ledger["count"] == 0 and ledger["entries"] == []
    grazing = report_payload(seeded, "grazing_summary", "grazing summary")
    assert grazing["active_count"] == 0 and grazing["sites"] == []
    for text in (
        "parcel list",
        "habitat list",
        "survey list",
        "landwork list",
        "community fund-list",
        "community grant-list",
        "grazing list",
    ):
        assert ok(seeded, text)["count"] == 0, text


def test_land_tables_export_at_current_schema(seeded: Runner, tmp_path: Path) -> None:
    full_land_fixture(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == SCHEMA_VERSION  # type: ignore[index]
    counts = payload["counts"]  # type: ignore[index]
    land_tables = [name for name in TABLE_ORDER if name in _LAND_TABLES]
    assert len(land_tables) == 7
    for table in land_tables:
        assert counts[table] == 1, table
    export_path = tmp_path / "export.json"
    assert seeded("export", str(export_path))[0] == 0
    document = json.loads(export_path.read_text())
    assert document["schema_version"] == SCHEMA_VERSION
    assert document["tables"]["land_parcels"][0]["area_milli_ha"] == 12_500
    assert document["tables"]["community_grants"][0]["amount_cents"] == 600_000
    assert seeded("verify", str(export_path))[0] == 0


def test_land_audit_trail_and_text_rendering(seeded: Runner) -> None:
    full_land_fixture(seeded)
    status, payload, _ = seeded("audit", "--entity", "biodiversity_survey", "--code", "SUR-01")
    assert status == 0
    actions = [entry["action"] for entry in payload["audit"]]  # type: ignore[index]
    assert actions == ["survey.add", "survey.status"]
    for argv in (
        ("parcel", "list"),
        ("parcel", "register"),
        ("habitat", "list"),
        ("habitat", "net-gain"),
        ("survey", "list"),
        ("survey", "recency", "--as-of", "2026-12-01"),
        ("landwork", "list"),
        ("landwork", "ledger"),
        ("community", "fund-list"),
        ("community", "grant-list"),
        ("community", "utilisation", "--year", "2026"),
        ("grazing", "list"),
        ("grazing", "summary"),
    ):
        status, _payload, text = seeded(*argv, as_json=False)
        assert status in (0, 1) and text.strip(), argv


def test_land_cli_surface_and_docs() -> None:
    assert_cli_surface(
        {
            "parcel add",
            "parcel status",
            "habitat add",
            "habitat status",
            "survey add",
            "survey status",
            "landwork add",
            "landwork status",
            "community fund-add",
            "community fund-status",
            "community grant-add",
            "community grant-status",
            "grazing add",
            "grazing status",
        },
        {
            "parcel list",
            "parcel show",
            "parcel register",
            "habitat list",
            "habitat show",
            "habitat net-gain",
            "survey list",
            "survey show",
            "survey recency",
            "landwork list",
            "landwork show",
            "landwork ledger",
            "community fund-list",
            "community fund-show",
            "community grant-list",
            "community grant-show",
            "community utilisation",
            "grazing list",
            "grazing show",
            "grazing summary",
        },
    )
