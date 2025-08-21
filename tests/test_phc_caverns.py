"""Pumped-hydro caverns and units: bands, head physics, flow caps."""

from __future__ import annotations

from tests.conftest import Runner, err, ok

CAVERN = (
    "phccavern add {code} --site {site} --name {name} --geology {geology}"
    " --head-m {head} --usable-volume-m3 {usable} --dead-volume-m3 {dead}"
    " --initial-volume-m3 {initial} --min-level-percent {min_level}"
    " --max-level-percent {max_level} --max-flow-m3s {flow}"
    " --depth-m {depth} --seepage-limit-m3-day {seepage}{commissioned}"
)
UNIT = (
    "phcunit add {code} --cavern {cavern} --name {name} --kind {kind}"
    " --rated-power-kw {rated} --pump-power-kw {pump}"
    " --max-flow-m3s {flow} --pump-efficiency-percent {pump_eff}"
    " --turbine-efficiency-percent {turbine_eff}{commissioned}"
)


def add_cavern(run: Runner, code: str = "CAV-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "code": code,
        "site": "SITE-01",
        "name": "NorthCavern",
        "geology": "granite",
        "head": "400",
        "usable": "2000000",
        "dead": "100000",
        "initial": "1000000",
        "min_level": "10",
        "max_level": "90",
        "flow": "120",
        "depth": "450",
        "seepage": "50",
        "commissioned": " --commissioned-on 2026-01-01",
    }
    fields.update(over)
    return ok(run, CAVERN.format(**fields))["phc_cavern"]


def active_cavern(run: Runner, code: str = "CAV-01", **over: str) -> None:
    add_cavern(run, code=code, **over)
    ok(run, f"phccavern status {code} active")


def add_unit(run: Runner, code: str = "UNIT-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "code": code,
        "cavern": "CAV-01",
        "name": "UnitOne",
        "kind": "reversible_francis",
        "rated": "150000",
        "pump": "230000",
        "flow": "50",
        "pump_eff": "88",
        "turbine_eff": "90",
        "commissioned": " --commissioned-on 2026-01-02",
    }
    fields.update(over)
    return ok(run, UNIT.format(**fields))["phc_unit"]


def active_unit(run: Runner, code: str = "UNIT-01", **over: str) -> None:
    add_unit(run, code=code, **over)
    ok(run, f"phcunit status {code} active")


def operating_cavern(run: Runner) -> None:
    active_cavern(run)
    active_unit(run)


def test_cavern_derivations_from_head_and_band(seeded: Runner) -> None:
    cavern = add_cavern(seeded)
    assert cavern["status"] == "draft" and cavern["site"] == "SITE-01"
    assert cavern["total_volume_m3"] == 2_100_000
    assert cavern["min_volume_m3"] == 200_000 and cavern["max_volume_m3"] == 1_800_000
    assert cavern["operating_volume_m3"] == 1_600_000
    assert cavern["current_volume_m3"] == 1_000_000 and cavern["fill_bp"] == 5000
    assert cavern["within_band"] is True
    assert cavern["headroom_m3"] == 800_000 and cavern["available_m3"] == 800_000
    # 1,000,000 m3 under 400 m of head is 1,090 MWh of potential.
    assert cavern["potential_wh"] == 1_090_000_000
    assert cavern["operating_potential_wh"] == 1_744_000_000
    assert cavern["hydrostatic_kpa"] == 4415 and cavern["fill_milli_hours"] == 4630
    listed = ok(seeded, "phccavern list --site SITE-01 --geology granite")
    assert [row["code"] for row in listed["phc_caverns"]] == ["CAV-01"]
    assert err(seeded, "phccavern show CAV-99") == "phc_cavern_not_found"


def test_cavern_band_seepage_and_flow_guards(seeded: Runner) -> None:
    assert err(seeded, CAVERN.format(**_cavern_fields(initial="100000"))) == (
        "phc_initial_outside_band"
    )
    assert err(seeded, CAVERN.format(**_cavern_fields(min_level="90", max_level="10"))) == (
        "phc_level_band_inverted"
    )
    # One percent of usable volume per day is 20,000 m3; 20,001 is too wide.
    assert err(seeded, CAVERN.format(**_cavern_fields(seepage="20001"))) == (
        "phc_seepage_limit_too_wide"
    )
    assert err(seeded, CAVERN.format(**_cavern_fields(flow="600"))) == (
        "phc_flow_too_wide_for_volume"
    )
    assert err(seeded, CAVERN.format(**_cavern_fields(dead="2000001"))) == "phc_dead_above_usable"


