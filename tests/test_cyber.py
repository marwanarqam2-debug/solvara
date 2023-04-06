"""OT devices, firmware catalogue, vulnerabilities and patch SLA."""

from __future__ import annotations

import pytest

from solvara.cyber import compare_versions, parse_version, version_behind
from solvara.cyber_vuln import parse_affected, severity_for_cvss, version_affected
from solvara.errors import ValidationError
from tests.conftest import Runner, err, err_status, ok, report_payload


def add_inverter(run: Runner, code: str = "INV-01") -> None:
    ok(run, f"asset add {code} --site SITE-01 --kind inverter --name Inv --rated-kw 500")


def add_device(run: Runner, code: str = "DEV-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "--asset": "INV-01",
        "--kind": "inverter_controller",
        "--firmware-version": "1.9",
        "--zone": "control",
    }
    fields.update(over)
    argv = ["otdevice", "add", code]
    for flag, value in fields.items():
        if value:
            argv += [flag, value]
    status, payload, _ = run(*argv)
    assert status == 0, payload
    return payload["ot_device"]  # type: ignore[index,return-value]


def add_firmware(run: Runner, code: str = "FW-01", version: str = "1.10", **over: str) -> dict:  # type: ignore[type-arg]
    argv = [
        "firmware",
        "add",
        code,
        "--device-kind",
        over.pop("--device-kind", "inverter_controller"),
        "--version",
        version,
        "--released-on",
        over.pop("--released-on", "2026-01-01"),
    ]
    for flag, value in over.items():
        argv += [flag] if value == "" else [flag, value]
    status, payload, _ = run(*argv)
    assert status == 0, payload
    return payload["firmware_release"]  # type: ignore[index,return-value]


def add_vuln(run: Runner, code: str = "CVE-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "--device-kind": "inverter_controller",
        "--title": "AuthBypass",
        "--affected-versions": "<1.10",
        "--cvss-bp": "9800",
        "--disclosed-on": "2026-01-01",
    }
    fields.update(over)
    argv = ["vuln", "add", code]
    for flag, value in fields.items():
        argv += [flag, value]
    status, payload, _ = run(*argv)
    assert status == 0, payload
    return payload["vulnerability"]  # type: ignore[index,return-value]


@pytest.mark.parametrize(
    ("left", "right", "expected"),
    [
        ("1.10", "1.9", 1),
        ("1.9", "1.10", -1),
        ("1.2", "1.2.0", 0),
        ("2", "2.0.0.0", 0),
        ("1.2.1", "1.2", 1),
        ("01.02", "1.2", 0),
        ("10.0", "9.9.9", 1),
    ],
)
def test_version_compare_exact_numeric_segments(left: str, right: str, expected: int) -> None:
    assert compare_versions(left, right) == expected
    assert version_behind(left, right) is (expected < 0)


@pytest.mark.parametrize("bad", ["", "1..2", "1.2.x", "v1.2", "1.2.3.4.5", "-1", "1."])
def test_version_parse_refuses_non_numeric(bad: str) -> None:
    with pytest.raises(ValidationError) as caught:
        parse_version(bad)
    assert caught.value.code == "bad_version"
    assert caught.value.exit_status == 2


@pytest.mark.parametrize(
    ("cvss_bp", "band"),
    [
        (0, "none"),
        (1, "low"),
        (3999, "low"),
        (4000, "medium"),
        (6999, "medium"),
        (7000, "high"),
        (8999, "high"),
        (9000, "critical"),
        (10000, "critical"),
    ],
)
def test_severity_bands_from_cvss_bp(cvss_bp: int, band: str) -> None:
    assert severity_for_cvss(cvss_bp) == band


@pytest.mark.parametrize("bad", [-1, 10001])
def test_cvss_out_of_range_refused(bad: int) -> None:
    with pytest.raises(ValidationError) as caught:
        severity_for_cvss(bad)
    assert caught.value.code == "cvss_out_of_range"


