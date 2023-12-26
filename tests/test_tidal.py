"""Wave/tidal devices, cables, generation windows and metered output."""

from __future__ import annotations

from tests.conftest import Runner, entity_factory, err, err_status, ok

add_device = entity_factory(
    ("tidaldevice", "add"),
    {
        "--site": "SITE-01",
        "--kind": "tidal_turbine",
        "--rated-kw": "400",
        "--dimension-m": "16",
        "--depth-m": "40",
        "--min-resource": "0.8",
        "--rated-resource": "2.5",
        "--max-resource": "4",
        "--availability-target-percent": "95",
        "--cleaning-trigger-percent": "30",
        "--asset": "PV-01",
    },
    "tidal_device",
    "TD-01",
)
add_cable = entity_factory(
    ("tidalcable", "add"),
    {
        "--device": "TD-01",
        "--kind": "export_cable",
        "--length-m": "2500",
        "--voltage-kv": "33",
        "--burial-m": "1.5",
    },
    "tidal_cable",
    "CB-01",
)
add_window = entity_factory(
    ("tidalwindow", "add"),
    {
        "--device": "TD-01",
        "--phase": "flood",
        "--regime": "spring",
        "--starts-at": "2026-03-01T00:00:00Z",
        "--ends-at": "2026-03-01T06:00:00Z",
        "--predicted-resource": "3",
        "--predicted-energy-kwh": "1800",
    },
    "tidal_window",
    "WN-01",
)
add_output = entity_factory(
    ("tidaloutput", "add"),
    {
        "--device": "TD-01",
        "--period-start": "2026-03-01T00:00:00Z",
        "--period-end": "2026-03-01T06:00:00Z",
        "--gross-energy-kwh": "1500",
        "--parasitic-energy-kwh": "30",
        "--available-minutes": "342",
        "--resource-minutes": "300",
        "--window": "WN-01",
    },
    "tidal_output",
    "OUT-01",
)


def active_device(run: Runner, code: str = "TD-01", **over: str) -> dict:  # type: ignore[type-arg]
    device = add_device(run, code, **over)
    assert device["status"] == "planned" and device["resource_unit"] == "m_per_s"
    assert device["min_resource_milli"] == 800 and device["rated_kw"] == "400.000"
    return ok(run, f"tidaldevice status {code} active")["tidal_device"]


def closed_window(run: Runner) -> dict:  # type: ignore[type-arg]
    active_device(run)
    window = add_window(run)
    assert window["predicted_band"] == "at_or_above_rated"
    assert window["duration_minutes"] == 360
    assert window["predicted_capacity_factor_bp"] == 7500
    # The opener cannot close their own forecast.
    status, code = err_status(
        run,
        "tidalwindow status WN-01 closed --actual-resource 2.8 --actual-energy-kwh 1500",
    )
    assert (status, code) == (1, "segregation_of_duties")
    closed = ok(
        run,
        "tidalwindow status WN-01 closed --actual-resource 2.8 --actual-energy-kwh 1500",
        actor="qa.lead",
    )["tidal_window"]
    assert closed["forecast_ratio_bp"] == 8333 and closed["variance_wh"] == -300_000
    assert closed["actual_band"] == "at_or_above_rated"
    return closed


def verified_output(run: Runner) -> dict:  # type: ignore[type-arg]
    closed_window(run)
    output = add_output(run)
    assert output["net_energy_wh"] == 1_470_000 and output["net_energy_kwh"] == "1470.000"
    assert output["time_availability_bp"] == 9500 and output["resource_share_bp"] == 8333
    assert output["capture_bp"] == 7350 and output["meets_availability_target"] is True
    status, code = err_status(run, "tidaloutput status OUT-01 verified --on 2026-03-02")
    assert (status, code) == (1, "segregation_of_duties")
    verified = ok(run, "tidaloutput status OUT-01 verified --on 2026-03-02", actor="qa.lead")[
        "tidal_output"
    ]
    assert verified["status"] == "verified" and verified["verified_by"] == "qa.lead"
    device = ok(run, "tidaldevice show TD-01")["tidal_device"]
    assert device["verified_net_wh"] == 1_470_000 and device["open_windows"] == 0
    return verified


