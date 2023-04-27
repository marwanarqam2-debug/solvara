"""Patch campaigns: enrolment, segregation, device effects, coverage."""

from __future__ import annotations

import json
from pathlib import Path

from solvara.schema import SCHEMA_VERSION
from tests.conftest import Runner, err, err_status, ok
from tests.test_cyber import add_device, add_firmware, add_inverter, add_vuln


def fleet(run: Runner) -> None:
    """INV-01 with DEV-01/DEV-02 on 1.9 and firmware 1.10 catalogued."""
    add_inverter(run)
    add_device(run)
    add_device(run, "DEV-02")
    add_firmware(run)


def draft(run: Runner, code: str = "PC-01") -> dict:  # type: ignore[type-arg]
    return ok(
        run,
        f"patch add {code} --title JanuaryPatch --device-kind inverter_controller"
        " --target-version 1.10",
    )["patch_campaign"]


def running(run: Runner, code: str = "PC-01") -> None:
    draft(run, code)
    ok(run, f"patch device-add {code} --device DEV-01")
    ok(run, f"patch device-add {code} --device DEV-02")
    ok(run, f"patch approve {code}", actor="security.lead")
    ok(run, f"patch start {code}")


def test_campaign_target_must_be_catalogued_and_available(seeded: Runner) -> None:
    fleet(seeded)
    assert err_status(
        seeded,
        "patch add PC-01 --title T --device-kind inverter_controller" " --target-version 9.9",
    ) == (2, "firmware_not_found")
    assert err_status(
        seeded,
        "patch add PC-01 --title T --device-kind inverter_controller" " --target-version 1.x",
    ) == (2, "bad_version")
    ok(seeded, "firmware status FW-01 withdrawn")
    assert (
        err(
            seeded,
            "patch add PC-01 --title T --device-kind inverter_controller" " --target-version 1.10",
        )
        == "firmware_withdrawn"
    )
    ok(seeded, "firmware status FW-01 available")
    campaign = draft(seeded)
    assert campaign["status"] == "draft" and campaign["coverage_bp"] is None
    assert (
        err(
            seeded,
            "patch add PC-01 --title T --device-kind inverter_controller" " --target-version 1.10",
        )
        == "duplicate_code"
    )
    assert err(seeded, "patch approve PC-01", actor="security.lead") == "campaign_empty"
    assert err(seeded, "patch start PC-01") == "bad_transition"
    assert err(seeded, "patch show PC-99") == "patch_campaign_not_found"


def test_enrolment_rules(seeded: Runner) -> None:
    fleet(seeded)
    add_device(seeded, "DEV-RTU", **{"--kind": "rtu", "--zone": "field"})
    add_device(seeded, "DEV-NEW", **{"--firmware-version": "1.10"})
    add_device(seeded, "DEV-OLD", **{"--firmware-version": "1.8"})
    ok(seeded, "otdevice status DEV-OLD retired")
    draft(seeded)
    assert err(seeded, "patch device-add PC-01 --device DEV-RTU") == "device_kind_mismatch"
    assert err(seeded, "patch device-add PC-01 --device DEV-NEW") == "already_at_target"
    assert err(seeded, "patch device-add PC-01 --device DEV-OLD") == "device_retired"
    assert err(seeded, "patch device-remove PC-01 --device DEV-01") == "not_in_campaign"
    ok(seeded, "patch device-add PC-01 --device DEV-01")
    assert err(seeded, "patch device-add PC-01 --device DEV-01") == "device_in_campaign"
    draft(seeded, "PC-02")
    assert err(seeded, "patch device-add PC-02 --device DEV-01") == "device_in_campaign"
    removed = ok(seeded, "patch device-remove PC-01 --device DEV-01")["patch_campaign"]
    assert removed["device_count"] == 0
    ok(seeded, "patch device-add PC-01 --device DEV-01")
    assert err(seeded, "patch approve PC-01") == "segregation_of_duties"
    ok(seeded, "patch approve PC-01", actor="security.lead")
    assert err(seeded, "patch device-add PC-01 --device DEV-02") == "bad_transition"
    assert err(seeded, "patch device-remove PC-01 --device DEV-01") == "bad_transition"
    cancelled = ok(seeded, "patch cancel PC-02")["patch_campaign"]
    assert cancelled["status"] == "cancelled"
    listed = ok(seeded, "patch list --status approved")["patch_campaigns"]
    assert [row["code"] for row in listed] == ["PC-01"]


