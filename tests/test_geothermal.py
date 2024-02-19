"""Geothermal plants, wells, reservoir readings and brine samples."""

from __future__ import annotations

from tests.conftest import Runner, entity_factory, err, err_status, ok

add_plant = entity_factory(
    ("geoplant", "add"),
    {
        "--site": "SITE-01",
        "--name": "Plant1",
        "--kind": "flash",
        "--rated-kw": "10000",
        "--thermal-capacity-kw": "80000",
        "--design-flow-kg-s": "100",
        "--reinjection-target-percent": "95",
        "--min-pressure-bar": "20",
        "--max-silica-mg-l": "500",
        "--scaling-limit": "0.5",
    },
    "geo_plant",
    "GP-01",
)
add_well = entity_factory(
    ("geowell", "add"),
    {
        "--plant": "GP-01",
        "--kind": "production",
        "--depth-m": "2000",
        "--max-flow-kg-s": "60",
        "--design-temp-c": "250",
    },
    "geo_well",
    "PW-01",
)
add_reading = entity_factory(
    ("georeading", "add"),
    {
        "--well": "PW-01",
        "--read-at": "2026-03-01T00:00:00Z",
        "--pressure-bar": "40",
        "--temp-c": "245",
        "--flow-kg-s": "55",
        "--enthalpy-kj-kg": "1000",
    },
    "geo_reservoir_reading",
    "RD-01",
)
add_brine = entity_factory(
    ("geobrine", "add"),
    {
        "--well": "PW-01",
        "--sampled-on": "2026-03-02",
        "--ph": "6.5",
        "--silica-mg-l": "300",
        "--chloride-mg-l": "1000",
        "--tds-mg-l": "5000",
        "--scaling-index": "0.2",
    },
    "geo_brine_sample",
    "BR-01",
)


def complete_well(run: Runner, code: str, **over: str) -> dict:  # type: ignore[type-arg]
    add_well(run, code, **over)
    ok(run, f"geowell status {code} drilling --on 2026-01-01")
    return ok(run, f"geowell status {code} completed --on 2026-02-01", actor="geo.lead")["geo_well"]


def active_plant(run: Runner) -> dict:  # type: ignore[type-arg]
    plant = add_plant(run)
    assert plant["status"] == "draft" and plant["rated_power_w"] == 10_000_000
    complete_well(run, "PW-01")
    complete_well(run, "IW-01", **{"--kind": "injection"})
    complete_well(run, "MW-01", **{"--kind": "monitoring", "--max-flow-kg-s": "0"})
    active = ok(run, "geoplant status GP-01 active")["geo_plant"]
    assert active["well_count"] == 3
    ok(run, "geowell status PW-01 active")
    ok(run, "geowell status IW-01 active")
    return ok(run, "geoplant show GP-01")["geo_plant"]


def test_plant_activation_needs_production_and_injection(seeded: Runner) -> None:
    add_plant(seeded)
    assert err(seeded, "geoplant status GP-01 active") == "no_production_well"
    complete_well(seeded, "PW-01")
    assert err(seeded, "geoplant status GP-01 active") == "no_injection_well"
    complete_well(seeded, "IW-01", **{"--kind": "injection"})
    plant = ok(seeded, "geoplant status GP-01 active")["geo_plant"]
    assert plant["status"] == "active" and plant["production_flow_share_bp"] == 0
    assert err(seeded, "geoplant status GP-01 active") == "already_in_status"
    assert err(seeded, "geoplant status GP-01 draft") == "bad_transition"


def test_plant_validation_and_duplicates(seeded: Runner) -> None:
    status, code = err_status(
        seeded,
        "geoplant add GP-02 --site SITE-01 --name Bad --kind flash --rated-kw 90000"
        " --thermal-capacity-kw 80000 --design-flow-kg-s 100"
        " --reinjection-target-percent 95 --min-pressure-bar 20"
        " --max-silica-mg-l 500 --scaling-limit 0.5",
    )
    assert (status, code) == (2, "efficiency_impossible")
    add_plant(seeded)
    status, code = err_status(
        seeded,
        "geoplant add GP-01 --site SITE-01 --name Again --kind binary --rated-kw 1"
        " --thermal-capacity-kw 10 --design-flow-kg-s 10"
        " --reinjection-target-percent 90 --min-pressure-bar 10"
        " --max-silica-mg-l 100 --scaling-limit 0",
    )
    assert (status, code) == (1, "duplicate_code")
    assert err_status(seeded, "geoplant show GP-99") == (1, "geothermal_plant_not_found")
    assert err_status(seeded, "geoplant show bad") == (2, "bad_code")


