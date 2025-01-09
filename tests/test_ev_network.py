"""EV network: hubs, connectors, tariffs, load caps, reservations."""

from __future__ import annotations

import pytest

from solvara.schema import SCHEMA_VERSION
from solvara.tables import TABLE_ORDER
from tests.conftest import Runner, add_second_site, entity_factory, err, err_status, ok
from tests.conftest import report_payload as _report

add_hub = entity_factory(
    ("evhub", "add"),
    {
        "--site": "SITE-01",
        "--name": "NorthHub",
        "--grid-connection-kw": "200",
        "--opened-on": "2026-01-01",
    },
    "ev_hub",
    "HUB-01",
)
add_charger = entity_factory(
    ("evcharger", "add"),
    {
        "--site": "SITE-01",
        "--connector": "ccs",
        "--max-power-kw": "150",
        "--bidirectional": None,
        "--installed-on": "2026-01-01",
        "--hub": "HUB-01",
    },
    "ev_charger",
    "CH-01",
)
add_connector = entity_factory(
    ("evconnector", "add"),
    {
        "--charger": "CH-01",
        "--type": "ccs",
        "--max-power-kw": "100",
        "--bidirectional": None,
    },
    "ev_connector",
    "CN-01",
)
add_vehicle = entity_factory(
    ("evvehicle", "add"),
    {
        "--fleet": "NorthDepot",
        "--battery-kwh": "60",
        "--max-charge-kw": "100",
        "--max-discharge-kw": "50",
        "--v2g": None,
        "--connector": "ccs",
    },
    "ev_vehicle",
    "EV-01",
)
add_tariff = entity_factory(
    ("evtariff", "add"),
    {
        "--site": "SITE-01",
        "--kind": "fleet",
        "--price-usd-per-kwh": "0.30",
        "--export-price-usd-per-kwh": "0.10",
        "--session-fee": "1.50",
        "--valid-from": "2026-01-01",
    },
    "ev_tariff",
    "ET-01",
)
add_cap = entity_factory(
    ("evloadcap", "add"),
    {
        "--hub": "HUB-01",
        "--cap-kw": "90",
        "--starts-at": "2026-02-01T00:00:00Z",
        "--ends-at": "2026-02-02T00:00:00Z",
        "--reason": "DemandResponse",
    },
    "ev_load_cap",
    "LC-01",
)

_NETWORK_TABLES = {
    "ev_hubs",
    "ev_connectors",
    "ev_tariffs",
    "ev_tariff_bands",
    "ev_load_caps",
    "ev_roaming_partners",
    "ev_roaming_usage",
    "ev_roaming_settlements",
    "ev_drivers",
    "ev_driver_assignments",
    "ev_charge_cards",
    "ev_reservations",
    "ev_battery_health",
}


def report(run: Runner, key: str, text: str, expect: int = 0) -> dict:  # type: ignore[type-arg]
    return _report(run, key, text, expect)


def active_hub(run: Runner, code: str = "HUB-01", **over: str | None) -> dict:  # type: ignore[type-arg]
    add_hub(run, code, **over)
    return ok(run, f"evhub status {code} active")["ev_hub"]


def ready_network(run: Runner) -> None:
    """Active hub, available charger and connector, one vehicle."""
    active_hub(run)
    add_charger(run)
    ok(run, "evcharger status CH-01 available")
    add_connector(run)
    ok(run, "evconnector status CN-01 available")
    add_vehicle(run)


def test_schema_v46_tables_registered() -> None:
    assert SCHEMA_VERSION == 66
    assert SCHEMA_VERSION == 66
    assert SCHEMA_VERSION == 66
    assert SCHEMA_VERSION == 66
    assert set(TABLE_ORDER) >= _NETWORK_TABLES
    # Foreign-key-safe order: hubs before chargers, connectors and
    # roaming usage before the sessions that reference them.
    assert TABLE_ORDER.index("ev_hubs") < TABLE_ORDER.index("ev_chargers")
    assert TABLE_ORDER.index("ev_connectors") < TABLE_ORDER.index("charging_sessions")
    assert TABLE_ORDER.index("ev_roaming_settlements") < TABLE_ORDER.index("ev_roaming_usage")


