"""Solar thermal district plants and collectors: envelope and gates."""

from __future__ import annotations

from tests.conftest import Runner, err, ok

PLANT = (
    "sdtplant add {code} --site SITE-01 --name SolarDistrict"
    " --design-supply-c {supply} --design-return-c {return_c}"
    " --peak-demand-kw {peak} --annual-demand-kwh {annual}"
    " --target-solar-percent {target} --storage-medium {medium}"
    " --storage-capacity-kwh {storage} --backup-capacity-kw {backup}"
    " --starts-on {starts}{network}"
)
COLLECTOR = (
    "sdtcoll add {code} --plant {plant} --kind {kind}"
    " --aperture-m2 {aperture} --rated-kw {rated} --tilt-deg {tilt}"
    " --azimuth-deg {azimuth} --efficiency-percent {efficiency}"
)


def _plant_fields(**over: str) -> dict[str, str]:
    fields = {
        "code": "SDT-01",
        "supply": "85",
        "return_c": "45",
        "peak": "5000",
        "annual": "20000000",
        "target": "50",
        "medium": "pit",
        "storage": "2000000",
        "backup": "3000",
        "starts": "2026-01-01",
        "network": " --network-ref DH-NET-7",
    }
    fields.update(over)
    return fields


def add_plant(run: Runner, code: str = "SDT-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, PLANT.format(**_plant_fields(code=code, **over)))["sdt_plant"]


def _collector_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "plant": "SDT-01",
        "kind": "flat_plate",
        "aperture": "20000",
        "rated": "10000",
        "tilt": "35",
        "azimuth": "180",
        "efficiency": "60",
    }
    fields.update(over)
    return fields


