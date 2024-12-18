"""Hybrid plants and components: shared interconnection enrolment."""

from __future__ import annotations

from tests.conftest import Runner, err, ok

PLANT = (
    "hybplant add {code} --site {site} --name NorthHybrid --poi-name POI-North"
    " --interconnection-limit-kw {limit} --allocation-method {method}"
)


def add_wind(run: Runner, code: str = "WT-01", rated: str = "500") -> None:
    ok(
        run,
        f"asset add {code} --site SITE-01 --kind wind_turbine --name Turbine --rated-kw {rated}",
    )
    ok(run, f"asset status {code} installed")
    ok(run, f"asset status {code} operating")


def add_plant(
    run: Runner, code: str = "HYB-01", limit: str = "800", method: str = "pro_rata"
) -> dict:  # type: ignore[type-arg]
    return ok(run, PLANT.format(code=code, site="SITE-01", limit=limit, method=method))["hyb_plant"]


def enrol(run: Runner, code: str, asset: str, plant: str = "HYB-01") -> dict:  # type: ignore[type-arg]
    return ok(run, f"hybcomponent add {code} --plant {plant} --asset {asset}")["hyb_component"]


def active_plant(run: Runner, method: str = "pro_rata", limit: str = "800") -> dict:  # type: ignore[type-arg]
    """Seeded 500 kW solar + 500 kW wind behind an 800 kW limit."""
    add_wind(run)
    add_plant(run, limit=limit, method=method)
    enrol(run, "CMP-PV", "PV-01")
    enrol(run, "CMP-WT", "WT-01")
    ok(run, "hybcomponent status CMP-PV active")
    ok(run, "hybcomponent status CMP-WT active")
    return ok(run, "hybplant status HYB-01 active")["hyb_plant"]


def test_plant_activation_derives_oversizing(seeded: Runner) -> None:
    plant = active_plant(seeded)
    assert plant["status"] == "active" and plant["site"] == "SITE-01"
    assert plant["solar_capacity_w"] == 500_000 and plant["wind_capacity_w"] == 500_000
    assert plant["nameplate_w"] == 1_000_000 and plant["headroom_w"] == -200_000
    assert plant["oversize_bp"] == 12_500 and plant["solar_share_bp"] == 5000
    component = ok(seeded, "hybcomponent show CMP-PV")["hyb_component"]
    assert component["technology"] == "solar" and component["nameplate_w"] == 500_000
    assert component["share_of_nameplate_bp"] == 5000
    listed = ok(seeded, "hybcomponent list --plant HYB-01 --technology wind")["hyb_components"]
    assert [row["code"] for row in listed] == ["CMP-WT"]
    plants = ok(seeded, "hybplant list --site SITE-01 --status active")["hyb_plants"]
    assert [row["code"] for row in plants] == ["HYB-01"]


def test_plant_requires_hybrid_site_and_grid_headroom(seeded: Runner) -> None:
    ok(seeded, "site add SITE-02 --name SouthField --kind solar --grid-limit-kw 500")
    assert (
        err(seeded, PLANT.format(code="HYB-02", site="SITE-02", limit="400", method="equal"))
        == "site_not_hybrid"
    )
    assert (
        err(seeded, PLANT.format(code="HYB-01", site="SITE-01", limit="1001", method="equal"))
        == "limit_exceeds_grid_limit"
    )
    add_plant(seeded)
    assert (
        err(seeded, PLANT.format(code="HYB-02", site="SITE-01", limit="700", method="equal"))
        == "plant_exists_for_site"
    )
    assert (
        err(seeded, PLANT.format(code="HYB-01", site="SITE-01", limit="700", method="equal"))
        == "plant_exists_for_site"
    )


def test_activation_needs_both_technologies_and_nameplate(seeded: Runner) -> None:
    add_wind(seeded)
    add_plant(seeded, limit="1000")
    enrol(seeded, "CMP-PV", "PV-01")
    ok(seeded, "hybcomponent status CMP-PV active")
    assert err(seeded, "hybplant status HYB-01 active") == "plant_missing_technology"
    enrol(seeded, "CMP-WT", "WT-01")
    ok(seeded, "hybcomponent status CMP-WT active")
    # 1000 kW limit against 1000 kW nameplate activates exactly.
    assert ok(seeded, "hybplant status HYB-01 active")["hyb_plant"]["oversize_bp"] == 10_000
    # The only active wind component cannot leave an active plant.
    assert err(seeded, "hybcomponent status CMP-WT suspended") == "component_last_of_technology"
    assert err(seeded, "hybplant status HYB-01 retired") == "plant_components_live"


def test_component_enrolment_rules(seeded: Runner) -> None:
    add_wind(seeded)
    add_plant(seeded)
    assert err(seeded, "hybcomponent add CMP-BAT --plant HYB-01 --asset BAT-01") == (
        "asset_not_generation"
    )
    ok(seeded, "site add SITE-02 --name SouthField --kind hybrid --grid-limit-kw 500")
    ok(
        seeded,
        "asset add PV-02 --site SITE-02 --kind solar_array --name FarArray --rated-kw 100",
    )
    assert err(seeded, "hybcomponent add CMP-FAR --plant HYB-01 --asset PV-02") == (
        "asset_wrong_site"
    )
    enrol(seeded, "CMP-PV", "PV-01")
    assert err(seeded, "hybcomponent add CMP-PV2 --plant HYB-01 --asset PV-01") == (
        "asset_already_enrolled"
    )
    assert err(seeded, "hybcomponent add CMP-XX --plant HYB-99 --asset WT-01") == (
        "hybrid_plant_not_found"
    )
    # Retiring the component frees the asset for re-enrolment.
    ok(seeded, "hybcomponent status CMP-PV retired")
    assert enrol(seeded, "CMP-PV2", "PV-01")["status"] == "draft"


def test_plant_lifecycle_and_retirement(seeded: Runner) -> None:
    active_plant(seeded)
    assert err(seeded, "hybplant status HYB-01 draft") == "bad_transition"
    ok(seeded, "hybplant status HYB-01 suspended")
    ok(seeded, "hybplant status HYB-01 active")
    ok(seeded, "hybplant status HYB-01 suspended")
    ok(seeded, "hybcomponent status CMP-PV retired")
    ok(seeded, "hybcomponent status CMP-WT retired")
    retired = ok(seeded, "hybplant status HYB-01 retired")["hyb_plant"]
    assert retired["status"] == "retired" and retired["nameplate_w"] == 0
    # A retired plant frees the site for a successor plant.
    assert add_plant(seeded, code="HYB-02")["status"] == "draft"
