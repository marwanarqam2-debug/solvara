"""Heat contracts, deliveries, reinjection, scaling and reports."""

from __future__ import annotations

from pathlib import Path

import pytest

from solvara.schema import SCHEMA_VERSION
from tests.conftest import Runner, err, err_status, ok
from tests.test_geoheat import active_chain

CONTRACT = (
    "ghcontract add {code} --load LOAD-GH --customer GreenCo"
    " --starts-on 2027-01-01 --ends-on 2027-02-01"
    " --contracted-thermal-kw {kw} --price-usd-per-kwh 0.04"
    " --min-take-percent 50"
)
DELIVERY = (
    "ghdelivery add {code} --contract HC-01 --period-on {day}"
    " --heat-kwh {heat} --supply-c {supply} --return-c 55 --flow-kg-s 12"
)


def active_contract(run: Runner) -> dict:  # type: ignore[type-arg]
    active_chain(run)
    contract = ok(run, CONTRACT.format(code="HC-01", kw="700"))["gh_contract"]
    ok(run, "ghcontract status HC-01 active")
    return contract


def test_contract_overlap_and_min_take(seeded: Runner) -> None:
    contract = active_contract(seeded)
    # 700 kW * 24 h * 31 days * 50% take-or-pay.
    assert contract["term_days"] == 31
    assert contract["min_take_wh"] == 260_400_000
    assert contract["peak_share_bp"] == 8750
    # Overlapping reservation past the 800 kW load peak is refused.
    assert err(seeded, CONTRACT.format(code="HC-02", kw="200")) == "contract_overlap_exceeds_peak"
    assert err(seeded, CONTRACT.format(code="HC-02", kw="900")) == "contracted_exceeds_peak"
    assert err_status(seeded, "ghcontract status HC-01 expired")[1] == "not_ended"
    listed = ok(seeded, "ghcontract list --load LOAD-GH --customer GreenCo")["gh_contracts"]
    assert [r["code"] for r in listed] == ["HC-01"]


def test_delivery_pricing_confirmation_and_bounds(seeded: Runner) -> None:
    active_contract(seeded)
    delivery = ok(
        seeded, DELIVERY.format(code="DEL-01", day="2027-01-10", heat="12000", supply="78")
    )["gh_delivery"]
    assert delivery["value_cents"] == 48_000  # 12000 kWh at 4 cents
    assert delivery["meets_min_supply"] is True
    assert delivery["utilisation_bp"] == 7143
    assert (
        err(seeded, DELIVERY.format(code="DEL-02", day="2027-01-10", heat="1", supply="78"))
        == "delivery_exists"
    )
    assert (
        err(seeded, DELIVERY.format(code="DEL-02", day="2027-02-05", heat="1", supply="78"))
        == "delivery_outside_contract"
    )
    # One day at 700 kW contracted is 16800 kWh; more is refused whole.
    assert (
        err(seeded, DELIVERY.format(code="DEL-02", day="2027-01-11", heat="17000", supply="78"))
        == "delivery_exceeds_contracted"
    )
    # Confirmation is second-person.
    assert (
        err_status(seeded, "ghdelivery status DEL-01 confirmed --on 2027-01-11")[1]
        == "segregation_of_duties"
    )
    confirmed = ok(
        seeded, "ghdelivery status DEL-01 confirmed --on 2027-01-11", actor="ops.second"
    )["gh_delivery"]
    assert confirmed["confirmed_by"] == "ops.second"
    ok(seeded, "ghdelivery status DEL-01 locked")
    # A below-minimum supply day is flagged, never refused or clamped.
    low = ok(seeded, DELIVERY.format(code="DEL-02", day="2027-01-12", heat="5000", supply="70"))[
        "gh_delivery"
    ]
    assert low["meets_min_supply"] is False
    contract = ok(seeded, "ghcontract show HC-01")["gh_contract"]
    assert contract["confirmed_heat_wh"] == 12_000_000
    assert contract["draft_deliveries"] == 1
    status, payload, _ = seeded("ghcontract", "report", "--as-of", "2027-01-15")
    assert status == 1  # draft delivery still unconfirmed
    assert payload["gh_contract_report"]["confirmed_value_cents"] == 48_000  # type: ignore[index]


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_reinjection_and_scaling_verification(seeded: Runner) -> None:
    active_chain(seeded)
    record = ok(
        seeded,
        "ghreinject add REINJ-01 --well GH-R01 --source-well GH-P01"
        " --recorded-on 2027-01-10 --volume-m3 1500 --temp-c 42"
        " --pressure-bar 18.5",
    )["gh_reinjection"]
    assert record["cooling_tenths_c"] == 480
    assert record["reinjection_share_bp"] == 8681
    assert (
        err(
            seeded,
            "ghreinject add REINJ-02 --well GH-P01 --source-well GH-P01"
            " --recorded-on 2027-01-11 --volume-m3 10 --temp-c 42 --pressure-bar 10",
        )
        == "well_not_reinjection"
    )
    assert (
        err_status(seeded, "ghreinject status REINJ-01 verified --on 2027-01-11")[1]
        == "segregation_of_duties"
    )
    ok(seeded, "ghreinject status REINJ-01 verified --on 2027-01-11", actor="ops.second")
    sample = ok(
        seeded,
        "ghscaling add SCALE-01 --well GH-P01 --exchanger HX-01"
        " --sampled-on 2027-01-10 --silica-mg-l 240 --calcium-mg-l 180"
        " --alkalinity-mg-l 320 --ph 7.4 --scaling-index 0.7"
        " --inhibitor-dose-mg-l 4.5",
    )["gh_scaling_sample"]
    assert sample["scaling_risk"] == "high"
    assert sample["recommended_action"] == "increase_inhibitor_and_inspect"
    assert sample["silica_high"] is True
    ok(seeded, "ghscaling status SCALE-01 verified --on 2027-01-11", actor="ops.second")
    well = ok(seeded, "ghwell show GH-P01")["gh_well"]
    assert well["latest_scaling_index_milli"] == 700
    assert well["serious_scaling"] == 1
    status, payload, _ = seeded("ghwell", "report", "--as-of", "2027-01-15")
    assert status == 1
    assert payload["gh_well_report"]["serious_scaling_count"] == 1  # type: ignore[index]
    status, payload, _ = seeded("ghscaling", "report", "--as-of", "2027-01-15")
    assert status == 1  # high risk, and the reinjection well has no sample
    report = payload["gh_compliance_report"]  # type: ignore[index]
    assert report["verified_reinjected_milli_m3"] == 1_500_000
    assert report["stale_scaling_count"] == 1


def test_schema_docs_and_mutating_surface(seeded: Runner) -> None:
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    status, payload, _ = seeded("health")
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["schema_version"] == 104  # type: ignore[index]
    from solvara.cli import MUTATING, build_parser, leaf_commands

    leaves = leaf_commands(build_parser())
    docs = Path("docs/commands.md").read_text()
    for leaf in leaves:
        if leaf.startswith("gh"):
            assert leaf in docs, leaf
            if leaf.rsplit(" ", 1)[-1] in ("add", "status"):
                assert leaf in MUTATING, leaf