def add_collector(run: Runner, code: str = "COLL-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, COLLECTOR.format(**_collector_fields(code, **over)))["sdt_collector"]


def operating(run: Runner) -> dict:  # type: ignore[type-arg]
    """An approved, operating plant with one operating collector."""
    add_plant(run)
    add_collector(run)
    ok(run, "sdtplant status SDT-01 approved --on 2026-01-10", actor="chief.engineer")
    ok(run, "sdtcoll status COLL-01 installed")
    ok(run, "sdtcoll status COLL-01 operating --on 2026-02-01", actor="chief.engineer")
    return ok(run, "sdtplant status SDT-01 operating --on 2026-02-02")["sdt_plant"]


def test_plant_envelope_derived_figures(seeded: Runner) -> None:
    plant = add_plant(seeded)
    assert plant["status"] == "draft"
    assert plant["design_delta_tenths_c"] == 400
    assert plant["target_solar_wh"] == 10_000_000_000
    assert plant["load_factor_bp"] == 4566
    assert plant["storage_hours_at_peak"] == 400
    assert plant["backup_cover_bp"] == 6000
    assert plant["collector_cover_bp"] == 0
    assert plant["achieved_solar_fraction_bp"] is None
    assert plant["solar_fraction_gap_bp"] is None
    collector = add_collector(seeded)
    assert collector["specific_power_w_m2"] == 500
    assert collector["peak_cover_bp"] == 20_000
    plant = ok(seeded, "sdtplant show SDT-01")["sdt_plant"]
    assert plant["collectors"] == 1
    assert plant["aperture_milli_m2"] == 20_000_000
    assert plant["collector_rated_w"] == 10_000_000
    assert plant["collector_cover_bp"] == 20_000


def test_plant_validation_bands(seeded: Runner) -> None:
    assert (
        err(seeded, PLANT.format(**_plant_fields(supply="50", return_c="45")))
        == "sdt_supply_delta_too_small"
    )
    assert (
        err(seeded, PLANT.format(**_plant_fields(supply="130")))
        == "sdt_supply_temp_out_of_range"
    )
    assert (
        err(seeded, PLANT.format(**_plant_fields(annual="50000000")))
        == "sdt_annual_above_peak"
    )
    assert (
        err(seeded, PLANT.format(**_plant_fields(target="99")))
        == "sdt_target_fraction_out_of_range"
    )


def test_approval_gates_and_segregation(seeded: Runner) -> None:
    add_plant(seeded, network="")
    assert (
        err(seeded, "sdtplant status SDT-01 approved", actor="chief.engineer")
        == "sdt_network_ref_missing"
    )
    add_plant(seeded, code="SDT-02")
    assert (
        err(seeded, "sdtplant status SDT-02 approved", actor="chief.engineer")
        == "sdt_field_incomplete"
    )
    add_collector(seeded, plant="SDT-02", aperture="2000", rated="1000")
    # Field 1000 kW + backup 3000 kW does not cover 5000 kW peak.
    assert (
        err(seeded, "sdtplant status SDT-02 approved", actor="chief.engineer")
        == "sdt_peak_not_covered"
    )
    add_collector(seeded, code="COLL-02", plant="SDT-02", aperture="4000", rated="2000")
    assert err(seeded, "sdtplant status SDT-02 approved") == "segregation_of_duties"
    plant = ok(seeded, "sdtplant status SDT-02 approved --on 2026-01-10", actor="chief.engineer")[
        "sdt_plant"
    ]
    assert plant["status"] == "approved" and plant["approved_by"] == "chief.engineer"
    # Operating needs an operating collector first.
    assert err(seeded, "sdtplant status SDT-02 operating") == "sdt_no_operating_collector"


def test_storage_too_small_blocks_approval(seeded: Runner) -> None:
    # Target solar heat is 10 GWh; a 400 MWh store is under a twentieth.
    add_plant(seeded, storage="400000")
    add_collector(seeded)
    assert (
        err(seeded, "sdtplant status SDT-01 approved", actor="chief.engineer")
        == "sdt_storage_too_small"
    )


def test_collector_bands_and_field_cap(seeded: Runner) -> None:
    add_plant(seeded)
    assert (
        err(seeded, COLLECTOR.format(**_collector_fields("COLL-X", aperture="1000", rated="10000")))
        == "sdt_specific_power_out_of_band"
    )
    assert (
        err(seeded, COLLECTOR.format(**_collector_fields("COLL-X", tilt="95")))
        == "sdt_tilt_out_of_range"
    )
    assert (
        err(seeded, COLLECTOR.format(**_collector_fields("COLL-X", efficiency="90")))
        == "sdt_efficiency_out_of_range"
    )
    add_collector(seeded)
    # The live field already rates twice peak demand; one more array
    # of any size breaks the cap.
    assert (
        err(
            seeded,
            COLLECTOR.format(
                **_collector_fields("COLL-02", aperture="2000", rated="1000")
            ),
        )
        == "sdt_field_above_peak_cap"
    )


def test_collector_commissioning_is_second_person(seeded: Runner) -> None:
    plant = operating(seeded)
    assert plant["status"] == "operating"
    assert plant["operating_collectors"] == 1
    collector = ok(seeded, "sdtcoll show COLL-01")["sdt_collector"]
    assert collector["commissioned_by"] == "chief.engineer"
    assert collector["commissioned_on"] == "2026-02-01"
    # Retiring the plant is blocked while the collector operates.
    assert (
        err(seeded, "sdtplant status SDT-01 retired --on 2026-03-01", actor="chief.engineer")
        == "sdt_collectors_operating"
    )
    ok(seeded, "sdtcoll status COLL-01 maintenance")
    ok(seeded, "sdtcoll status COLL-01 retired")
    plant = ok(
        seeded, "sdtplant status SDT-01 retired --on 2026-03-01", actor="chief.engineer"
    )["sdt_plant"]
    assert plant["status"] == "retired" and plant["retired_by"] == "chief.engineer"
    # A retired plant takes no new collectors.
    assert (
        err(seeded, COLLECTOR.format(**_collector_fields("COLL-09", aperture="2000", rated="1000")))
        == "sdt_plant_closed"
    )


def test_list_filters(seeded: Runner) -> None:
    operating(seeded)
    plants = ok(seeded, "sdtplant list --site SITE-01 --status operating")["sdt_plants"]
    assert [row["code"] for row in plants] == ["SDT-01"]
    collectors = ok(seeded, "sdtcoll list --plant SDT-01 --kind flat_plate")["sdt_collectors"]
    assert [row["code"] for row in collectors] == ["COLL-01"]
    assert ok(seeded, "sdtcoll list --status maintenance")["sdt_collectors"] == []