def test_hub_lifecycle_and_totals(seeded: Runner) -> None:
    hub = add_hub(seeded)
    assert hub["status"] == "planned"
    assert hub["grid_connection_kw"] == "200.000"
    assert hub["charger_count"] == 0
    assert err(seeded, "evhub status HUB-01 suspended") == "bad_transition"
    active = ok(seeded, "evhub status HUB-01 active")["ev_hub"]
    assert active["status"] == "active"
    assert (
        err(seeded, "evhub add HUB-01 --site SITE-01 --name Again" " --grid-connection-kw 100")
        == "duplicate_code"
    )
    assert err_status(seeded, "evhub show HUB-99")[0] == 1
    listed = ok(seeded, "evhub list --site SITE-01 --status active")["ev_hubs"]
    assert [row["code"] for row in listed] == ["HUB-01"]


def test_hub_needs_opening_date(seeded: Runner) -> None:
    add_hub(seeded, **{"--opened-on": ""})
    assert err(seeded, "evhub status HUB-01 active") == "opened_date_required"


def test_charger_assignment_capacity_and_site(seeded: Runner) -> None:
    active_hub(seeded)
    charger = add_charger(seeded)
    assert charger["hub"] == "HUB-01"
    # A second 150 kW charger would rate the hub over its 200 kW link.
    status, code = err_status(
        seeded,
        "evcharger add CH-02 --site SITE-01 --connector ccs --max-power-kw 150" " --hub HUB-01",
    )
    assert (status, code) == (1, "hub_capacity_exceeded")
    add_second_site(seeded)
    assert (
        err(
            seeded,
            "evcharger add CH-03 --site SITE-02 --connector ccs --max-power-kw 50" " --hub HUB-01",
        )
        == "hub_wrong_site"
    )
    hub = ok(seeded, "evhub show HUB-01")["ev_hub"]
    assert hub["charger_count"] == 1
    assert hub["assigned_rating_w"] == 150_000
    assert hub["rating_headroom_w"] == 50_000
    unassigned = ok(seeded, "evcharger assign-hub CH-01")["ev_charger"]
    assert unassigned["hub"] is None
    reassigned = ok(seeded, "evcharger assign-hub CH-01 --hub HUB-01")["ev_charger"]
    assert reassigned["hub"] == "HUB-01"
    # Closing refuses while a charger is assigned.
    assert err(seeded, "evhub status HUB-01 closed") == "hub_has_chargers"
    ok(seeded, "evcharger assign-hub CH-01")
    assert ok(seeded, "evhub status HUB-01 closed")["ev_hub"]["status"] == "closed"
    assert err(seeded, "evcharger assign-hub CH-01 --hub HUB-01") == "hub_closed"


def test_connector_guards_and_lifecycle(seeded: Runner) -> None:
    active_hub(seeded)
    add_charger(seeded)
    assert (
        err(
            seeded,
            "evconnector add CN-09 --charger CH-01 --type ccs --max-power-kw 200",
        )
        == "connector_above_charger"
    )
    connector = add_connector(seeded)
    assert connector["status"] == "planned"
    assert connector["hub"] == "HUB-01"
    ok(seeded, "evconnector status CN-01 available")
    listed = ok(seeded, "evconnector list --hub HUB-01 --type ccs")["ev_connectors"]
    assert [row["code"] for row in listed] == ["CN-01"]
    ok(seeded, "evconnector status CN-01 faulted")
    hub = ok(seeded, "evhub show HUB-01")["ev_hub"]
    assert hub["faulted_connectors"] == 1
    assert err(seeded, "evconnector status CN-01 planned") == "bad_transition"