def test_patch_device_updates_firmware_and_coverage(seeded: Runner) -> None:
    fleet(seeded)
    add_vuln(seeded)
    running(seeded)
    assert err(seeded, "patch complete PC-01", actor="ops.lead") == "campaign_open"
    failed = ok(seeded, "patch device-fail PC-01 --device DEV-01 --note Timeout")
    assert failed["patch_campaign"]["counts"]["failed"] == 1
    assert err(seeded, "patch device-fail PC-01 --device DEV-01") == "already_in_status"
    patched = ok(seeded, "patch device-patch PC-01 --device DEV-01")["patch_campaign"]
    assert patched["coverage_bp"] == 5000 and patched["coverage"] == "50.00%"
    line = patched["devices"][0]
    assert line["from_version"] == "1.9" and line["to_version"] == "1.10"
    assert line["current_version"] == "1.10" and line["patched_by"] == "ops.lead"
    device = ok(seeded, "otdevice show DEV-01")["ot_device"]
    assert device["firmware_version"] == "1.10"
    assert err(seeded, "patch device-patch PC-01 --device DEV-01") == "already_in_status"
    assert err(seeded, "patch device-skip PC-01 --device DEV-01 --note Done") == (
        "already_in_status"
    )
    assert err_status(seeded, "patch device-skip PC-01 --device DEV-02") == (
        2,
        "note_required",
    )
    ok(seeded, "patch device-skip PC-01 --device DEV-02 --note AwaitingOutage")
    assert err(seeded, "patch complete PC-01", actor="security.lead") == ("segregation_of_duties")
    completed = ok(seeded, "patch complete PC-01")["patch_campaign"]
    assert completed["status"] == "completed" and completed["coverage_bp"] == 5000
    assert err(seeded, "patch cancel PC-01") == "bad_transition"
    # DEV-02 was skipped, so the vulnerability still has a live device.
    assert err(seeded, "vuln patched CVE-01") == "still_vulnerable"
    audit = ok(seeded, "audit --entity patch_campaign")["audit"]
    assert {row["action"] for row in audit} >= {
        "patch.add",
        "patch.device_add",
        "patch.approved",
        "patch.in_progress",
        "patch.device_patch",
        "patch.device_failed",
        "patch.device_skipped",
        "patch.completed",
    }
    device_audit = ok(seeded, "audit --entity ot_device")["audit"]
    assert any(row["action"] == "otdevice.firmware" for row in device_audit)


def test_patch_outcomes_require_running_campaign_and_member(seeded: Runner) -> None:
    fleet(seeded)
    draft(seeded)
    ok(seeded, "patch device-add PC-01 --device DEV-01")
    assert err(seeded, "patch device-patch PC-01 --device DEV-01") == "bad_transition"
    ok(seeded, "patch approve PC-01", actor="security.lead")
    ok(seeded, "patch start PC-01")
    assert err(seeded, "patch device-patch PC-01 --device DEV-02") == "not_in_campaign"
    ok(seeded, "otdevice status DEV-01 retired")
    assert err(seeded, "patch device-patch PC-01 --device DEV-01") == "device_retired"
    ok(seeded, "patch device-skip PC-01 --device DEV-01 --note Retired")
    assert ok(seeded, "patch complete PC-01")["patch_campaign"]["coverage_bp"] == 0


def test_cyber_text_output(seeded: Runner) -> None:
    fleet(seeded)
    status, _payload, text = seeded("otdevice", "list", as_json=False)
    assert status == 0 and "DEV-01" in text
    draft(seeded)
    status, _payload, text = seeded("patch", "list", as_json=False)
    assert status == 0 and "PC-01" in text


def test_cyber_leaves_mutating_and_docs(seeded: Runner) -> None:
    from solvara.cli import MUTATING, build_parser, leaf_commands

    leaves = leaf_commands(build_parser())
    expected_mutating = {
        "otdevice add",
        "otdevice status",
        "firmware add",
        "firmware status",
        "vuln add",
        "vuln accept",
        "vuln mitigate",
        "vuln patched",
        "vuln reopen",
        "patch add",
        "patch device-add",
        "patch device-remove",
        "patch approve",
        "patch start",
        "patch device-patch",
        "patch device-fail",
        "patch device-skip",
        "patch complete",
        "patch cancel",
    }
    expected_reads = {
        "otdevice list",
        "otdevice show",
        "otdevice behind",
        "otdevice zones",
        "firmware list",
        "firmware show",
        "firmware rollout",
        "vuln list",
        "vuln show",
        "vuln summary",
        "vuln vulnerable",
        "vuln overdue",
        "patch list",
        "patch show",
    }
    for leaf in expected_mutating:
        assert leaf in leaves and leaf in MUTATING, leaf
    for leaf in expected_reads:
        assert leaf in leaves and leaf not in MUTATING, leaf
    docs = Path("docs/commands.md").read_text()
    for leaf in expected_mutating | expected_reads:
        assert f"`{leaf}" in docs, leaf


def test_new_tables_export_at_current_schema(seeded: Runner, tmp_path: Path) -> None:
    fleet(seeded)
    add_vuln(seeded)
    running(seeded)
    ok(seeded, "patch device-patch PC-01 --device DEV-01")
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == SCHEMA_VERSION  # type: ignore[index]
    counts = payload["counts"]  # type: ignore[index]
    assert counts["ot_devices"] == 2 and counts["campaign_devices"] == 2
    export_path = tmp_path / "export.json"
    assert seeded("export", str(export_path))[0] == 0
    document = json.loads(export_path.read_text())
    assert document["schema_version"] == SCHEMA_VERSION
    assert document["tables"]["vulnerabilities"][0]["severity"] == "critical"
    assert document["tables"]["campaign_devices"][0]["status"] == "patched"
    assert seeded("verify", str(export_path))[0] == 0