def test_well_flow_guards_and_design_cap(seeded: Runner) -> None:
    add_plant(seeded)
    status, code = err_status(
        seeded,
        "geowell add MW-01 --plant GP-01 --kind monitoring --depth-m 100"
        " --max-flow-kg-s 5 --design-temp-c 200",
    )
    assert (status, code) == (2, "monitoring_flow")
    status, code = err_status(
        seeded,
        "geowell add PW-09 --plant GP-01 --kind production --depth-m 100"
        " --max-flow-kg-s 101 --design-temp-c 200",
    )
    assert (status, code) == (2, "well_exceeds_design_flow")
    complete_well(seeded, "PW-01")
    complete_well(seeded, "PW-02", **{"--max-flow-kg-s": "50"})
    complete_well(seeded, "IW-01", **{"--kind": "injection"})
    ok(seeded, "geoplant status GP-01 active")
    ok(seeded, "geowell status PW-01 active")
    # 60 + 50 kg/s of production would exceed the 100 kg/s design flow.
    assert err(seeded, "geowell status PW-02 active") == "design_flow_exceeded"
    plant = ok(seeded, "geoplant show GP-01")["geo_plant"]
    assert plant["production_flow_share_bp"] == 6000


def test_well_completion_is_second_person(seeded: Runner) -> None:
    add_plant(seeded)
    add_well(seeded)
    assert err(seeded, "geowell status PW-01 completed") == "bad_transition"
    ok(seeded, "geowell status PW-01 drilling --on 2026-01-10")
    assert err(seeded, "geowell status PW-01 completed --on 2026-02-01") == (
        "segregation_of_duties"
    )
    status, code = err_status(
        seeded, "geowell status PW-01 completed --on 2026-01-01", actor="geo.lead"
    )
    assert (status, code) == (2, "completed_before_drilled")
    well = ok(seeded, "geowell status PW-01 completed --on 2026-02-01", actor="geo.lead")[
        "geo_well"
    ]
    assert well["completed_on"] == "2026-02-01"
    # Workover state is not reachable directly.
    assert err(seeded, "geowell status PW-01 workover") == "bad_transition"


def test_reading_lifecycle_and_guards(seeded: Runner) -> None:
    active_plant(seeded)
    reading = add_reading(seeded)
    assert reading["flow_utilisation_bp"] == 9167
    assert reading["below_min_pressure"] is False
    assert err(seeded, "georeading status RD-01 verified") == "segregation_of_duties"
    verified = ok(seeded, "georeading status RD-01 verified", actor="geo.lead")[
        "geo_reservoir_reading"
    ]
    assert verified["verified_by"] == "geo.lead"
    well = ok(seeded, "geowell show PW-01")["geo_well"]
    assert well["latest_pressure_milli_bar"] == 40000
    assert well["verified_reading_count"] == 1
    # Same instant again, flow above well maximum, monitoring flow.
    status, code = err_status(
        seeded,
        "georeading add RD-02 --well PW-01 --read-at 2026-03-01T00:00:00Z"
        " --pressure-bar 39 --temp-c 244 --flow-kg-s 50 --enthalpy-kj-kg 990",
    )
    assert (status, code) == (1, "reading_duplicate_instant")
    status, code = err_status(
        seeded,
        "georeading add RD-03 --well PW-01 --read-at 2026-04-01T00:00:00Z"
        " --pressure-bar 39 --temp-c 244 --flow-kg-s 61 --enthalpy-kj-kg 990",
    )
    assert (status, code) == (2, "flow_exceeds_max")
    status, code = err_status(
        seeded,
        "georeading add RD-04 --well MW-01 --read-at 2026-04-01T00:00:00Z"
        " --pressure-bar 39 --temp-c 244 --flow-kg-s 1 --enthalpy-kj-kg 990",
    )
    assert (status, code) == (2, "monitoring_flow")
    low = add_reading(
        seeded,
        "RD-05",
        **{"--read-at": "2026-05-01T00:00:00Z", "--pressure-bar": "15"},
    )
    assert low["below_min_pressure"] is True and low["pressure_margin_milli_bar"] == -5000


