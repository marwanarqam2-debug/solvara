"""Marine incidents, fuel/emissions and operations reporting."""

from __future__ import annotations

import json
from pathlib import Path

from solvara.schema import SCHEMA_VERSION
from solvara.tables import TABLE_ORDER
from tests.conftest import Runner, entity_factory, err, err_status, ok, report_payload
from tests.test_marine import active_vessel
from tests.test_marine_ops import add_permit, add_port_call, embark

_MARINE_TABLES = {
    "marine_vessels",
    "marine_charters",
    "marine_weather_windows",
    "marine_transfers",
    "marine_port_calls",
    "marine_permits",
    "marine_incidents",
    "marine_fuel_logs",
}

add_incident = entity_factory(
    ("marineincident", "add"),
    {
        "--vessel": "CTV-01",
        "--kind": "near_miss",
        "--severity": "minor",
        "--occurred-at": "2026-06-10T08:00:00Z",
        "--description": "CloseApproach",
    },
    "marine_incident",
    "MI-01",
)
add_fuel = entity_factory(
    ("fuellog", "add"),
    {
        "--vessel": "CTV-01",
        "--recorded-on": "2026-06-10",
        "--fuel-kind": "marine_diesel",
        "--quantity-l": "1000",
        "--distance-nm": "50",
        "--operating-hours": "10",
    },
    "marine_fuel_log",
    "FL-01",
)


def full_marine_fixture(seeded: Runner) -> None:
    """One row in every marine table, decisions confirmed."""
    active_vessel(seeded)
    ok(
        seeded,
        "charter add CH-01 --vessel CTV-01 --charterer WindOps --kind time"
        " --starts-on 2026-06-01 --ends-on 2026-07-01 --day-rate 3000"
        " --offhire-rate 1000",
    )
    ok(seeded, "charter status CH-01 active", actor="marine.lead")
    ok(
        seeded,
        "wxwindow add WX-01 --site SITE-01 --vessel CTV-01"
        " --starts-at 2026-06-10T06:00:00Z --ends-at 2026-06-10T18:00:00Z"
        " --forecast-wave-m 1.0 --forecast-wind-ms 10 --forecast-visibility-km 5",
    )
    ok(seeded, "wxwindow status WX-01 go", actor="marine.lead")
    embark(seeded, "TR-01", "TechOne")
    add_port_call(seeded)
    add_permit(seeded)
    ok(seeded, "marinepermit status MP-01 active", actor="marine.lead")
    add_incident(seeded)
    add_fuel(seeded)
    ok(seeded, "fuellog status FL-01 verified --on 2026-06-11", actor="marine.lead")


def test_incident_lifecycle_and_critical_guard(seeded: Runner) -> None:
    active_vessel(seeded)
    incident = add_incident(
        seeded,
        "MI-01",
        **{
            "--kind": "person_overboard",
            "--severity": "critical",
            "--persons-involved": "1",
            "--lost-time-hours": "4",
            "--description": "ManOverboardRecovered",
        },
    )
    assert incident["open"] is True and incident["is_near_miss"] is False
    # Critical incidents cannot skip investigation.
    assert (
        err(
            seeded,
            "marineincident status MI-01 closed --root-cause RailGap"
            " --corrective-action FitRails",
            actor="safety.lead",
        )
        == "critical_needs_investigation"
    )
    ok(seeded, "marineincident status MI-01 investigating")
    assert err(seeded, "marineincident status MI-01 root_cause") == "root_cause_required"
    ok(seeded, "marineincident status MI-01 root_cause --root-cause RailGap")
    # Closure is second-person and needs a corrective action.
    assert (
        err(seeded, "marineincident status MI-01 closed" " --corrective-action FitRails")
        == "segregation_of_duties"
    )
    assert err(seeded, "marineincident status MI-01 closed", actor="safety.lead") == (
        "corrective_action_required"
    )
    closed = ok(
        seeded,
        "marineincident status MI-01 closed --corrective-action FitRails" " --on 2026-06-20",
        actor="safety.lead",
    )["marine_incident"]
    assert closed["status"] == "closed" and closed["closed_by"] == "safety.lead"
    assert err_status(seeded, "marineincident status MI-01 investigating") == (
        1,
        "bad_transition",
    )
    # A minor incident may close directly with both findings.
    add_incident(seeded, "MI-02")
    direct = ok(
        seeded,
        "marineincident status MI-02 closed --root-cause Lookout" " --corrective-action BriefCrew",
        actor="safety.lead",
    )["marine_incident"]
    assert direct["status"] == "closed"


