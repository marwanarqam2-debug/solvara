"""CSP plants, heliostat fields, receivers and thermal storage."""

from __future__ import annotations

from tests.conftest import Runner, entity_factory, err, err_status, ok

add_plant = entity_factory(
    ("cspplant", "add"),
    {
        "--site": "SITE-01",
        "--name": "Tower1",
        "--technology": "tower",
        "--rated-kw": "50000",
        "--thermal-capacity-kw": "150000",
        "--aperture-m2": "500000",
        "--design-dni-w-m2": "900",
        "--cold-temp-c": "290",
        "--hot-temp-c": "565",
        "--min-load-percent": "10",
    },
    "csp_plant",
    "CSP-01",
)
add_field = entity_factory(
    ("heliofield", "add"),
    {
        "--plant": "CSP-01",
        "--mirror-count": "10000",
        "--mirror-area-m2": "40",
        "--reflectivity-target-percent": "94",
        "--wash-interval-days": "30",
    },
    "heliostat_field",
    "HF-01",
)
add_receiver = entity_factory(
    ("cspreceiver", "add"),
    {
        "--plant": "CSP-01",
        "--kind": "external",
        "--rated-thermal-kw": "150000",
        "--max-temp-c": "600",
        "--efficiency-percent": "90",
    },
    "csp_receiver",
    "REC-01",
)
add_storage = entity_factory(
    ("thermalstorage", "add"),
    {
        "--plant": "CSP-01",
        "--medium": "molten_salt",
        "--capacity-kwh": "500000",
        "--charge-rate-kw": "100000",
        "--discharge-rate-kw": "80000",
        "--hot-tank-kg": "1000000",
        "--cold-tank-kg": "1000000",
    },
    "thermal_storage_unit",
    "TS-01",
)


def operating_plant(run: Runner) -> dict:  # type: ignore[type-arg]
    """CSP-01 operating with active HF-01/REC-01 and active TS-01."""
    plant = add_plant(run)
    assert plant["status"] == "planned" and plant["rated_power_w"] == 50_000_000
    assert plant["design_thermal_w"] == 450_000_000
    field = add_field(run)
    assert field["aperture_milli_m2"] == 400_000_000
    ok(run, "heliofield status HF-01 active")
    add_receiver(run)
    ok(run, "cspreceiver status REC-01 active")
    ok(run, "cspplant status CSP-01 commissioning")
    operating = ok(run, "cspplant status CSP-01 operating")["csp_plant"]
    assert operating["field_count"] == 1 and operating["aperture_used_bp"] == 8000
    assert operating["active_receivers"] == 1
    add_storage(run)
    ok(run, "thermalstorage status TS-01 active")
    return operating


def test_plant_validation_and_lifecycle(seeded: Runner) -> None:
    run = seeded
    status, code = err_status(
        run,
        "cspplant add CSP-X --site SITE-01 --name X --technology tower"
        " --rated-kw 50000 --thermal-capacity-kw 50000 --aperture-m2 1000"
        " --design-dni-w-m2 900 --cold-temp-c 290 --hot-temp-c 565"
        " --min-load-percent 10",
    )
    assert (status, code) == (2, "thermal_not_above_rated")
    assert (
        err(
            run,
            "cspplant add CSP-X --site SITE-01 --name X --technology tower"
            " --rated-kw 50000 --thermal-capacity-kw 150000 --aperture-m2 1000"
            " --design-dni-w-m2 2000 --cold-temp-c 290 --hot-temp-c 565"
            " --min-load-percent 10",
        )
        == "dni_out_of_range"
    )
    assert (
        err(
            run,
            "cspplant add CSP-X --site SITE-01 --name X --technology tower"
            " --rated-kw 50000 --thermal-capacity-kw 150000 --aperture-m2 1000"
            " --design-dni-w-m2 900 --cold-temp-c 565 --hot-temp-c 290"
            " --min-load-percent 10",
        )
        == "hot_not_above_cold"
    )
    add_plant(run)
    # Operating needs an active field and receiver first.
    ok(run, "cspplant status CSP-01 commissioning")
    status, code = err_status(run, "cspplant status CSP-01 operating")
    assert (status, code) == (1, "no_active_field")
    add_field(run)
    ok(run, "heliofield status HF-01 active")
    status, code = err_status(run, "cspplant status CSP-01 operating")
    assert (status, code) == (1, "no_active_receiver")
    add_receiver(run)
    ok(run, "cspreceiver status REC-01 active")
    assert ok(run, "cspplant status CSP-01 operating")["csp_plant"]["status"] == "operating"
    # No-op and illegal moves are conflicts, unknown codes not-found.
    assert err(run, "cspplant status CSP-01 operating") == "already_in_status"
    assert err(run, "cspplant status CSP-01 planned") == "bad_transition"
    status, code = err_status(run, "cspplant show CSP-99")
    assert (status, code) == (1, "csp_plant_not_found")
    # Decommissioning is refused while children are live.
    status, code = err_status(run, "cspplant status CSP-01 decommissioned")
    assert (status, code) == (1, "plant_fields_live")
    listed = ok(run, "cspplant list --site SITE-01 --status operating")
    assert listed["count"] == 1 and listed["csp_plants"][0]["code"] == "CSP-01"
    assert ok(run, "cspplant list --technology trough")["count"] == 0


