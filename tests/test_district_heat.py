"""District heating networks, substations, exchangers, sources, storage."""

from __future__ import annotations

from tests.conftest import (
    Runner,
    dh_active_network,
    dh_active_substation,
    dh_active_tank,
    dh_add_network,
    dh_add_source,
    dh_add_substation,
    dh_charge_tank,
    err,
    err_status,
    ok,
    report_payload,
)


def test_network_lifecycle_and_design_rules(seeded: Runner) -> None:
    network = dh_active_network(seeded)
    assert network["commissioned_on"] == "2026-01-01"
    assert network["design_delta_tenths_c"] == 400
    assert network["contracted_bp"] == 0 and network["source_cover_bp"] == 0
    # Supply must clear return by 10 C; loss target is bounded.
    assert (
        err(
            seeded,
            "dhnetwork add DH-02 --site SITE-01 --name Bad --generation 4g"
            " --capacity-kw 1000 --design-supply-c 55 --design-return-c 50"
            " --max-pressure-bar 16 --loss-target-percent 10"
            " --heat-price-usd-per-kwh 0.08",
        )
        == "supply_not_above_return"
    )
    assert (
        err(
            seeded,
            "dhnetwork add DH-02 --site SITE-01 --name Bad --generation 4g"
            " --capacity-kw 1000 --design-supply-c 90 --design-return-c 50"
            " --max-pressure-bar 16 --loss-target-percent 60"
            " --heat-price-usd-per-kwh 0.08",
        )
        == "loss_target_out_of_range"
    )
    assert (
        err(
            seeded,
            "dhnetwork add DH-02 --site SITE-99 --name Bad --generation 4g"
            " --capacity-kw 1000 --design-supply-c 90 --design-return-c 50"
            " --max-pressure-bar 16 --loss-target-percent 10"
            " --heat-price-usd-per-kwh 0.08",
        )
        == "site_not_found"
    )
    # Duplicate code and bad transitions are typed.
    assert err_status(seeded, "dhnetwork status DH-01 draft")[1] == "bad_transition"
    status, _, text = seeded("dhnetwork", "list", as_json=False)
    assert status == 0 and "DH-01" in text
    listed = ok(seeded, "dhnetwork list --status active")["dh_networks"]
    assert [n["code"] for n in listed] == ["DH-01"]
    assert ok(seeded, "dhnetwork list --status draft")["dh_networks"] == []


def test_substation_contract_and_exchanger_caps(seeded: Runner) -> None:
    dh_active_network(seeded)
    substation = dh_active_substation(seeded)
    assert substation["contracted_w"] == 2_000_000
    # Temperatures outside the design regime are refused, not clamped.
    assert (
        err(
            seeded,
            "dhsubstation add SS-02 --network DH-01 --name Hot --kind customer"
            " --contracted-kw 100 --design-supply-c 95 --design-return-c 55",
        )
        == "temp_outside_design"
    )
    assert (
        err(
            seeded,
            "dhsubstation add SS-02 --network DH-01 --name Cold --kind customer"
            " --contracted-kw 100 --design-supply-c 85 --design-return-c 45",
        )
        == "temp_outside_design"
    )
    # A second 9 MW substation fits alone but not beside the active 2 MW.
    dh_add_substation(seeded, "SS-02", **{"--contracted-kw": "9000", "--name": "Big"})
    assert err_status(seeded, "dhsubstation status SS-02 active")[1] == (
        "contracted_exceeds_capacity"
    )
    # Exchangers: each within contract, active sum within contract.
    assert (
        err(
            seeded,
            "dhexchanger add HX-09 --substation SS-01 --kind plate"
            " --rated-kw 2500 --approach-c 3 --efficiency-percent 95",
        )
        == "exchanger_exceeds_contract"
    )
    ok(
        seeded,
        "dhexchanger add HX-01 --substation SS-01 --kind plate"
        " --rated-kw 1500 --approach-c 3 --efficiency-percent 95",
    )
    ok(seeded, "dhexchanger status HX-01 active")
    ok(
        seeded,
        "dhexchanger add HX-02 --substation SS-01 --kind shell_tube"
        " --rated-kw 1000 --approach-c 5 --efficiency-percent 90",
    )
    assert err_status(seeded, "dhexchanger status HX-02 active")[1] == (
        "exchanger_exceeds_contract"
    )
    shown = ok(seeded, "dhsubstation show SS-01")["dh_substation"]
    assert shown["exchanger_rated_w"] == 1_500_000
    assert shown["exchanger_cover_bp"] == 7500
    # Retirement is refused while exchangers are live.
    assert err_status(seeded, "dhsubstation status SS-01 retired")[1] == (
        "substation_exchangers_live"
    )
    # Network retirement is refused while substations are live.
    assert err_status(seeded, "dhnetwork status DH-01 retired")[1] == ("network_substations_live")