def test_affected_version_matching() -> None:
    assert parse_affected("1.9, <2.0, <=2.4.1") == ("1.9", "<2.0", "<=2.4.1")
    assert version_affected("1.9.0", "1.9,<2.0")
    assert version_affected("1.10", "<2.0")
    assert not version_affected("2.0", "<2.0")
    assert version_affected("2.4.1", "<=2.4.1")
    assert not version_affected("2.4.2", "<=2.4.1,1.9")
    with pytest.raises(ValidationError):
        parse_affected("1.9,1.9")
    with pytest.raises(ValidationError):
        parse_affected("<x")


def test_device_registration_rules(seeded: Runner) -> None:
    add_inverter(seeded)
    device = add_device(seeded, **{"--ip-ref": "10.0.0.1", "--firmware-version": "01.09"})
    assert device["firmware_version"] == "1.9" and device["zone_allowed"] is True
    assert device["site"] == "SITE-01" and device["status"] == "active"
    assert (
        err(
            seeded,
            "otdevice add DEV-02 --asset INV-01 --kind rtu"
            " --firmware-version 1.0 --zone field --ip-ref 10.0.0.1",
        )
        == "duplicate_ip_ref"
    )
    assert (
        err(
            seeded,
            "otdevice add DEV-01 --asset INV-01 --kind rtu" " --firmware-version 1.0 --zone field",
        )
        == "duplicate_code"
    )
    assert (
        err(
            seeded,
            "otdevice add DEV-03 --asset PV-01 --kind inverter_controller"
            " --firmware-version 1.0 --zone field",
        )
        == "device_asset_mismatch"
    )
    assert err_status(
        seeded,
        "otdevice add DEV-04 --asset INV-01 --kind rtu" " --firmware-version 1.x --zone field",
    ) == (2, "bad_version")
    assert (
        err(
            seeded,
            "otdevice add DEV-05 --asset NOPE-01 --kind rtu" " --firmware-version 1.0 --zone field",
        )
        == "asset_not_found"
    )
    ok(seeded, "asset add INV-02 --site SITE-01 --kind inverter --name Old --rated-kw 10")
    ok(seeded, "asset status INV-02 decommissioned")
    assert (
        err(
            seeded,
            "otdevice add DEV-06 --asset INV-02 --kind rtu" " --firmware-version 1.0 --zone field",
        )
        == "asset_closed"
    )


def test_device_status_lifecycle_and_filters(seeded: Runner) -> None:
    add_inverter(seeded)
    add_device(seeded)
    add_device(seeded, "DEV-02", **{"--kind": "network_switch", "--zone": "dmz"})
    assert ok(seeded, "otdevice status DEV-01 isolated")["ot_device"]["status"] == "isolated"
    assert ok(seeded, "otdevice status DEV-01 active")["ot_device"]["status"] == "active"
    assert err(seeded, "otdevice status DEV-01 active") == "already_in_status"
    ok(seeded, "otdevice status DEV-01 retired")
    assert err(seeded, "otdevice status DEV-01 active") == "bad_transition"
    listed = ok(seeded, "otdevice list --kind network_switch --zone dmz")["ot_devices"]
    assert [row["code"] for row in listed] == ["DEV-02"]
    assert ok(seeded, "otdevice list --site SITE-01 --status retired")["count"] == 1
    assert ok(seeded, "otdevice show DEV-02")["ot_device"]["zone_allowed"] is True
    assert err(seeded, "otdevice show DEV-99") == "ot_device_not_found"


def test_device_listing_unknown_filter_refused(seeded: Runner, db_path) -> None:  # type: ignore[no-untyped-def]
    from solvara.cyber import list_devices
    from solvara.store import Store

    with Store(db_path) as store:
        store.migrate()
        with pytest.raises(ValidationError) as caught:
            list_devices(store, bogus="x")
    assert caught.value.code == "unknown_filter"


