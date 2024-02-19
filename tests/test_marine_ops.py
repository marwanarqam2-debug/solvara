"""Offshore marine operations: transfers/POB, port calls, permits."""

from __future__ import annotations

from tests.conftest import Runner, entity_factory, err, err_status, ok
from tests.test_marine import active_vessel, add_vessel

add_transfer = entity_factory(
    ("marinetransfer", "add"),
    {
        "--vessel": "CTV-01",
        "--person": "TechOne",
        "--role": "technician",
        "--direction": "embark",
        "--method": "boat_landing",
        "--scheduled-at": "2026-06-10T07:00:00Z",
    },
    "marine_transfer",
    "TR-01",
)
add_port_call = entity_factory(
    ("portcall", "add"),
    {
        "--vessel": "CTV-01",
        "--port": "Grimsby",
        "--berth": "B1",
        "--purpose": "fuel",
        "--eta-at": "2026-06-11T06:00:00Z",
        "--etd-at": "2026-06-11T12:00:00Z",
        "--fuel-bunkered-l": "2000",
    },
    "marine_port_call",
    "PC-01",
)
add_permit = entity_factory(
    ("marinepermit", "add"),
    {
        "--site": "SITE-01",
        "--vessel": "CTV-01",
        "--kind": "diving",
        "--authority": "MCA",
        "--reference": "REF-1",
        "--valid-from": "2026-06-01",
        "--valid-to": "2027-06-01",
    },
    "marine_permit",
    "MP-01",
)


def embark(seeded: Runner, code: str, person: str) -> dict:  # type: ignore[type-arg]
    add_transfer(seeded, code, **{"--person": person})
    ok(seeded, f"marinetransfer status {code} boarded")
    return ok(seeded, f"marinetransfer status {code} completed")["marine_transfer"]


def test_transfer_pob_lifecycle(seeded: Runner) -> None:
    active_vessel(seeded)
    done = embark(seeded, "TR-01", "TechOne")
    assert done["vessel_pob"] == 1 and done["person_on_board"] is True
    embark(seeded, "TR-02", "TechTwo")
    vessel = ok(seeded, "vessel show CTV-01")["marine_vessel"]
    assert vessel["pob"] == 2 and vessel["pob_utilisation_bp"] == 833
    # Standing the vessel down with persons aboard is refused.
    assert err_status(seeded, "vessel status CTV-01 maintenance") == (1, "vessel_pob_aboard")
    # Disembark both; POB derives back to zero.
    for code, person in (("TR-03", "TechOne"), ("TR-04", "TechTwo")):
        add_transfer(
            seeded,
            code,
            **{
                "--person": person,
                "--direction": "disembark",
                "--scheduled-at": "2026-06-10T17:00:00Z",
            },
        )
        ok(seeded, f"marinetransfer status {code} boarded")
        out = ok(seeded, f"marinetransfer status {code} completed")["marine_transfer"]
        assert out["person_on_board"] is False
    assert ok(seeded, "vessel show CTV-01")["marine_vessel"]["pob"] == 0
    assert ok(seeded, "vessel status CTV-01 maintenance")["marine_vessel"]["status"] == (
        "maintenance"
    )
    assert ok(seeded, "marinetransfer list --direction embark")["count"] == 2
    assert ok(seeded, "marinetransfer list --person TechOne")["count"] == 2