def test_sources_and_cover_report(seeded: Runner) -> None:
    dh_active_network(seeded)
    dh_active_substation(seeded)
    # No active source yet: cover shortfall exits 1.
    report = report_payload(seeded, "dh_network_report", "dhnetwork report", expect=1)
    assert report["has_cover_shortfall"] is True
    assert report["cover_shortfall_networks"] == ["DH-01"]
    source = dh_add_source(seeded)
    assert source["meets_design_supply"] is True
    assert source["min_output_w"] == 600_000
    assert source["share_of_network_bp"] == 3000
    ok(seeded, "dhsource status SRC-01 active")
    # A low-temperature waste-heat source is allowed but flagged.
    low = dh_add_source(
        seeded,
        "SRC-02",
        **{"--name": "DataCentre", "--capacity-kw": "1000", "--supply-c": "70"},
    )
    assert low["meets_design_supply"] is False
    assert low["supply_shortfall_tenths_c"] == 200
    ok(seeded, "dhsource status SRC-02 active")
    # Supply above design is refused.
    assert (
        err(
            seeded,
            "dhsource add SRC-03 --network DH-01 --name Hot --kind boiler"
            " --capacity-kw 100 --supply-c 95 --min-output-percent 10",
        )
        == "temp_outside_design"
    )
    network = ok(seeded, "dhnetwork show DH-01")["dh_network"]
    assert network["source_capacity_w"] == 4_000_000
    assert network["waste_heat_share_bp"] == 10_000
    assert network["contracted_bp"] == 2000
    report = report_payload(seeded, "dh_network_report", "dhnetwork report")
    assert report["has_cover_shortfall"] is False
    supply = report_payload(seeded, "dh_supply_report", "dhpeakshave report --network DH-01")
    assert supply["active_capacity_w"] == 4_000_000
    assert supply["waste_heat_share_bp"] == 10_000
    assert supply["below_design_supply_sources"] == ["SRC-02"]
    assert supply["by_kind"][0]["kind"] == "waste_heat"


def test_storage_moves_move_exact_heat(seeded: Runner) -> None:
    dh_active_network(seeded)
    tank = dh_active_tank(seeded)
    assert tank["stored_wh"] == 0 and tank["fill_bp"] == 0
    # A move beyond a day at the rate cap is refused at recording.
    assert (
        err(
            seeded,
            "dhtankmove add MV-09 --tank TNK-01 --kind charge"
            " --energy-kwh 24001 --occurred-on 2026-01-02",
        )
        == "move_exceeds_rate"
    )
    tank = dh_charge_tank(seeded)
    assert tank["stored_wh"] == 10_000_000 and tank["fill_bp"] == 5000
    assert tank["charged_wh"] == 10_000_000
    # Confirmation is second-person.
    ok(
        seeded,
        "dhtankmove add MV-02 --tank TNK-01 --kind discharge"
        " --energy-kwh 4000 --occurred-on 2026-01-04",
    )
    assert err_status(seeded, "dhtankmove status MV-02 confirmed --on 2026-01-05")[1] == (
        "segregation_of_duties"
    )
    ok(seeded, "dhtankmove status MV-02 confirmed --on 2026-01-05", actor="qa.lead")
    tank = ok(seeded, "dhtank show TNK-01")["dh_storage_tank"]
    assert tank["stored_wh"] == 6_000_000 and tank["discharged_wh"] == 4_000_000
    # Overfill and underflow are refused whole at confirmation.
    ok(
        seeded,
        "dhtankmove add MV-03 --tank TNK-01 --kind charge"
        " --energy-kwh 15000 --occurred-on 2026-01-06",
    )
    assert (
        err_status(seeded, "dhtankmove status MV-03 confirmed --on 2026-01-07", actor="qa.lead")[1]
        == "tank_overfill"
    )
    ok(seeded, "dhtankmove status MV-03 void")
    ok(
        seeded,
        "dhtankmove add MV-04 --tank TNK-01 --kind discharge"
        " --energy-kwh 7000 --occurred-on 2026-01-06",
    )
    assert (
        err_status(seeded, "dhtankmove status MV-04 confirmed --on 2026-01-07", actor="qa.lead")[1]
        == "tank_underflow"
    )
    # A tank holding heat cannot retire.
    ok(seeded, "dhtank status TNK-01 maintenance")
    assert err_status(seeded, "dhtank status TNK-01 retired")[1] == "tank_not_empty"


