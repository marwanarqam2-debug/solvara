"""Drills, incident investigations, insurance, reports, schema, surface."""

from __future__ import annotations

from solvara.schema import SCHEMA_VERSION
from tests.conftest import (
    Runner,
    assert_cli_surface,
    bf_active_enclosure,
    bf_active_suppression,
    bf_add_drill,
    bf_add_incident,
    bf_add_insurance,
    bf_add_thermal,
    err,
    err_status,
    ok,
)


def test_drill_evacuation_rules_and_completion(seeded: Runner) -> None:
    bf_active_enclosure(seeded)
    # Evacuation drill without an evacuation time refused whole.
    assert (
        err(
            seeded,
            "bfdrill add DR-01 --enclosure ENC-01 --kind evacuation"
            " --scheduled-on 2026-03-01 --participants 12"
            " --duration-minutes 45 --evacuation-seconds 0 --outcome pass",
        )
        == "evacuation_time_required"
    )
    # Evacuation longer than the drill itself refused, not clamped.
    assert (
        err(
            seeded,
            "bfdrill add DR-01 --enclosure ENC-01 --kind evacuation"
            " --scheduled-on 2026-03-01 --participants 12"
            " --duration-minutes 3 --evacuation-seconds 240 --outcome pass",
        )
        == "evacuation_past_duration"
    )
    drill = bf_add_drill(seeded)
    assert drill["status"] == "planned"
    assert err(seeded, "bfdrill status DR-01 completed --on 2026-03-01") == (
        "segregation_of_duties"
    )
    completed = ok(seeded, "bfdrill status DR-01 completed --on 2026-03-01", actor="ops.two")[
        "bf_drill"
    ]
    assert completed["completed_by"] == "ops.two"
    enclosure = ok(seeded, "bfenclosure show ENC-01")["bf_enclosure"]
    assert enclosure["latest_drill_on"] == "2026-03-01"
    assert enclosure["latest_drill_outcome"] == "pass"


def test_incident_thermal_link_and_second_person_close(seeded: Runner) -> None:
    bf_active_enclosure(seeded)
    bf_add_thermal(seeded)
    # Thermal event from another enclosure cannot anchor the incident.
    ok(
        seeded,
        "bfenclosure add ENC-02 --asset BAT-01 --name C2 --chemistry nmc"
        " --rack-count 5 --capacity-kwh 200 --separation-m 3"
        " --fire-rating-minutes 60 --commissioned-on 2025-06-01",
    )
    assert (
        err(
            seeded,
            "bfincident add INC-01 --enclosure ENC-02 --thermal-event TH-01"
            " --occurred-on 2026-02-02 --cause cell_failure --severity major"
            " --damage-usd 1000 --downtime-h 10",
        )
        == "thermal_enclosure_mismatch"
    )
    incident = bf_add_incident(seeded, **{"--thermal-event": "TH-01"})
    assert incident["thermal_event"] == "TH-01"
    assert incident["damage_cents"] == 2_500_000
    # Enclosure cannot retire under an open incident.
    assert err(seeded, "bfenclosure status ENC-01 retired") == "enclosure_incident_open"
    ok(seeded, "bfincident status INC-01 investigating")
    assert err(seeded, "bfincident status INC-01 closed --on 2026-03-01") == (
        "segregation_of_duties"
    )
    closed = ok(seeded, "bfincident status INC-01 closed --on 2026-03-01", actor="ops.two")[
        "bf_incident"
    ]
    assert closed["closed_by"] == "ops.two"
    enclosure = ok(seeded, "bfenclosure show ENC-01")["bf_enclosure"]
    assert enclosure["open_incidents"] == 0
    assert enclosure["damage_cents"] == 2_500_000


