"""BESS fire-safety export, audit, health and role behaviour."""

from __future__ import annotations

import json
from pathlib import Path

from tests.conftest import (
    Runner,
    bf_active_enclosure,
    bf_active_suppression,
    bf_add_drill,
    bf_add_gas,
    bf_add_incident,
    bf_add_insurance,
    bf_add_thermal,
    err,
    ok,
)


def _full_chain(seeded: Runner) -> None:
    """One enclosure with every fire-safety register populated once."""
    bf_active_enclosure(seeded)
    bf_active_suppression(seeded)
    bf_add_thermal(seeded)
    ok(seeded, "bfthermal status TH-01 verified --on 2026-02-02", actor="ops.two")
    bf_add_gas(seeded)
    ok(seeded, "bfgas status GAS-01 verified --on 2026-02-02", actor="ops.two")
    bf_add_drill(seeded)
    ok(seeded, "bfdrill status DR-01 completed --on 2026-03-01", actor="ops.two")
    bf_add_incident(seeded, **{"--thermal-event": "TH-01"})
    ok(seeded, "bfincident status INC-01 investigating")
    ok(seeded, "bfincident status INC-01 closed --on 2026-03-05", actor="ops.two")
    bf_add_insurance(seeded)
    ok(seeded, "bfinsurance status INS-01 verified --on 2026-01-21", actor="ops.two")


def test_export_carries_every_bessfire_table(seeded: Runner, tmp_path: Path) -> None:
    _full_chain(seeded)
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 70
    assert document["schema_version"] == 70
    assert document["schema_version"] == 70
    tables = document["tables"]
    expected = {
        "bf_enclosures": ["ENC-01"],
        "bf_suppression": ["SUP-01"],
        "bf_thermal_events": ["TH-01"],
        "bf_gas_readings": ["GAS-01"],
        "bf_drills": ["DR-01"],
        "bf_incidents": ["INC-01"],
        "bf_insurance_inspections": ["INS-01"],
    }
    for table, codes in expected.items():
        assert [row["code"] for row in tables[table]] == codes, table
    enclosure_id = tables["bf_enclosures"][0]["id"]
    for table in expected:
        if table != "bf_enclosures":
            assert tables[table][0]["enclosure_id"] == enclosure_id, table
    assert tables["bf_incidents"][0]["thermal_event_id"] == tables["bf_thermal_events"][0]["id"]
    # Integer units survive export exactly.
    assert tables["bf_enclosures"][0]["capacity_wh"] == 800_000
    assert tables["bf_thermal_events"][0]["peak_temp_tenths_c"] == 925
    assert tables["bf_incidents"][0]["damage_cents"] == 2_500_000
    status, payload, _ = seeded("verify", str(export))
    assert status == 0 and payload["verify"]["valid"] is True  # type: ignore[index]


def test_audit_and_health_with_bessfire(seeded: Runner, tmp_path: Path) -> None:
    _full_chain(seeded)
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    actions = [row["action"] for row in document["tables"]["audit_log"]]
    for action in (
        "bfenclosure.add",
        "bfenclosure.status",
        "bfsuppression.add",
        "bfthermal.add",
        "bfthermal.status",
        "bfgas.add",
        "bfdrill.status",
        "bfincident.add",
        "bfincident.status",
        "bfinsurance.status",
    ):
        assert action in actions, action
    audit = document["tables"]["audit_log"]
    thermal = [row for row in audit if row["entity_code"] == "TH-01"]
    assert thermal[-1]["actor"] == "ops.two"
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["integrity"] == "ok"  # type: ignore[index]
    assert payload["health"]["schema_version"] == 70  # type: ignore[index]
    assert payload["health"]["schema_version"] == 70  # type: ignore[index]
    assert payload["health"]["schema_version"] == 70  # type: ignore[index]
    status, payload, _ = seeded("status")
    counts = payload["counts"]  # type: ignore[index]
    assert counts["bf_enclosures"] == 1
    assert counts["bf_incidents"] == 1
    backup = tmp_path / "backup.db"
    assert seeded("backup", str(backup))[0] == 0
    assert backup.exists()


def test_viewer_cannot_mutate_bessfire(seeded: Runner) -> None:
    bf_active_enclosure(seeded)
    ok(seeded, "user add ADMIN1 --name AdminOne --role admin", actor="ADMIN1")
    ok(seeded, "user add VIEWER1 --name ViewerOne --role viewer", actor="ADMIN1")
    # Reads stay open to the viewer; mutations are refused.
    assert seeded("bfenclosure", "list", actor="VIEWER1")[0] == 0
    assert (
        err(
            seeded,
            "bfthermal add TH-01 --enclosure ENC-01 --source bms"
            " --detected-on 2026-02-01 --rack-ref RACK-3 --peak-temp-c 92.5"
            " --rise-c-min 3.0 --severity major",
            actor="VIEWER1",
        )
        == "viewer_read_only"
    )