def test_transfer_guards(seeded: Runner) -> None:
    active_vessel(seeded, **{"--pob-capacity": "2"})
    # Method must suit the vessel kind.
    assert (
        err(
            seeded,
            "marinetransfer add TR-90 --vessel CTV-01 --person TechX"
            " --role technician --direction embark --method gangway"
            " --scheduled-at 2026-06-10T07:00:00Z",
        )
        == "method_not_for_vessel"
    )
    # Disembarking someone who never embarked.
    assert (
        err(
            seeded,
            "marinetransfer add TR-90 --vessel CTV-01 --person Ghost"
            " --role technician --direction disembark --method boat_landing"
            " --scheduled-at 2026-06-10T07:00:00Z",
        )
        == "person_not_on_board"
    )
    # A solar array is not a turbine visit.
    assert (
        err(
            seeded,
            "marinetransfer add TR-90 --vessel CTV-01 --person TechX"
            " --role technician --direction embark --method boat_landing"
            " --scheduled-at 2026-06-10T07:00:00Z --asset PV-01",
        )
        == "asset_not_turbine"
    )
    embark(seeded, "TR-01", "TechOne")
    # Already on board, and one live transfer per person.
    assert (
        err(
            seeded,
            "marinetransfer add TR-90 --vessel CTV-01 --person TechOne"
            " --role technician --direction embark --method boat_landing"
            " --scheduled-at 2026-06-10T09:00:00Z",
        )
        == "person_already_on_board"
    )
    add_transfer(seeded, "TR-02", **{"--person": "TechTwo"})
    assert (
        err(
            seeded,
            "marinetransfer add TR-91 --vessel CTV-01 --person techtwo"
            " --role technician --direction embark --method boat_landing"
            " --scheduled-at 2026-06-10T09:00:00Z",
        )
        == "person_transfer_live"
    )
    ok(seeded, "marinetransfer status TR-02 boarded")
    ok(seeded, "marinetransfer status TR-02 completed")
    # Capacity 2 reached: a third boarding is refused and rolls back.
    add_transfer(seeded, "TR-03", **{"--person": "TechThree"})
    assert err_status(seeded, "marinetransfer status TR-03 boarded") == (
        1,
        "pob_capacity_exceeded",
    )
    assert ok(seeded, "marinetransfer show TR-03")["marine_transfer"]["status"] == "planned"
    ok(seeded, "marinetransfer status TR-03 cancelled")
    # Completion before the scheduled time is a validation error.
    add_transfer(
        seeded,
        "TR-04",
        **{
            "--person": "TechOne",
            "--direction": "disembark",
            "--scheduled-at": "2026-06-10T17:00:00Z",
        },
    )
    ok(seeded, "marinetransfer status TR-04 boarded")
    assert err_status(
        seeded, "marinetransfer status TR-04 completed --at 2026-06-10T16:00:00Z"
    ) == (2, "completed_before_scheduled")


def test_transfer_weather_window_coverage(seeded: Runner) -> None:
    active_vessel(seeded)
    ok(
        seeded,
        "asset add WT-01 --site SITE-01 --kind wind_turbine --name Turbine1 --rated-kw 8000",
    )
    ok(
        seeded,
        "wxwindow add WX-01 --site SITE-01 --vessel CTV-01"
        " --starts-at 2026-06-10T06:00:00Z --ends-at 2026-06-10T18:00:00Z"
        " --forecast-wave-m 1.0 --forecast-wind-ms 10 --forecast-visibility-km 5",
    )
    # A proposed window carries nobody.
    assert (
        err(
            seeded,
            "marinetransfer add TR-01 --vessel CTV-01 --person TechOne"
            " --role technician --direction embark --method boat_landing"
            " --scheduled-at 2026-06-10T07:00:00Z --window WX-01",
        )
        == "window_not_go"
    )
    ok(seeded, "wxwindow status WX-01 go", actor="marine.lead")
    # Outside the confirmed window is refused; inside rides it.
    assert err(
        seeded,
        "marinetransfer add TR-01 --vessel CTV-01 --person TechOne"
        " --role technician --direction embark --method boat_landing"
        " --scheduled-at 2026-06-10T19:00:00Z --window WX-01",
    ) == ("transfer_outside_window")
    transfer = add_transfer(seeded, "TR-01", **{"--window": "WX-01", "--asset": "WT-01"})
    assert transfer["window"] == "WX-01" and transfer["asset"] == "WT-01"


def test_port_call_lifecycle_and_turnaround(seeded: Runner) -> None:
    active_vessel(seeded)
    call = add_port_call(seeded)
    assert call["planned_stay_minutes"] == 360 and call["fuel_bunkered_l"] == "2000.000"
    berthed = ok(seeded, "portcall status PC-01 berthed --at 2026-06-11T06:30:00Z")[
        "marine_port_call"
    ]
    assert berthed["arrival_delay_minutes"] == 30
    departed = ok(seeded, "portcall status PC-01 departed --at 2026-06-11T11:30:00Z")[
        "marine_port_call"
    ]
    assert departed["turnaround_minutes"] == 300
    assert err_status(seeded, "portcall status PC-01 berthed") == (1, "bad_transition")
    assert ok(seeded, "portcall list --port Grimsby --purpose fuel")["count"] == 1