def test_incident_validation(seeded: Runner) -> None:
    active_vessel(seeded)
    # Near misses carry no lost time and are never critical.
    assert (
        err(
            seeded,
            "marineincident add MI-01 --vessel CTV-01 --kind near_miss"
            " --severity minor --occurred-at 2026-06-10T08:00:00Z"
            " --description Close --lost-time-hours 1",
        )
        == "near_miss_lost_time"
    )
    assert (
        err(
            seeded,
            "marineincident add MI-01 --vessel CTV-01 --kind near_miss"
            " --severity critical --occurred-at 2026-06-10T08:00:00Z"
            " --description Close",
        )
        == "near_miss_critical"
    )
    assert err(
        seeded,
        "marineincident add MI-01 --vessel CTV-01"
        " --kind person_overboard --severity major"
        " --occurred-at 2026-06-10T08:00:00Z --description Overboard",
    ) == ("persons_involved_required")
    assert err_status(seeded, "marineincident show MI-404") == (1, "marine_incident_not_found")
    # Open incidents block vessel retirement.
    add_incident(seeded, "MI-01")
    assert err(seeded, "vessel status CTV-01 retired") == "vessel_incidents_open"


def test_fuel_emissions_math_and_verification(seeded: Runner) -> None:
    active_vessel(seeded)
    fuel = add_fuel(seeded)
    # 1000 l marine diesel at 2680 g/l; 50 nm; 10 operating hours.
    assert fuel["co2_grams"] == 2_680_000 and fuel["co2_kg"] == "2680.000"
    assert fuel["co2_grams_per_nm"] == 53_600
    assert fuel["co2_grams_per_operating_hour"] == 268_000
    assert fuel["fuel_milli_l_per_nm"] == 20_000
    # Duplicate day/fuel and tank-capacity guards.
    assert (
        err(
            seeded,
            "fuellog add FL-02 --vessel CTV-01 --recorded-on 2026-06-10"
            " --fuel-kind marine_diesel --quantity-l 500 --distance-nm 20"
            " --operating-hours 5",
        )
        == "fuel_duplicate"
    )
    assert (
        err(
            seeded,
            "fuellog add FL-02 --vessel CTV-01 --recorded-on 2026-06-11"
            " --fuel-kind hvo --quantity-l 6000 --distance-nm 20"
            " --operating-hours 5",
        )
        == "fuel_exceeds_capacity"
    )
    assert (
        err(
            seeded,
            "fuellog add FL-02 --vessel CTV-01 --recorded-on 2026-06-11"
            " --fuel-kind hvo --quantity-l 500 --distance-nm 20"
            " --operating-hours 25",
        )
        == "operating_hours_out_of_range"
    )
    # Verification is second-person and cannot predate the record.
    assert err_status(seeded, "fuellog status FL-01 verified --on 2026-06-11") == (
        1,
        "segregation_of_duties",
    )
    assert (
        err(seeded, "fuellog status FL-01 verified --on 2026-06-09", actor="marine.lead")
        == "verified_before_recorded"
    )
    verified = ok(seeded, "fuellog status FL-01 verified --on 2026-06-11", actor="marine.lead")[
        "marine_fuel_log"
    ]
    assert verified["status"] == "verified"
    # Voiding frees the day/fuel slot for a corrected record.
    add_fuel(seeded, "FL-02", **{"--recorded-on": "2026-06-11", "--fuel-kind": "methanol"})
    ok(seeded, "fuellog status FL-02 void")
    again = add_fuel(seeded, "FL-03", **{"--recorded-on": "2026-06-11", "--fuel-kind": "methanol"})
    assert again["co2_factor_g_per_l"] == 1375