def test_device_and_cable_lifecycle(seeded: Runner) -> None:
    active_device(seeded)
    cable = add_cable(seeded)
    assert cable["status"] == "planned" and cable["voltage_kv"] == "33.000"
    assert ok(seeded, "tidalcable status CB-01 active")["tidal_cable"]["status"] == "active"
    assert ok(seeded, "tidalcable status CB-01 faulted")["tidal_cable"]["status"] == "faulted"
    device = ok(seeded, "tidaldevice show TD-01")["tidal_device"]
    assert device["faulted_cables"] == 1
    # A faulted cable blocks retirement; returning it clears the way.
    assert err_status(seeded, "tidaldevice status TD-01 retired")[1] == "device_cables_faulted"
    assert ok(seeded, "tidalcable status CB-01 active")["tidal_cable"]["status"] == "active"
    assert ok(seeded, "tidaldevice status TD-01 maintenance")["tidal_device"]["status"] == (
        "maintenance"
    )
    assert ok(seeded, "tidaldevice status TD-01 active")["tidal_device"]["status"] == "active"
    assert ok(seeded, "tidalcable list --device TD-01 --kind export_cable")["count"] == 1
    assert ok(seeded, "tidaldevice list --site SITE-01 --kind tidal_turbine")["count"] == 1
    assert err_status(seeded, "tidaldevice status TD-01 planned")[1] == "bad_transition"


def test_device_validation(seeded: Runner) -> None:
    # Envelope order, asset rating and exact percents are all enforced.
    base = (
        "tidaldevice add TD-02 --site SITE-01 --kind wave_attenuator --rated-kw 100"
        " --dimension-m 20 --depth-m 30 --availability-target-percent 90"
        " --cleaning-trigger-percent 25"
    )
    assert err(seeded, base + " --min-resource 3 --rated-resource 2 --max-resource 4") == (
        "bad_envelope"
    )
    assert err(seeded, base + " --min-resource 1 --rated-resource 2 --max-resource 1.5") == (
        "bad_envelope"
    )
    status, code = err_status(
        seeded,
        "tidaldevice add TD-03 --site SITE-01 --kind tidal_turbine --rated-kw 600"
        " --dimension-m 16 --depth-m 40 --min-resource 0.8 --rated-resource 2.5"
        " --max-resource 4 --availability-target-percent 95"
        " --cleaning-trigger-percent 30 --asset PV-01",
    )
    assert (status, code) == (1, "device_above_asset_rating")
    assert (
        err(
            seeded,
            base + " --min-resource 1 --rated-resource 2 --max-resource 4 --asset NOPE-01",
        )
        == "asset_not_found"
    )
    # Nothing was written by the refused registrations.
    assert ok(seeded, "tidaldevice list")["count"] == 0


def test_cable_kind_rules(seeded: Runner) -> None:
    active_device(seeded)
    # Mooring lines carry no voltage or burial; cables must state voltage.
    assert (
        err(
            seeded,
            "tidalcable add MR-01 --device TD-01 --kind mooring_line --length-m 300"
            " --voltage-kv 33 --burial-m 0",
        )
        == "mooring_electrical"
    )
    assert (
        err(
            seeded,
            "tidalcable add CB-02 --device TD-01 --kind array_cable --length-m 300"
            " --voltage-kv 0 --burial-m 1",
        )
        == "cable_no_voltage"
    )
    mooring = add_cable(
        seeded, "MR-01", **{"--kind": "mooring_line", "--voltage-kv": "0", "--burial-m": "0"}
    )
    assert mooring["kind"] == "mooring_line"
    add_cable(seeded)
    assert (
        err(
            seeded,
            "tidalcable add CB-01 --device TD-01 --kind umbilical --length-m 10"
            " --voltage-kv 1 --burial-m 0",
        )
        == "duplicate_code"
    )