def test_connector_bidirectional_needs_charger(seeded: Runner) -> None:
    active_hub(seeded)
    add_charger(seeded, **{"--bidirectional": ""})
    assert (
        err(
            seeded,
            "evconnector add CN-01 --charger CH-01 --type ccs --max-power-kw 100"
            " --bidirectional",
        )
        == "connector_not_bidirectional"
    )


def test_tariff_lifecycle_overlap_and_bands(seeded: Runner) -> None:
    tariff = add_tariff(seeded)
    assert tariff["status"] == "draft"
    assert tariff["session_fee_cents"] == 150
    ok(seeded, "evtariff status ET-01 active")
    add_tariff(seeded, "ET-02", **{"--valid-from": "2026-06-01"})
    assert err(seeded, "evtariff status ET-02 active") == "tariff_overlap"
    # A different kind may overlap; a later window of the same kind too.
    add_tariff(seeded, "ET-03", **{"--kind": "retail"})
    ok(seeded, "evtariff status ET-03 active")
    band = ok(
        seeded,
        "evtariff band-add TB-01 --tariff ET-01 --from-time 17:00 --to-time 21:00"
        " --price-usd-per-kwh 0.50",
    )["ev_tariff_band"]
    assert band["start_time"] == "17:00"
    assert (
        err(
            seeded,
            "evtariff band-add TB-02 --tariff ET-01 --from-time 20:00 --to-time 22:00"
            " --price-usd-per-kwh 0.60",
        )
        == "band_overlap"
    )
    assert (
        err(
            seeded,
            "evtariff band-add TB-03 --tariff ET-01 --from-time 25:00 --to-time 26:00"
            " --price-usd-per-kwh 0.60",
        )
        == "bad_time"
    )
    ok(seeded, "evtariff band-status TB-01 retired")
    ok(
        seeded,
        "evtariff band-add TB-02 --tariff ET-01 --from-time 17:00 --to-time 21:00"
        " --price-usd-per-kwh 0.50",
    )
    shown = ok(seeded, "evtariff show ET-01")["ev_tariff"]
    assert shown["active_bands"] == 1


def test_session_on_connector_with_ev_tariff_fee_and_band(seeded: Runner) -> None:
    ready_network(seeded)
    add_tariff(seeded)
    ok(seeded, "evtariff status ET-01 active")
    ok(
        seeded,
        "evtariff band-add TB-01 --tariff ET-01 --from-time 17:00 --to-time 21:00"
        " --price-usd-per-kwh 0.50",
    )
    session = ok(
        seeded,
        "charge start CS-01 --charger CH-01 --connector CN-01 --vehicle EV-01"
        " --starts-at 2026-02-01T18:00:00Z --soc-start-percent 20 --ev-tariff ET-01",
    )["charging_session"]
    assert session["connector"] == "CN-01"
    assert session["hub"] == "HUB-01"
    assert session["tariff_reference"] == "ET-01"
    assert session["session_fee_cents"] == 150
    # Band price 0.50 USD/kWh snapshotted, not the 0.30 base price.
    assert session["price_usd_per_kwh"] == "0.5"
    hub = ok(seeded, "evhub show HUB-01")["ev_hub"]
    assert hub["live_load_w"] == 100_000
    done = ok(
        seeded,
        "charge complete CS-01 --ends-at 2026-02-01T19:00:00Z"
        " --delivered-kwh 36 --soc-end-percent 80",
    )["charging_session"]
    # 36 kWh at 50c = 1800c, plus the 150c session fee.
    assert done["cost_cents"] == 1950
    connector = ok(seeded, "evconnector show CN-01")["ev_connector"]
    assert connector["energy_delivered_wh"] == 36_000
    assert connector["session_count"] == 1