def test_field_aperture_and_retirement_guards(seeded: Runner) -> None:
    run = seeded
    add_plant(run)
    add_field(run)
    # A second field would push combined aperture past the plant's.
    status, code = err_status(
        run,
        "heliofield add HF-02 --plant CSP-01 --mirror-count 3000"
        " --mirror-area-m2 40 --reflectivity-target-percent 94"
        " --wash-interval-days 30",
    )
    assert (status, code) == (1, "aperture_exceeded")
    assert (
        err(
            run,
            "heliofield add HF-02 --plant CSP-99 --mirror-count 1"
            " --mirror-area-m2 40 --reflectivity-target-percent 94"
            " --wash-interval-days 30",
        )
        == "csp_plant_not_found"
    )
    ok(run, "heliofield status HF-01 active")
    shown = ok(run, "heliofield show HF-01")["heliostat_field"]
    assert shown["latest_reflectivity_bp"] is None and shown["below_target"] is False
    assert shown["open_washes"] == 0 and shown["verified_readings"] == 0
    assert ok(run, "heliofield list --plant CSP-01 --status active")["count"] == 1
    assert ok(run, "heliofield status HF-01 maintenance")["heliostat_field"]["status"] == (
        "maintenance"
    )
    assert ok(run, "heliofield status HF-01 retired")["heliostat_field"]["status"] == "retired"
    # Retired fields take no new mirror work (checked in ops tests);
    # a fresh field fits once the retired aperture is released.
    add_field(run, "HF-02")
    assert ok(run, "heliofield list --plant CSP-01")["count"] == 2


def test_receiver_and_storage_guards(seeded: Runner) -> None:
    run = seeded
    add_plant(run)
    status, code = err_status(
        run,
        "cspreceiver add REC-X --plant CSP-01 --kind external"
        " --rated-thermal-kw 200000 --max-temp-c 600 --efficiency-percent 90",
    )
    assert (status, code) == (1, "receiver_above_plant_thermal")
    status, code = err_status(
        run,
        "cspreceiver add REC-X --plant CSP-01 --kind external"
        " --rated-thermal-kw 100000 --max-temp-c 500 --efficiency-percent 90",
    )
    assert (status, code) == (1, "receiver_below_hot_loop")
    # Molten salt needs both tanks; other media must not claim them.
    assert (
        err(
            run,
            "thermalstorage add TS-X --plant CSP-01 --medium molten_salt"
            " --capacity-kwh 1000 --charge-rate-kw 100 --discharge-rate-kw 100",
        )
        == "salt_tanks_required"
    )
    assert (
        err(
            run,
            "thermalstorage add TS-X --plant CSP-01 --medium concrete"
            " --capacity-kwh 1000 --charge-rate-kw 100 --discharge-rate-kw 100"
            " --hot-tank-kg 10",
        )
        == "salt_tanks_not_applicable"
    )
    status, code = err_status(
        run,
        "thermalstorage add TS-X --plant CSP-01 --medium concrete"
        " --capacity-kwh 1000 --charge-rate-kw 200000 --discharge-rate-kw 100",
    )
    assert (status, code) == (1, "charge_rate_above_plant_thermal")
    storage = add_storage(run)
    assert storage["fill_bp"] == 0 and storage["headroom_wh"] == 500_000_000
    ok(run, "thermalstorage status TS-01 active")
    assert ok(run, "thermalstorage list --medium molten_salt")["count"] == 1
    assert ok(run, "thermalstorage list --medium concrete")["count"] == 0
    # Drained and dispatch-free, retirement succeeds.
    assert (
        ok(run, "thermalstorage status TS-01 retired")["thermal_storage_unit"]["status"]
        == "retired"
    )
    assert err(run, "thermalstorage status TS-01 active") == "bad_transition"


def test_plant_decommission_after_children_retired(seeded: Runner) -> None:
    run = seeded
    operating_plant(run)
    ok(run, "thermalstorage status TS-01 retired")
    ok(run, "cspreceiver status REC-01 retired")
    ok(run, "heliofield status HF-01 retired")
    gone = ok(run, "cspplant status CSP-01 decommissioned")["csp_plant"]
    assert gone["status"] == "decommissioned"
    # A decommissioned plant takes no new children.
    status, code = err_status(
        run,
        "heliofield add HF-09 --plant CSP-01 --mirror-count 1"
        " --mirror-area-m2 40 --reflectivity-target-percent 94"
        " --wash-interval-days 30",
    )
    assert (status, code) == (1, "plant_retired")