def test_zones_report_flags_violations_and_multi_zone(seeded: Runner) -> None:
    add_inverter(seeded)
    add_device(seeded)
    add_device(seeded, "DEV-02", **{"--kind": "scada_server", "--zone": "field"})
    add_device(seeded, "DEV-03", **{"--kind": "network_switch", "--zone": "dmz"})
    report = report_payload(seeded, "zones", "otdevice zones", expect=1)
    assert report["by_zone"] == {"field": 1, "control": 1, "operations": 0, "dmz": 1}
    assert [row["code"] for row in report["violations"]] == ["DEV-02"]
    assert report["multi_zone_assets"] == [
        {"asset": "INV-01", "zones": ["control", "dmz", "field"]}
    ]
    ok(seeded, "otdevice status DEV-02 retired")
    clean = report_payload(seeded, "zones", "otdevice zones")
    assert clean["violation_count"] == 0 and clean["device_count"] == 2


def test_firmware_catalogue_and_behind_report(seeded: Runner) -> None:
    add_inverter(seeded)
    add_device(seeded)
    add_device(seeded, "DEV-02", **{"--firmware-version": "1.10"})
    add_firmware(seeded, "FW-09", "1.9")
    latest = add_firmware(seeded, "FW-10", "1.10", **{"--critical": ""})
    assert latest["critical"] is True
    assert (
        err(
            seeded,
            "firmware add FW-11 --device-kind inverter_controller"
            " --version 01.10 --released-on 2026-02-01",
        )
        == "duplicate_firmware"
    )
    report = report_payload(seeded, "behind", "otdevice behind", expect=1)
    assert report["count"] == 1 and report["critical_count"] == 1
    assert report["devices"][0]["code"] == "DEV-01"
    assert report["latest"]["inverter_controller"] == "1.10"
    assert report["latest"]["rtu"] is None
    filtered = report_payload(seeded, "behind", "otdevice behind --device-kind rtu")
    assert filtered["count"] == 0 and set(filtered["latest"]) == {"rtu"}
    ok(seeded, "firmware status FW-10 withdrawn")
    assert err(seeded, "firmware status FW-10 withdrawn") == "already_in_status"
    after = report_payload(seeded, "behind", "otdevice behind")
    assert after["count"] == 0 and after["latest"]["inverter_controller"] == "1.9"
    ok(seeded, "firmware status FW-10 available")
    assert ok(seeded, "firmware list --status available")["count"] == 2
    assert ok(seeded, "firmware show FW-10")["firmware_release"]["version"] == "1.10"
    assert err(seeded, "firmware show FW-99") == "firmware_release_not_found"
    ok(seeded, "otdevice status DEV-01 retired")
    assert report_payload(seeded, "behind", "otdevice behind")["count"] == 0


def test_vulnerability_sla_and_critical_exit(seeded: Runner) -> None:
    add_inverter(seeded)
    add_device(seeded)
    vuln = add_vuln(seeded)
    assert vuln["severity"] == "critical" and vuln["cvss"] == "9.8"
    report = report_payload(seeded, "vulnerable", "vuln vulnerable --as-of 2026-01-08", expect=1)
    assert report["critical_unpatched_count"] == 1 and report["overdue_count"] == 0
    exposure = report["exposures"][0]
    assert exposure["sla_due_on"] == "2026-01-08" and exposure["age_days"] == 7
    overdue = report_payload(seeded, "overdue", "vuln overdue --as-of 2026-01-20", expect=1)
    assert overdue["count"] == 1 and overdue["critical_count"] == 1
    assert overdue["exposures"][0]["days_overdue"] == 12
    assert err(seeded, "vuln patched CVE-01") == "still_vulnerable"
    assert err(seeded, "vuln accept CVE-01") == "segregation_of_duties"
    accepted = ok(seeded, "vuln accept CVE-01", actor="security.lead")["vulnerability"]
    assert accepted["status"] == "accepted" and accepted["accepted_by"] == "security.lead"
    clean = report_payload(seeded, "vulnerable", "vuln vulnerable --as-of 2026-01-20")
    assert clean["count"] == 0
    reopened = ok(seeded, "vuln reopen CVE-01")["vulnerability"]
    assert reopened["status"] == "open" and reopened["accepted_by"] is None
    assert err(seeded, "vuln reopen CVE-01") == "already_in_status"
    ok(seeded, "vuln mitigate CVE-01")
    mitigated = report_payload(seeded, "vulnerable", "vuln vulnerable --as-of 2026-01-20")
    assert mitigated["count"] == 1 and mitigated["critical_unpatched_count"] == 0
    ok(seeded, "otdevice status DEV-01 retired")
    patched = ok(seeded, "vuln patched CVE-01")["vulnerability"]
    assert patched["status"] == "patched"
    assert ok(seeded, "vuln list --severity critical --status patched")["count"] == 1
    assert ok(seeded, "vuln show CVE-01")["vulnerability"]["code"] == "CVE-01"
    assert err(seeded, "vuln show CVE-99") == "vulnerability_not_found"