def test_session_connector_mismatch_and_unavailable(seeded: Runner) -> None:
    ready_network(seeded)
    add_vehicle(seeded, "EV-02", **{"--connector": "type2"})
    assert (
        err(
            seeded,
            "charge start CS-01 --charger CH-01 --connector CN-01 --vehicle EV-02"
            " --starts-at 2026-02-01T08:00:00Z --soc-start-percent 20"
            " --price-usd-per-kwh 0.30",
        )
        == "connector_type_mismatch"
    )
    ok(seeded, "evconnector status CN-01 maintenance")
    assert (
        err(
            seeded,
            "charge start CS-01 --charger CH-01 --connector CN-01 --vehicle EV-01"
            " --starts-at 2026-02-01T08:00:00Z --soc-start-percent 20"
            " --price-usd-per-kwh 0.30",
        )
        == "connector_not_available"
    )
    assert (
        err(
            seeded,
            "charge start CS-01 --charger CH-01 --vehicle EV-01"
            " --starts-at 2026-02-01T08:00:00Z --soc-start-percent 20"
            " --price-usd-per-kwh 0.30 --ev-tariff ET-99",
        )
        == "price_ambiguous"
    )


def test_connector_rating_caps_session_energy(seeded: Runner) -> None:
    ready_network(seeded)
    ok(
        seeded,
        "charge start CS-01 --charger CH-01 --connector CN-01 --vehicle EV-01"
        " --starts-at 2026-02-01T08:00:00Z --soc-start-percent 20"
        " --price-usd-per-kwh 0.30",
    )
    # Connector and vehicle both cap at 100 kW: 101 kWh in an hour fails.
    assert (
        err(
            seeded,
            "charge complete CS-01 --ends-at 2026-02-01T09:00:00Z"
            " --delivered-kwh 101 --soc-end-percent 100",
        )
        == "energy_above_power_limit"
    )


def test_load_cap_second_person_and_headroom(seeded: Runner) -> None:
    ready_network(seeded)
    cap = add_cap(seeded)
    assert cap["status"] == "draft"
    assert err(seeded, "evloadcap status LC-01 active") == "segregation_of_duties"
    approved = ok(seeded, "evloadcap status LC-01 active", actor="grid.lead")["ev_load_cap"]
    assert approved["approved_by"] == "grid.lead"
    # Cap is 90 kW; the session commits min(150, 100, 100) = 100 kW.
    assert (
        err(
            seeded,
            "charge start CS-01 --charger CH-01 --connector CN-01 --vehicle EV-01"
            " --starts-at 2026-02-01T08:00:00Z --soc-start-percent 20"
            " --price-usd-per-kwh 0.30",
        )
        == "hub_load_cap_exceeded"
    )
    # Outside the cap window the grid connection alone governs.
    ok(
        seeded,
        "charge start CS-01 --charger CH-01 --connector CN-01 --vehicle EV-01"
        " --starts-at 2026-02-03T08:00:00Z --soc-start-percent 20"
        " --price-usd-per-kwh 0.30",
    )
    ok(seeded, "charge cancel CS-01 --at 2026-02-03T09:00:00Z")
    ok(seeded, "evloadcap status LC-01 cancelled")
    ok(
        seeded,
        "charge start CS-02 --charger CH-01 --connector CN-01 --vehicle EV-01"
        " --starts-at 2026-02-01T08:00:00Z --soc-start-percent 20"
        " --price-usd-per-kwh 0.30",
    )


def test_load_cap_above_connection_refused(seeded: Runner) -> None:
    active_hub(seeded)
    assert (
        err(
            seeded,
            "evloadcap add LC-01 --hub HUB-01 --cap-kw 250"
            " --starts-at 2026-02-01T00:00:00Z --ends-at 2026-02-02T00:00:00Z"
            " --reason TooBig",
        )
        == "cap_above_connection"
    )


def test_suspended_hub_refuses_sessions(seeded: Runner) -> None:
    ready_network(seeded)
    ok(seeded, "evhub status HUB-01 suspended")
    assert (
        err(
            seeded,
            "charge start CS-01 --charger CH-01 --vehicle EV-01"
            " --starts-at 2026-02-01T08:00:00Z --soc-start-percent 20"
            " --price-usd-per-kwh 0.30",
        )
        == "hub_not_active"
    )