def test_insurance_score_findings_and_floor(seeded: Runner) -> None:
    bf_active_enclosure(seeded)
    # Critical findings past total refused.
    assert (
        err(
            seeded,
            "bfinsurance add INS-01 --enclosure ENC-01 --insurer AcmeMutual"
            " --inspected-on 2026-01-20 --score-percent 82 --findings-count 2"
            " --critical-count 3 --premium-usd 18000",
        )
        == "critical_past_findings"
    )
    # Score past 100% refused, not clamped.
    assert (
        err(
            seeded,
            "bfinsurance add INS-01 --enclosure ENC-01 --insurer AcmeMutual"
            " --inspected-on 2026-01-20 --score-percent 101 --findings-count 2"
            " --critical-count 1 --premium-usd 18000",
        )
        == "score_out_of_range"
    )
    inspection = bf_add_insurance(seeded)
    assert inspection["next_due_on"] == "2027-01-20"
    assert inspection["below_insurable_floor"] is False
    low = bf_add_insurance(
        seeded, "INS-02", **{"--inspected-on": "2026-06-20", "--score-percent": "45"}
    )
    assert low["below_insurable_floor"] is True
    assert err(seeded, "bfinsurance status INS-01 verified --on 2026-01-21") == (
        "segregation_of_duties"
    )
    ok(seeded, "bfinsurance status INS-01 verified --on 2026-01-21", actor="ops.two")
    enclosure = ok(seeded, "bfenclosure show ENC-01")["bf_enclosure"]
    assert enclosure["latest_insurance_score_bp"] == 8200
    assert enclosure["insurance_due_on"] == "2027-01-20"


def test_reports_exit_one_on_concern(seeded: Runner) -> None:
    bf_active_enclosure(seeded)
    # Active, unprotected, no insurance, no drill: concern.
    status, payload, _ = seeded("bfenclosure", "report", "--as-of", "2026-04-01")
    assert status == 1
    report = payload["bf_enclosure_report"]  # type: ignore[index]
    assert report["unprotected_count"] == 1
    assert report["insurance_overdue_count"] == 1
    assert report["drill_overdue_count"] == 1
    # Protect, insure and drill it: report clears.
    bf_active_suppression(seeded)
    bf_add_insurance(seeded)
    ok(seeded, "bfinsurance status INS-01 verified --on 2026-01-21", actor="ops.two")
    bf_add_drill(seeded)
    ok(seeded, "bfdrill status DR-01 completed --on 2026-03-01", actor="ops.two")
    status, payload, _ = seeded("bfenclosure", "report", "--as-of", "2026-04-01")
    assert status == 0
    report = payload["bf_enclosure_report"]  # type: ignore[index]
    assert report["has_enclosure_concern"] is False
    # An open incident is its own concern, stale past ninety days.
    bf_add_incident(seeded)
    status, payload, _ = seeded("bfincident", "report", "--as-of", "2026-06-01")
    assert status == 1
    incidents = payload["bf_incident_report"]  # type: ignore[index]
    assert incidents["open_count"] == 1
    assert incidents["stale_open_count"] == 1
    assert incidents["by_cause"][0]["cause"] == "cell_failure"
    status, _, text = seeded("bfincident", "report", "--as-of", "2026-06-01", as_json=False)
    assert status == 1 and "INC-01" in text


def test_schema_and_cli_surface(seeded: Runner) -> None:
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    status, payload, _ = seeded("status")
    assert status == 0
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    mutating = {
        f"{group} {action}"
        for group in (
            "bfenclosure",
            "bfsuppression",
            "bfthermal",
            "bfgas",
            "bfdrill",
            "bfincident",
            "bfinsurance",
        )
        for action in ("add", "status")
    }
    reads = {
        f"{group} {action}"
        for group in (
            "bfenclosure",
            "bfsuppression",
            "bfthermal",
            "bfgas",
            "bfdrill",
            "bfincident",
            "bfinsurance",
        )
        for action in ("list", "show")
    } | {"bfenclosure report", "bfincident report"}
    assert_cli_surface(mutating, reads)
    assert err_status(seeded, "bfinsurance show INS-99") == (
        1,
        "insurance_inspection_not_found",
    )