def test_window_envelope_and_overlap(seeded: Runner) -> None:
    # Windows need an active device.
    add_device(seeded)
    assert (
        err_status(
            seeded,
            "tidalwindow add WN-01 --device TD-01 --phase flood --regime spring"
            " --starts-at 2026-03-01T00:00:00Z --ends-at 2026-03-01T06:00:00Z"
            " --predicted-resource 3 --predicted-energy-kwh 1800",
        )[1]
        == "device_not_active"
    )
    ok(seeded, "tidaldevice status TD-01 active")
    # Energy outside the envelope, and above nameplate, is refused.
    assert (
        err(
            seeded,
            "tidalwindow add WN-01 --device TD-01 --phase high_slack --regime neap"
            " --starts-at 2026-03-01T00:00:00Z --ends-at 2026-03-01T06:00:00Z"
            " --predicted-resource 0.5 --predicted-energy-kwh 10",
        )
        == "energy_outside_envelope"
    )
    assert (
        err(
            seeded,
            "tidalwindow add WN-01 --device TD-01 --phase flood --regime spring"
            " --starts-at 2026-03-01T00:00:00Z --ends-at 2026-03-01T06:00:00Z"
            " --predicted-resource 5 --predicted-energy-kwh 10",
        )
        == "energy_outside_envelope"
    )
    assert (
        err(
            seeded,
            "tidalwindow add WN-01 --device TD-01 --phase flood --regime spring"
            " --starts-at 2026-03-01T00:00:00Z --ends-at 2026-03-01T06:00:00Z"
            " --predicted-resource 3 --predicted-energy-kwh 2401",
        )
        == "energy_above_nameplate"
    )
    add_window(seeded)
    # Overlapping windows on one device are refused; touching is fine.
    assert (
        err_status(
            seeded,
            "tidalwindow add WN-02 --device TD-01 --phase ebb --regime spring"
            " --starts-at 2026-03-01T03:00:00Z --ends-at 2026-03-01T09:00:00Z"
            " --predicted-resource 3 --predicted-energy-kwh 1800",
        )[1]
        == "window_overlap"
    )
    add_window(
        seeded,
        "WN-02",
        **{
            "--phase": "ebb",
            "--starts-at": "2026-03-01T06:00:00Z",
            "--ends-at": "2026-03-01T12:00:00Z",
        },
    )
    # Closing needs actuals; cancelling forbids them.
    assert err(seeded, "tidalwindow status WN-02 closed", actor="qa.lead") == "actuals_required"
    assert (
        err(
            seeded,
            "tidalwindow status WN-02 cancelled --actual-resource 2 --actual-energy-kwh 10",
        )
        == "actuals_not_allowed"
    )
    assert ok(seeded, "tidalwindow status WN-02 cancelled")["tidal_window"]["status"] == (
        "cancelled"
    )
    # An open window blocks device retirement.
    assert err_status(seeded, "tidaldevice status TD-01 retired")[1] == "device_windows_open"


def test_output_rules_and_verification(seeded: Runner) -> None:
    verified_output(seeded)
    # Overlapping live output, parasitic above gross, minutes above period.
    assert (
        err_status(
            seeded,
            "tidaloutput add OUT-02 --device TD-01"
            " --period-start 2026-03-01T03:00:00Z --period-end 2026-03-01T09:00:00Z"
            " --gross-energy-kwh 100 --parasitic-energy-kwh 1"
            " --available-minutes 300 --resource-minutes 300",
        )[1]
        == "output_overlap"
    )
    base = (
        "tidaloutput add OUT-02 --device TD-01"
        " --period-start 2026-03-02T00:00:00Z --period-end 2026-03-02T06:00:00Z"
    )
    assert (
        err(
            seeded,
            base + " --gross-energy-kwh 100 --parasitic-energy-kwh 101"
            " --available-minutes 300 --resource-minutes 300",
        )
        == "parasitic_above_gross"
    )
    assert (
        err(
            seeded,
            base + " --gross-energy-kwh 100 --parasitic-energy-kwh 1"
            " --available-minutes 361 --resource-minutes 300",
        )
        == "minutes_above_period"
    )
    assert (
        err(
            seeded,
            base + " --gross-energy-kwh 100 --parasitic-energy-kwh 1"
            " --available-minutes 300 --resource-minutes 0",
        )
        == "energy_without_resource"
    )
    # Nameplate over resource minutes: 400 kW for 60 resource minutes.
    assert (
        err(
            seeded,
            base + " --gross-energy-kwh 401 --parasitic-energy-kwh 1"
            " --available-minutes 300 --resource-minutes 60",
        )
        == "energy_above_nameplate"
    )
    # Verification cannot predate the period end.
    add_output(
        seeded,
        "OUT-02",
        **{
            "--period-start": "2026-03-02T00:00:00Z",
            "--period-end": "2026-03-02T06:00:00Z",
            "--window": "",
        },
    )
    assert (
        err(seeded, "tidaloutput status OUT-02 verified --on 2026-03-01", actor="qa.lead")
        == "verified_before_period"
    )
    assert ok(seeded, "tidaloutput list --device TD-01 --status verified")["count"] == 1