def test_vulnerability_validation_and_sla_bands(seeded: Runner) -> None:
    add_inverter(seeded)
    add_device(seeded, **{"--kind": "rtu", "--zone": "field", "--firmware-version": "2.0"})
    high = add_vuln(
        seeded,
        "CVE-H",
        **{"--device-kind": "rtu", "--cvss-bp": "7500", "--affected-versions": "2.0"},
    )
    assert high["severity"] == "high"
    report = report_payload(seeded, "overdue", "vuln overdue --as-of 2026-01-31")
    assert report["count"] == 0  # high SLA is 30 days: due 2026-01-31
    report = report_payload(seeded, "overdue", "vuln overdue --as-of 2026-02-01", expect=1)
    assert report["exposures"][0]["sla_due_on"] == "2026-01-31"
    assert err_status(
        seeded,
        "vuln add CVE-X --device-kind rtu --title T"
        " --affected-versions 2.0 --cvss-bp 10001"
        " --disclosed-on 2026-01-01",
    ) == (2, "cvss_out_of_range")
    assert err_status(
        seeded,
        "vuln add CVE-X --device-kind rtu --title T"
        " --affected-versions 2.x --cvss-bp 5000"
        " --disclosed-on 2026-01-01",
    ) == (2, "bad_version")


def test_vulnerability_summary_posture(seeded: Runner) -> None:
    add_inverter(seeded)
    add_device(seeded)
    add_vuln(seeded)
    add_vuln(seeded, "CVE-02", **{"--cvss-bp": "5000", "--title": "WeakTls"})
    ok(seeded, "vuln mitigate CVE-02")
    report = report_payload(seeded, "summary", "vuln summary --as-of 2026-01-20", expect=1)
    assert report["total"] == 2 and report["open_critical_count"] == 1
    assert report["by_status"] == {"open": 1, "patched": 0, "mitigated": 1, "accepted": 0}
    assert report["by_severity"]["critical"]["open"] == 1
    assert report["by_severity"]["medium"]["mitigated"] == 1
    assert report["exposure_count"] == 2 and report["affected_device_count"] == 1
    assert report["overdue_count"] == 1 and report["sla_days"]["critical"] == 7
    ok(seeded, "vuln accept CVE-01", actor="security.lead")
    clean = report_payload(seeded, "summary", "vuln summary --as-of 2026-01-20")
    assert clean["open_critical_count"] == 0


def test_firmware_rollout_spread(seeded: Runner) -> None:
    add_inverter(seeded)
    add_device(seeded)
    add_device(seeded, "DEV-02", **{"--firmware-version": "1.10"})
    add_device(seeded, "DEV-03", **{"--firmware-version": "1.8"})
    ok(seeded, "otdevice status DEV-03 retired")
    add_firmware(seeded)
    report = report_payload(seeded, "rollout", "firmware rollout", expect=1)
    assert report["behind_count"] == 1
    kinds = {row["device_kind"]: row for row in report["kinds"]}
    controller = kinds["inverter_controller"]
    assert controller["latest_version"] == "1.10"
    assert controller["versions"] == {"1.9": 1, "1.10": 1}
    assert controller["on_latest_bp"] == 5000 and controller["on_latest"] == "50.00%"
    assert kinds["rtu"]["device_count"] == 0 and kinds["rtu"]["on_latest_bp"] is None
    ok(seeded, "otdevice status DEV-01 retired")
    assert report_payload(seeded, "rollout", "firmware rollout")["behind_count"] == 0