def _cavern_fields(**over: str) -> dict[str, str]:
    fields = {
        "code": "CAV-01",
        "site": "SITE-01",
        "name": "NorthCavern",
        "geology": "granite",
        "head": "400",
        "usable": "2000000",
        "dead": "100000",
        "initial": "1000000",
        "min_level": "10",
        "max_level": "90",
        "flow": "120",
        "depth": "450",
        "seepage": "50",
        "commissioned": " --commissioned-on 2026-01-01",
    }
    fields.update(over)
    return fields


def test_cavern_activation_and_retirement_guards(seeded: Runner) -> None:
    add_cavern(seeded, commissioned="")
    assert err(seeded, "phccavern status CAV-01 active") == "phc_cavern_not_commissioned"
    active_cavern(seeded, code="CAV-02")
    active_unit(seeded, cavern="CAV-02")
    # An active unit blocks cavern retirement.
    assert err(seeded, "phccavern status CAV-02 retired") == "phc_cavern_units_active"
    ok(seeded, "phcunit status UNIT-01 retired")
    ok(seeded, "phccavern status CAV-02 retired")
    assert err(seeded, "phccavern status CAV-02 active") != ""


def test_unit_nameplate_checked_against_head(seeded: Runner) -> None:
    active_cavern(seeded)
    unit = add_unit(seeded)
    # rho*g*Q*H at 50 m3/s and 400 m is 196.2 MW before efficiency.
    assert unit["hydraulic_power_w"] == 196_200_000
    assert unit["turbine_power_w"] == 176_580_000
    assert unit["round_trip_bp"] == 7920 and unit["flow_share_bp"] == 4167
    assert unit["rated_share_bp"] == 8495
    # 180 MW rated beats the 176.58 MW the water can deliver.
    assert err(seeded, UNIT.format(**_unit_fields(code="UNIT-02", rated="180000"))) == (
        "phc_rated_above_hydraulic"
    )
    # 200 MW of pump cannot lift 50 m3/s against 400 m at 88 percent.
    assert err(seeded, UNIT.format(**_unit_fields(code="UNIT-02", pump="200000"))) == (
        "phc_pump_below_hydraulic"
    )
    assert err(seeded, UNIT.format(**_unit_fields(code="UNIT-02", flow="121"))) == (
        "phc_unit_flow_above_cavern"
    )
    early = _unit_fields(code="UNIT-02", commissioned=" --commissioned-on 2025-12-31")
    assert err(seeded, UNIT.format(**early)) == "phc_unit_before_cavern"


def _unit_fields(**over: str) -> dict[str, str]:
    fields = {
        "code": "UNIT-01",
        "cavern": "CAV-01",
        "name": "UnitOne",
        "kind": "reversible_francis",
        "rated": "150000",
        "pump": "230000",
        "flow": "50",
        "pump_eff": "88",
        "turbine_eff": "90",
        "commissioned": " --commissioned-on 2026-01-02",
    }
    fields.update(over)
    return fields


def test_unit_activation_flow_aggregate(seeded: Runner) -> None:
    operating_cavern(seeded)
    # A second, larger unit fits alone but not beside the first:
    # 50 + 80 m3/s exceeds the cavern maximum of 120 m3/s.
    add_unit(
        seeded,
        code="UNIT-02",
        name="UnitTwo",
        rated="250000",
        pump="370000",
        flow="80",
    )
    assert err(seeded, "phcunit status UNIT-02 active") == "phc_active_flow_above_cavern"
    ok(seeded, "phcunit status UNIT-01 maintenance")
    ok(seeded, "phcunit status UNIT-02 active")
    cavern = ok(seeded, "phccavern show CAV-01")["phc_cavern"]
    assert cavern["active_units"] == 1
    assert cavern["active_flow_milli_m3s"] == 80_000
    listed = ok(seeded, "phcunit list --cavern CAV-01 --status active")
    assert [row["code"] for row in listed["phc_units"]] == ["UNIT-02"]


def test_unit_activation_needs_active_cavern(seeded: Runner) -> None:
    add_cavern(seeded)
    add_unit(seeded, commissioned="")
    assert err(seeded, "phcunit status UNIT-01 active") == "phc_unit_not_commissioned"
    add_unit(seeded, code="UNIT-02", name="UnitTwo")
    assert err(seeded, "phcunit status UNIT-02 active") == "phc_cavern_not_active"