def test_marine_reports_and_exit_codes(seeded: Runner) -> None:
    full_marine_fixture(seeded)
    pob = report_payload(seeded, "pob_report", "marinetransfer pob --site SITE-01")
    assert pob["total_pob"] == 1 and pob["vessels"][0]["onboard"] == ["TechOne"]
    windows = report_payload(seeded, "weather_window_report", "wxwindow report --as-of 2026-06-15")
    assert windows["go_count"] == 1 and windows["go_rate_bp"] == 10_000
    permits = report_payload(
        seeded, "marine_permit_report", "marinepermit report --as-of 2026-06-15"
    )
    assert permits["active_count"] == 1 and permits["has_expiry_risk"] is False
    incidents = report_payload(seeded, "marine_incident_report", "marineincident report")
    assert incidents["near_miss_count"] == 1 and incidents["near_miss_share_bp"] == 10_000
    emissions = report_payload(seeded, "marine_emissions_report", "fuellog emissions")
    assert emissions["verified_logs"] == 1 and emissions["co2_kg"] == "2680.000"
    assert emissions["by_fuel"][0]["fuel_kind"] == "marine_diesel"
    ledger = report_payload(seeded, "charter_ledger", "charter ledger")
    assert ledger["count"] == 1 and ledger["has_outstanding"] is False
    ops = report_payload(seeded, "marine_ops_report", "marineops report --as-of 2026-06-15")
    assert ops["vessel_count"] == 1 and ops["total_pob"] == 1
    assert ops["has_issues"] is False and ops["issues"] == []
    # Completing the charter makes settlement outstanding: exit 1.
    ok(seeded, "charter status CH-01 completed --offhire-days 0")
    ledger = report_payload(seeded, "charter_ledger", "charter ledger", expect=1)
    assert ledger["completed_unsettled_cents"] == 9_000_000
    ops = report_payload(
        seeded, "marine_ops_report", "marineops report --as-of 2026-06-15", expect=1
    )
    assert ops["issues"] == ["charter_settlement_outstanding"]


def test_marine_report_bad_news(seeded: Runner) -> None:
    active_vessel(seeded)
    # Undecided past window, lapsed permit, open critical, unverified fuel.
    ok(
        seeded,
        "wxwindow add WX-01 --site SITE-01 --vessel CTV-01"
        " --starts-at 2026-06-10T06:00:00Z --ends-at 2026-06-10T18:00:00Z"
        " --forecast-wave-m 1.0 --forecast-wind-ms 10 --forecast-visibility-km 5",
    )
    windows = report_payload(
        seeded, "weather_window_report", "wxwindow report --as-of 2026-06-15", expect=1
    )
    assert windows["overdue_proposed"] == ["WX-01"]
    add_permit(seeded, "MP-01", **{"--valid-from": "2025-06-01", "--valid-to": "2026-06-01"})
    ok(seeded, "marinepermit status MP-01 active", actor="marine.lead")
    permits = report_payload(
        seeded, "marine_permit_report", "marinepermit report --as-of 2026-06-15", expect=1
    )
    assert permits["lapsed_count"] == 1
    add_incident(
        seeded,
        "MI-01",
        **{"--kind": "fire", "--severity": "critical", "--description": "EngineFire"},
    )
    incidents = report_payload(seeded, "marine_incident_report", "marineincident report", expect=1)
    assert incidents["open_critical_count"] == 1
    add_fuel(seeded)
    emissions = report_payload(seeded, "marine_emissions_report", "fuellog emissions", expect=1)
    assert emissions["unverified_logs"] == 1 and emissions["verified_logs"] == 0
    ops = report_payload(
        seeded, "marine_ops_report", "marineops report --as-of 2026-06-15", expect=1
    )
    assert set(ops["issues"]) == {
        "open_critical_incidents",
        "permits_lapsed",
        "weather_windows_undecided",
        "fuel_logs_unverified",
    }