def test_cancelled_campaign_frees_devices_for_reenrolment(seeded: Runner) -> None:
    fleet(seeded)
    draft(seeded)
    ok(seeded, "patch device-add PC-01 --device DEV-01")
    ok(seeded, "patch cancel PC-01")
    draft(seeded, "PC-02")
    enrolled = ok(seeded, "patch device-add PC-02 --device DEV-01")["patch_campaign"]
    assert enrolled["device_count"] == 1
    assert enrolled["devices"][0]["from_version"] == "1.9"


def test_completed_campaign_frees_unpatched_devices(seeded: Runner) -> None:
    fleet(seeded)
    running(seeded)
    ok(seeded, "patch device-skip PC-01 --device DEV-01 --note LaterWindow")
    ok(seeded, "patch device-skip PC-01 --device DEV-02 --note LaterWindow")
    completed = ok(seeded, "patch complete PC-01")["patch_campaign"]
    assert completed["coverage_bp"] == 0 and completed["counts"]["skipped"] == 2
    draft(seeded, "PC-02")
    ok(seeded, "patch device-add PC-02 --device DEV-01")
    ok(seeded, "patch device-add PC-02 --device DEV-02")
    assert ok(seeded, "patch show PC-02")["patch_campaign"]["device_count"] == 2


def test_isolated_device_still_counts_as_exposed(seeded: Runner) -> None:
    fleet(seeded)
    add_vuln(seeded)
    ok(seeded, "otdevice status DEV-01 isolated")
    ok(seeded, "otdevice status DEV-02 isolated")
    status, payload, _ = seeded("vuln", "vulnerable", "--as-of", "2026-01-02")
    assert status == 1
    report = payload["vulnerable"]  # type: ignore[index]
    assert report["count"] == 2
    assert {row["device_status"] for row in report["exposures"]} == {"isolated"}


def test_accept_from_mitigated_keeps_segregation(seeded: Runner) -> None:
    fleet(seeded)
    add_vuln(seeded)
    ok(seeded, "vuln mitigate CVE-01")
    assert err(seeded, "vuln accept CVE-01") == "segregation_of_duties"
    accepted = ok(seeded, "vuln accept CVE-01", actor="security.lead")["vulnerability"]
    assert accepted["status"] == "accepted"
    reopened = ok(seeded, "vuln reopen CVE-01")["vulnerability"]
    assert reopened["accepted_by"] is None and reopened["status"] == "open"


def test_viewer_cannot_mutate_cyber_registers(seeded: Runner) -> None:
    fleet(seeded)
    ok(seeded, "user add ADMIN1 --name Ada --role admin", actor="ADMIN1")
    ok(seeded, "user add VIEWER1 --name Vic --role viewer", actor="ADMIN1")
    status, payload, _ = seeded(
        "otdevice",
        "add",
        "DEV-09",
        "--asset",
        "INV-01",
        "--kind",
        "rtu",
        "--firmware-version",
        "1.0",
        "--zone",
        "field",
        actor="VIEWER1",
    )
    assert status == 1 and payload["error"] == "viewer_read_only"  # type: ignore[index]
    status, payload, _ = seeded("otdevice", "list", actor="VIEWER1")
    assert status == 0 and payload["count"] == 2  # type: ignore[index]
    status, payload, _ = seeded("vuln", "vulnerable", "--as-of", "2026-01-02", actor="VIEWER1")
    assert status == 0


def test_cyber_export_import_round_trip(seeded: Runner, tmp_path: Path) -> None:
    fleet(seeded)
    add_vuln(seeded)
    running(seeded)
    ok(seeded, "patch device-patch PC-01 --device DEV-01")
    export_path = tmp_path / "cyber-export.json"
    assert seeded("export", str(export_path))[0] == 0
    document = json.loads(export_path.read_text())
    assert document["tables"]["ot_devices"][0]["firmware_version"] == "1.10"
    assert document["tables"]["patch_campaigns"][0]["target_version"] == "1.10"
    assert seeded("verify", str(export_path))[0] == 0
    health = ok(seeded, "health")["health"]
    assert health["schema_version"] == SCHEMA_VERSION and health["status"] == "ok"


def test_patch_campaign_list_filters_and_text(seeded: Runner) -> None:
    fleet(seeded)
    draft(seeded)
    draft(seeded, "PC-02")
    ok(seeded, "patch cancel PC-02")
    drafts = ok(seeded, "patch list --status draft")["patch_campaigns"]
    assert [row["code"] for row in drafts] == ["PC-01"]
    by_kind = ok(seeded, "patch list --device-kind inverter_controller")["patch_campaigns"]
    assert len(by_kind) == 2
    assert ok(seeded, "patch list --device-kind rtu")["count"] == 0
    status, _payload, text = seeded("patch", "show", "PC-01", as_json=False)
    assert status == 0 and "PC-01" in text and "draft" in text