def test_reservation_booking_overlap_and_checkin(seeded: Runner) -> None:
    ready_network(seeded)
    reservation = ok(
        seeded,
        "evreservation add RS-01 --connector CN-01 --vehicle EV-01"
        " --starts-at 2026-02-01T08:00:00Z --ends-at 2026-02-01T10:00:00Z",
    )["ev_reservation"]
    assert reservation["status"] == "reserved"
    assert reservation["hub"] == "HUB-01"
    add_vehicle(seeded, "EV-02")
    assert (
        err(
            seeded,
            "evreservation add RS-02 --connector CN-01 --vehicle EV-02"
            " --starts-at 2026-02-01T09:00:00Z --ends-at 2026-02-01T11:00:00Z",
        )
        == "reservation_overlap"
    )
    assert (
        err(
            seeded,
            "evreservation status RS-01 checked_in --at 2026-02-01T07:00:00Z",
        )
        == "outside_reservation_window"
    )
    # Starting the session inside the window checks the booking in and
    # derives the connector from it.
    session = ok(
        seeded,
        "charge start CS-01 --charger CH-01 --vehicle EV-01 --reservation RS-01"
        " --starts-at 2026-02-01T08:30:00Z --soc-start-percent 20"
        " --price-usd-per-kwh 0.30",
    )["charging_session"]
    assert session["connector"] == "CN-01"
    shown = ok(seeded, "evreservation show RS-01")["ev_reservation"]
    assert shown["status"] == "checked_in"
    ok(
        seeded,
        "charge complete CS-01 --ends-at 2026-02-01T09:30:00Z"
        " --delivered-kwh 36 --soc-end-percent 80",
    )
    done = ok(seeded, "evreservation status RS-01 completed --at 2026-02-01T09:35:00Z")[
        "ev_reservation"
    ]
    assert done["closed_by"] == "ops.lead"


def test_reservation_wrong_vehicle_and_window(seeded: Runner) -> None:
    ready_network(seeded)
    add_vehicle(seeded, "EV-02")
    ok(
        seeded,
        "evreservation add RS-01 --connector CN-01 --vehicle EV-01"
        " --starts-at 2026-02-01T08:00:00Z --ends-at 2026-02-01T10:00:00Z",
    )
    assert (
        err(
            seeded,
            "charge start CS-01 --charger CH-01 --vehicle EV-02 --reservation RS-01"
            " --starts-at 2026-02-01T08:30:00Z --soc-start-percent 20"
            " --price-usd-per-kwh 0.30",
        )
        == "reservation_vehicle_mismatch"
    )
    assert (
        err(
            seeded,
            "charge start CS-01 --charger CH-01 --vehicle EV-01 --reservation RS-01"
            " --starts-at 2026-02-01T11:00:00Z --soc-start-percent 20"
            " --price-usd-per-kwh 0.30",
        )
        == "outside_reservation_window"
    )
    cancelled = ok(seeded, "evreservation status RS-01 cancelled --at 2026-02-01T08:00:00Z")[
        "ev_reservation"
    ]
    assert cancelled["status"] == "cancelled"
    # The freed window can be booked again.
    ok(
        seeded,
        "evreservation add RS-02 --connector CN-01 --vehicle EV-02"
        " --starts-at 2026-02-01T08:00:00Z --ends-at 2026-02-01T10:00:00Z",
    )
    no_show = ok(seeded, "evreservation status RS-02 no_show --at 2026-02-01T10:00:00Z")[
        "ev_reservation"
    ]
    assert no_show["status"] == "no_show"


def test_hub_report_counts_and_attention(seeded: Runner) -> None:
    ready_network(seeded)
    ok(
        seeded,
        "charge start CS-01 --charger CH-01 --connector CN-01 --vehicle EV-01"
        " --starts-at 2026-02-01T08:00:00Z --soc-start-percent 20"
        " --price-usd-per-kwh 0.30",
    )
    ok(
        seeded,
        "charge complete CS-01 --ends-at 2026-02-01T09:00:00Z"
        " --delivered-kwh 36 --soc-end-percent 80",
    )
    payload = report(seeded, "hub_report", "evhub report --site SITE-01")
    assert payload["hub_count"] == 1
    assert payload["sessions"] == 1
    assert payload["energy_delivered_wh"] == 36_000
    assert payload["attention"] is False
    ok(seeded, "evconnector status CN-01 faulted")
    payload = report(seeded, "hub_report", "evhub report", expect=1)
    assert payload["faulted_connectors"] == 1
    assert payload["hubs"][0]["hub"] == "HUB-01"