def test_marine_reports_empty(seeded: Runner) -> None:
    for key, text in (
        ("pob_report", "marinetransfer pob"),
        ("charter_ledger", "charter ledger"),
        ("weather_window_report", "wxwindow report --as-of 2026-06-15"),
        ("marine_permit_report", "marinepermit report --as-of 2026-06-15"),
        ("marine_incident_report", "marineincident report"),
        ("marine_emissions_report", "fuellog emissions"),
        ("marine_ops_report", "marineops report --as-of 2026-06-15"),
    ):
        report = report_payload(seeded, key, text)
        assert report, text
    assert ok(seeded, "vessel list")["count"] == 0
    status, code = err_status(seeded, "marineops report --as-of 2026-06-15 --site SITE-404")
    assert (status, code) == (1, "site_not_found")


def test_marine_tables_export_at_current_schema(seeded: Runner, tmp_path: Path) -> None:
    full_marine_fixture(seeded)
    assert SCHEMA_VERSION >= 43
    assert SCHEMA_VERSION >= 41
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == SCHEMA_VERSION  # type: ignore[index]
    counts = payload["counts"]  # type: ignore[index]
    marine_tables = [name for name in TABLE_ORDER if name in _MARINE_TABLES]
    assert len(marine_tables) == 8
    for table in marine_tables:
        assert counts[table] == 1, table
    export_path = tmp_path / "export.json"
    assert seeded("export", str(export_path))[0] == 0
    document = json.loads(export_path.read_text())
    assert document["schema_version"] == SCHEMA_VERSION
    assert document["tables"]["marine_vessels"][0]["pob_capacity"] == 24
    assert document["tables"]["marine_fuel_logs"][0]["quantity_milli_l"] == 1_000_000
    assert seeded("verify", str(export_path))[0] == 0


def test_marine_audit_trail_and_text_rendering(seeded: Runner) -> None:
    full_marine_fixture(seeded)
    status, payload, _ = seeded("audit", "--entity", "marine_charter", "--code", "CH-01")
    assert status == 0
    actions = [entry["action"] for entry in payload["audit"]]  # type: ignore[index]
    assert actions == ["charter.add", "charter.status"]
    status, payload, _ = seeded("audit", "--entity", "marine_weather_window", "--code", "WX-01")
    assert status == 0
    actions = [entry["action"] for entry in payload["audit"]]  # type: ignore[index]
    assert actions == ["wxwindow.add", "wxwindow.status"]
    for argv in (
        ("vessel", "list"),
        ("charter", "list"),
        ("charter", "ledger"),
        ("wxwindow", "list"),
        ("wxwindow", "report", "--as-of", "2026-06-15"),
        ("marinetransfer", "list"),
        ("marinetransfer", "pob"),
        ("portcall", "list"),
        ("marinepermit", "list"),
        ("marinepermit", "report", "--as-of", "2026-06-15"),
        ("marineincident", "list"),
        ("marineincident", "report"),
        ("fuellog", "list"),
        ("fuellog", "emissions"),
        ("marineops", "report", "--as-of", "2026-06-15"),
    ):
        status, _payload, text = seeded(*argv, as_json=False)
        assert status in (0, 1) and text.strip(), argv


def test_marine_cli_surface_and_docs() -> None:
    from tests.conftest import assert_cli_surface

    assert_cli_surface(
        {
            "vessel add",
            "vessel status",
            "charter add",
            "charter status",
            "wxwindow add",
            "wxwindow status",
            "marinetransfer add",
            "marinetransfer status",
            "portcall add",
            "portcall status",
            "marinepermit add",
            "marinepermit status",
            "marineincident add",
            "marineincident status",
            "fuellog add",
            "fuellog status",
        },
        {
            "vessel list",
            "vessel show",
            "charter list",
            "charter show",
            "charter ledger",
            "wxwindow list",
            "wxwindow show",
            "wxwindow report",
            "marinetransfer list",
            "marinetransfer show",
            "marinetransfer pob",
            "portcall list",
            "portcall show",
            "marinepermit list",
            "marinepermit show",
            "marinepermit report",
            "marineincident list",
            "marineincident show",
            "marineincident report",
            "fuellog list",
            "fuellog show",
            "fuellog emissions",
            "marineops report",
        },
    )