def test_brine_scaling_risk_bands(seeded: Runner) -> None:
    active_plant(seeded)
    sample = add_brine(seeded)
    assert sample["scaling_risk"] == "low" and sample["silica_share_bp"] == 6000
    moderate = add_brine(seeded, "BR-02", **{"--scaling-index": "0.4"})
    assert moderate["scaling_risk"] == "moderate"
    high = add_brine(seeded, "BR-03", **{"--silica-mg-l": "600", "--tds-mg-l": "6000"})
    assert high["scaling_risk"] == "high" and high["silica_exceeds_limit"] is True
    assert err(seeded, "geobrine status BR-01 verified") == "segregation_of_duties"
    ok(seeded, "geobrine status BR-01 verified --on 2026-03-03", actor="lab.lead")
    status, code = err_status(
        seeded,
        "geobrine add BR-04 --well PW-01 --sampled-on 2026-03-04 --ph 6"
        " --silica-mg-l 300 --chloride-mg-l 1000 --tds-mg-l 1000 --scaling-index 0",
    )
    assert (status, code) == (2, "tds_below_components")
    status, code = err_status(
        seeded,
        "geobrine add BR-05 --well MW-01 --sampled-on 2026-03-04 --ph 6"
        " --silica-mg-l 100 --chloride-mg-l 100 --tds-mg-l 1000 --scaling-index 0",
    )
    assert (status, code) == (1, "brine_on_monitoring_well")
    listed = ok(seeded, "geobrine list --well PW-01")["geo_brine_samples"]
    assert [s["code"] for s in listed] == ["BR-01", "BR-02", "BR-03"]


def test_plant_retire_guards(seeded: Runner) -> None:
    active_plant(seeded)
    assert err(seeded, "geoplant status GP-01 retired") == "plant_wells_active"
    ok(seeded, "geowell status PW-01 shut_in")
    ok(seeded, "geowell status IW-01 shut_in")
    plant = ok(seeded, "geoplant status GP-01 retired")["geo_plant"]
    assert plant["status"] == "retired"
    status, code = err_status(
        seeded,
        "geowell add PW-09 --plant GP-01 --kind production --depth-m 100"
        " --max-flow-kg-s 10 --design-temp-c 200",
    )
    assert (status, code) == (1, "plant_retired")


def test_monitoring_input_ranges(seeded: Runner) -> None:
    active_plant(seeded)
    assert (
        err(
            seeded,
            "georeading add RD-01 --well PW-01 --read-at 2026-03-01T00:00:00Z"
            " --pressure-bar 40 --temp-c 401 --flow-kg-s 55 --enthalpy-kj-kg 1000",
        )
        == "temp_out_of_range"
    )
    base = "geobrine add BR-01 --well PW-01 --sampled-on 2026-03-02"
    assert (
        err(
            seeded,
            f"{base} --ph 15 --silica-mg-l 300 --chloride-mg-l 1000"
            " --tds-mg-l 5000 --scaling-index 0.2",
        )
        == "ph_out_of_range"
    )
    assert (
        err(
            seeded,
            f"{base} --ph 6.5 --silica-mg-l 300 --chloride-mg-l 1000"
            " --tds-mg-l 1000 --scaling-index 0.2",
        )
        == "tds_below_components"
    )
    assert (
        err(
            seeded,
            f"{base} --ph 6.5 --silica-mg-l 300 --chloride-mg-l 1000"
            " --tds-mg-l 5000 --scaling-index 6",
        )
        == "scaling_out_of_range"
    )
    assert ok(seeded, "geobrine list")["count"] == 0


def test_monitoring_needs_completed_well(seeded: Runner) -> None:
    add_plant(seeded)
    add_well(seeded)  # planned, not completed
    assert (
        err(
            seeded,
            "georeading add RD-01 --well PW-01 --read-at 2026-03-01T00:00:00Z"
            " --pressure-bar 40 --temp-c 245 --flow-kg-s 55 --enthalpy-kj-kg 1000",
        )
        == "well_not_completed"
    )


def test_monitoring_verify_timing_and_void(seeded: Runner) -> None:
    active_plant(seeded)
    add_reading(seeded)
    assert (
        err(
            seeded,
            "georeading status RD-01 verified --at 2026-02-01T00:00:00Z",
            actor="geo.lead",
        )
        == "verified_before_read"
    )
    voided = ok(seeded, "georeading status RD-01 void")["geo_reservoir_reading"]
    assert voided["status"] == "void" and voided["verified_by"] is None
    add_brine(seeded)
    assert (
        err(seeded, "geobrine status BR-01 verified --on 2026-03-01", actor="geo.lead")
        == "verified_before_sampled"
    )
    voided = ok(seeded, "geobrine status BR-01 void")["geo_brine_sample"]
    assert voided["status"] == "void" and voided["verified_by"] is None