def test_port_call_conflicts_and_validation(seeded: Runner) -> None:
    active_vessel(seeded)
    add_port_call(seeded)
    # Same vessel overlapping, and same berth promised twice.
    assert (
        err(
            seeded,
            "portcall add PC-02 --vessel CTV-01 --port Hull --berth B9"
            " --purpose cargo --eta-at 2026-06-11T08:00:00Z"
            " --etd-at 2026-06-11T14:00:00Z --cargo-on-kg 500",
        )
        == "port_call_overlap"
    )
    active_vessel(seeded, "CTV-02", **{"--name": "WaveTwo"})
    assert (
        err(
            seeded,
            "portcall add PC-02 --vessel CTV-02 --port grimsby --berth b1"
            " --purpose crew_change --eta-at 2026-06-11T08:00:00Z"
            " --etd-at 2026-06-11T14:00:00Z",
        )
        == "berth_conflict"
    )
    # Purpose quantities and tank capacity.
    assert (
        err(
            seeded,
            "portcall add PC-03 --vessel CTV-02 --port Hull --berth B2"
            " --purpose fuel --eta-at 2026-06-12T06:00:00Z"
            " --etd-at 2026-06-12T12:00:00Z",
        )
        == "fuel_quantity_required"
    )
    assert (
        err(
            seeded,
            "portcall add PC-03 --vessel CTV-02 --port Hull --berth B2"
            " --purpose cargo --eta-at 2026-06-12T06:00:00Z"
            " --etd-at 2026-06-12T12:00:00Z",
        )
        == "cargo_quantity_required"
    )
    assert err(
        seeded,
        "portcall add PC-03 --vessel CTV-02 --port Hull --berth B2"
        " --purpose fuel --eta-at 2026-06-12T06:00:00Z"
        " --etd-at 2026-06-12T12:00:00Z --fuel-bunkered-l 6000",
    ) == ("bunkered_exceeds_capacity")
    # Berthing before ETA and departing before berthing.
    add_port_call(
        seeded,
        "PC-03",
        **{
            "--vessel": "CTV-02",
            "--port": "Hull",
            "--berth": "B2",
            "--purpose": "crew_change",
            "--fuel-bunkered-l": "",
            "--eta-at": "2026-06-12T06:00:00Z",
            "--etd-at": "2026-06-12T12:00:00Z",
        },
    )
    assert err_status(seeded, "portcall status PC-03 berthed --at 2026-06-12T05:00:00Z") == (
        2,
        "berthed_before_eta",
    )
    ok(seeded, "portcall status PC-03 berthed")
    assert err(seeded, "portcall status PC-03 departed --at 2026-06-12T05:30:00Z") == (
        "departed_before_berthed"
    )


def test_marine_permit_lifecycle_and_scope(seeded: Runner) -> None:
    active_vessel(seeded)
    permit = add_permit(seeded)
    assert permit["site_wide"] is False and permit["validity_days"] == 365
    # Approval is second-person.
    assert err_status(seeded, "marinepermit status MP-01 active") == (1, "segregation_of_duties")
    approved = ok(seeded, "marinepermit status MP-01 active", actor="marine.lead")["marine_permit"]
    assert approved["approved_by"] == "marine.lead"
    # A site-wide diving permit would overlap the vessel permit; it
    # cannot even draft without a vessel, so use marine_operations.
    add_permit(
        seeded,
        "MP-02",
        **{"--kind": "marine_operations", "--vessel": "", "--reference": "REF-2"},
    )
    site_wide = ok(seeded, "marinepermit status MP-02 active", actor="marine.lead")["marine_permit"]
    assert site_wide["site_wide"] is True
    add_permit(
        seeded,
        "MP-03",
        **{"--kind": "marine_operations", "--reference": "REF-3"},
    )
    assert err(seeded, "marinepermit status MP-03 active", actor="marine.lead") == (
        "permit_overlap"
    )
    assert ok(seeded, "marinepermit show MP-03")["marine_permit"]["status"] == "draft"
    # Suspend and reactivate keeps the original approval.
    ok(seeded, "marinepermit status MP-01 suspended")
    again = ok(seeded, "marinepermit status MP-01 active")["marine_permit"]
    assert again["approved_by"] == "marine.lead"
    # Expiry only once validity has run out (valid to 2027-06-01).
    assert err_status(seeded, "marinepermit status MP-01 expired") == (1, "not_ended")
    ok(seeded, "marinepermit status MP-01 revoked")
    assert err_status(seeded, "marinepermit status MP-01 active") == (1, "bad_transition")