def test_peak_shaving_three_hands(seeded: Runner) -> None:
    dh_active_network(seeded)
    dh_active_tank(seeded)
    dh_charge_tank(seeded)
    # Target reduction beyond the discharge rate is refused.
    assert (
        err(
            seeded,
            "dhpeakshave add PS-09 --network DH-01 --tank TNK-01"
            " --starts-on 2026-01-10 --ends-on 2026-01-10"
            " --target-reduction-kw 1500 --planned-kwh 1000",
        )
        == "reduction_exceeds_discharge"
    )
    peak = ok(
        seeded,
        "dhpeakshave add PS-01 --network DH-01 --tank TNK-01"
        " --starts-on 2026-01-10 --ends-on 2026-01-11"
        " --target-reduction-kw 500 --planned-kwh 8000",
    )["dh_peak_shave"]
    assert peak["reduction_bp"] == 500
    assert peak["planned_cover_bp"] == 12_500
    # Overlapping open peak shave on the same tank is refused.
    assert (
        err(
            seeded,
            "dhpeakshave add PS-02 --network DH-01 --tank TNK-01"
            " --starts-on 2026-01-11 --ends-on 2026-01-12"
            " --target-reduction-kw 500 --planned-kwh 1000",
        )
        == "peak_shave_overlap"
    )
    assert err_status(seeded, "dhpeakshave status PS-01 approved --on 2026-01-09")[1] == (
        "segregation_of_duties"
    )
    ok(seeded, "dhpeakshave status PS-01 approved --on 2026-01-09", actor="qa.lead")
    # Execution needs a third hand and the actual energy.
    assert (
        err_status(
            seeded,
            "dhpeakshave status PS-01 executed --on 2026-01-10 --actual-kwh 6000",
            actor="qa.lead",
        )[1]
        == "segregation_of_duties"
    )
    assert (
        err_status(seeded, "dhpeakshave status PS-01 executed --on 2026-01-10", actor="grid.lead")[
            1
        ]
        == "actual_required"
    )
    assert (
        err_status(
            seeded,
            "dhpeakshave status PS-01 executed --on 2026-01-10 --actual-kwh 11000",
            actor="grid.lead",
        )[1]
        == "tank_underflow"
    )
    done = ok(
        seeded,
        "dhpeakshave status PS-01 executed --on 2026-01-10 --actual-kwh 6000",
        actor="grid.lead",
    )["dh_peak_shave"]
    assert done["actual_wh"] == 6_000_000
    assert done["actual_vs_planned_bp"] == 7500
    tank = ok(seeded, "dhtank show TNK-01")["dh_storage_tank"]
    assert tank["stored_wh"] == 4_000_000
    supply = report_payload(seeded, "dh_supply_report", "dhpeakshave report")
    assert supply["executed_peak_shaves"] == 1
    assert supply["peak_shaved_wh"] == 6_000_000
    assert supply["open_peak_shaves"] == 0


def test_network_suspend_and_retire_guards(seeded: Runner) -> None:
    dh_add_network(seeded)
    # Draft may retire directly; a retired network takes no substations.
    ok(seeded, "dhnetwork status DH-01 retired")
    assert (
        err(
            seeded,
            "dhsubstation add SS-01 --network DH-01 --name X --kind customer"
            " --contracted-kw 100 --design-supply-c 85 --design-return-c 55",
        )
        == "network_retired"
    )
    assert err_status(seeded, "dhnetwork show DH-99")[1] == "heat_network_not_found"
    assert err_status(seeded, "dhnetwork status DH-01 active")[1] == "bad_transition"