def test_empty_register_reports_are_clean(seeded: Runner) -> None:
    behind = report_payload(seeded, "behind", "otdevice behind")
    assert behind["count"] == 0 and behind["critical_count"] == 0
    zones = report_payload(seeded, "zones", "otdevice zones")
    assert zones["device_count"] == 0 and zones["violation_count"] == 0
    assert zones["multi_zone_assets"] == []
    summary = report_payload(seeded, "summary", "vuln summary --as-of 2026-01-01")
    assert summary["total"] == 0 and summary["exposure_count"] == 0
    rollout = report_payload(seeded, "rollout", "firmware rollout")
    assert rollout["behind_count"] == 0
    assert all(row["device_count"] == 0 for row in rollout["kinds"])
    vulnerable = report_payload(seeded, "vulnerable", "vuln vulnerable --as-of 2026-01-01")
    assert vulnerable["count"] == 0 and vulnerable["device_count"] == 0
    overdue = report_payload(seeded, "overdue", "vuln overdue --as-of 2026-01-01")
    assert overdue["count"] == 0 and overdue["critical_count"] == 0


def test_switch_may_sit_in_dmz_but_controller_may_not(seeded: Runner) -> None:
    add_inverter(seeded)
    switch = add_device(seeded, "DEV-SW", **{"--kind": "network_switch", "--zone": "dmz"})
    assert switch["zone_allowed"] is True
    controller = add_device(seeded, "DEV-CTL", **{"--zone": "dmz"})
    assert controller["zone_allowed"] is False
    report = report_payload(seeded, "zones", "otdevice zones", expect=1)
    assert [row["code"] for row in report["violations"]] == ["DEV-CTL"]
    assert report["by_zone"]["dmz"] == 2


def test_firmware_version_canonicalisation_in_catalogue(seeded: Runner) -> None:
    release = add_firmware(seeded, "FW-CANON", "02.04.01")
    assert release["version"] == "2.4.1"
    assert (
        err(
            seeded,
            "firmware add FW-DUP --device-kind inverter_controller"
            " --version 2.4.1 --released-on 2026-02-01",
        )
        == "duplicate_firmware"
    )
    other_kind = add_firmware(seeded, "FW-RTU", "2.4.1", **{"--device-kind": "rtu"})
    assert other_kind["device_kind"] == "rtu"


def test_vuln_affected_list_canonicalised_and_sorted_exposure(
    seeded: Runner,
) -> None:
    add_inverter(seeded)
    add_device(seeded)
    vuln = add_vuln(seeded, **{"--affected-versions": "01.09, <1.10", "--cvss-bp": "0"})
    assert vuln["affected_versions"] == "1.9,<1.10"
    assert vuln["severity"] == "none" and vuln["cvss"] == "0.0"
    report = report_payload(seeded, "vulnerable", "vuln vulnerable --as-of 2026-06-01")
    assert report["count"] == 1 and report["critical_unpatched_count"] == 0
    assert report["exposures"][0]["sla_due_on"] == "2027-01-01"


def test_device_note_and_ip_ref_optional(seeded: Runner) -> None:
    add_inverter(seeded)
    device = add_device(seeded, **{"--note": "CabinetA"})
    assert device["note"] == "CabinetA" and device["ip_ref"] == ""
    second = add_device(seeded, "DEV-02")
    assert second["ip_ref"] == "" and second["note"] == ""
    listed = ok(seeded, "otdevice list --asset INV-01")["ot_devices"]
    assert [row["code"] for row in listed] == ["DEV-01", "DEV-02"]


def test_firmware_note_and_critical_default(seeded: Runner) -> None:
    release = add_firmware(seeded, **{"--note": "VendorBulletin"})
    assert release["note"] == "VendorBulletin"
    assert release["critical"] is False and release["status"] == "available"