def test_marine_permit_validation(seeded: Runner) -> None:
    active_vessel(seeded)
    # Diving/lifting/helicopter permits must name their vessel.
    assert (
        err(
            seeded,
            "marinepermit add MP-01 --site SITE-01 --kind lifting"
            " --authority MCA --reference REF-1 --valid-from 2026-06-01"
            " --valid-to 2027-06-01",
        )
        == "permit_vessel_required"
    )
    assert (
        err(
            seeded,
            "marinepermit add MP-01 --site SITE-01 --vessel CTV-01"
            " --kind diving --authority MCA --reference REF-1"
            " --valid-from 2027-06-01 --valid-to 2026-06-01",
        )
        == "bad_period"
    )
    assert err_status(seeded, "marinepermit show MP-404") == (1, "marine_permit_not_found")
    # An already-lapsed permit can expire once active.
    add_permit(
        seeded,
        "MP-01",
        **{"--valid-from": "2025-06-01", "--valid-to": "2025-12-01"},
    )
    ok(seeded, "marinepermit status MP-01 active", actor="marine.lead")
    assert ok(seeded, "marinepermit status MP-01 expired")["marine_permit"]["status"] == "expired"


def test_transfer_asset_resolution(seeded: Runner) -> None:
    active_vessel(seeded)
    base = (
        "marinetransfer add TR-01 --vessel CTV-01 --person TechOne"
        " --role technician --direction embark --method boat_landing"
        " --scheduled-at 2026-06-10T07:00:00Z"
    )
    assert err(seeded, f"{base} --asset WT-99") == "asset_not_found"
    ok(
        seeded,
        "site add SITE-02 --name SouthField --kind hybrid --grid-limit-kw 500",
    )
    ok(
        seeded,
        "asset add WT-02 --site SITE-02 --kind wind_turbine --name Turbine2" " --rated-kw 8000",
    )
    assert err(seeded, f"{base} --asset WT-02") == "asset_site_mismatch"
    ok(
        seeded,
        "asset add WT-01 --site SITE-01 --kind wind_turbine --name Turbine1" " --rated-kw 8000",
    )
    for status in ("installed", "operating", "decommissioned"):
        ok(seeded, f"asset status WT-01 {status}")
    assert err(seeded, f"{base} --asset WT-01") == "asset_decommissioned"
    assert ok(seeded, "marinetransfer list")["count"] == 0


def test_transfer_window_vessel_and_site_mismatch(seeded: Runner) -> None:
    active_vessel(seeded)
    add_vessel(seeded, "CTV-02")
    ok(seeded, "vessel status CTV-02 active")
    ok(
        seeded,
        "wxwindow add WX-01 --site SITE-01 --vessel CTV-02"
        " --starts-at 2026-06-10T06:00:00Z --ends-at 2026-06-10T18:00:00Z"
        " --forecast-wave-m 1.0 --forecast-wind-ms 10 --forecast-visibility-km 5",
    )
    ok(seeded, "wxwindow status WX-01 go", actor="marine.lead")
    base = (
        "marinetransfer add TR-01 --vessel CTV-01 --person TechOne"
        " --role technician --direction embark --method boat_landing"
        " --scheduled-at 2026-06-10T07:00:00Z"
    )
    assert err(seeded, f"{base} --window WX-01") == "window_vessel_mismatch"
    # A window decided for another site (no vessel named) is refused too.
    ok(
        seeded,
        "site add SITE-02 --name SouthField --kind hybrid --grid-limit-kw 500",
    )
    ok(
        seeded,
        "wxwindow add WX-02 --site SITE-02"
        " --starts-at 2026-06-10T06:00:00Z --ends-at 2026-06-10T18:00:00Z"
        " --forecast-wave-m 1.0 --forecast-wind-ms 10 --forecast-visibility-km 5"
        " --limit-wave-m 2.0 --limit-wind-ms 15 --limit-visibility-km 2",
    )
    ok(seeded, "wxwindow status WX-02 go", actor="marine.lead")
    assert err(seeded, f"{base} --window WX-02") == "window_site_mismatch"