def test_text_output_smoke(seeded: Runner) -> None:
    ready_network(seeded)
    status, _, text = seeded("evhub", "list", as_json=False)
    assert status == 0
    assert "HUB-01" in text
    status, _, text = seeded("evconnector", "show", "CN-01", as_json=False)
    assert status == 0
    assert "CN-01" in text


@pytest.mark.parametrize(
    "text",
    [
        "evhub add HUB-01 --site SITE-99 --name X --grid-connection-kw 100",
        "evconnector add CN-01 --charger CH-99 --type ccs --max-power-kw 50",
        "evtariff add ET-01 --site SITE-99 --kind fleet --price-usd-per-kwh 0.3"
        " --valid-from 2026-01-01",
        "evloadcap add LC-01 --hub HUB-99 --cap-kw 50"
        " --starts-at 2026-02-01T00:00:00Z --ends-at 2026-02-02T00:00:00Z --reason X",
    ],
)
def test_unknown_references_are_typed(seeded: Runner, text: str) -> None:
    status, _ = err_status(seeded, text)
    assert status == 1


def test_export_health_and_surface(seeded: Runner, tmp_path) -> None:  # type: ignore[no-untyped-def]
    import json

    ready_network(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == SCHEMA_VERSION  # type: ignore[index]
    path = tmp_path / "export.json"
    assert seeded("export", str(path))[0] == 0
    document = json.loads(path.read_text())
    assert document["schema_version"] == SCHEMA_VERSION
    assert set(document["tables"]) >= _NETWORK_TABLES
    assert document["tables"]["ev_hubs"][0]["code"] == "HUB-01"
    assert document["tables"]["ev_chargers"][0]["hub_id"] is not None
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["status"] == "ok"  # type: ignore[index]


def test_viewer_cannot_mutate_network(seeded: Runner) -> None:
    ready_network(seeded)
    seeded("user", "add", "ADMIN1", "--name", "Ada", "--role", "admin", actor="ADMIN1")
    seeded("user", "add", "VIEWER1", "--name", "Vic", "--role", "viewer", actor="ADMIN1")
    for argv in (
        "evhub add HUB-02 --site SITE-01 --name X --grid-connection-kw 100",
        "evhub status HUB-01 suspended",
        "evconnector status CN-01 maintenance",
        "evtariff add ET-01 --site SITE-01 --kind fleet"
        " --price-usd-per-kwh 0.3 --valid-from 2026-01-01",
        "evloadcap add LC-01 --hub HUB-01 --cap-kw 50"
        " --starts-at 2026-02-01T00:00:00Z --ends-at 2026-02-02T00:00:00Z --reason X",
        "roaming partner-add RP-01 --name X --country DE"
        " --commission-percent 5 --starts-on 2026-01-01",
        "evdriver add DR-01 --name X --licence-ref L"
        " --licence-expires-on 2027-01-01 --fleet NorthDepot",
        "evreservation add RS-01 --connector CN-01 --vehicle EV-01"
        " --starts-at 2026-02-01T08:00:00Z --ends-at 2026-02-01T10:00:00Z",
        "evcharger assign-hub CH-01",
        "evvehicle health-add BH-01 --vehicle EV-01" " --measured-on 2026-02-01 --capacity-kwh 54",
    ):
        status, payload, _ = seeded(*argv.split(), actor="VIEWER1")
        assert (status, payload["error"]) == (1, "viewer_read_only"), argv  # type: ignore[index]
    assert seeded("evhub", "list", actor="VIEWER1")[0] == 0
