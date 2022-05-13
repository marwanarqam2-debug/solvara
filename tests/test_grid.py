"""Grid agreements, schedules, instructions and limit compliance."""

from __future__ import annotations

from tests.conftest import Runner


def add_agreement(run: Runner, code: str = "AGR-01", **over: str) -> tuple[int, object, str]:
    fields = {
        "--site": "SITE-01",
        "--operator": "Grid Operator",
        "--export-limit-kw": "800",
        "--starts-on": "2026-01-01",
        "--ends-on": "2027-01-01",
    }
    fields.update(over)
    argv = ["agreement", "add", code]
    for flag, value in fields.items():
        if value:
            argv += [flag, value]
    return run(*argv)


def active_agreement(run: Runner, code: str = "AGR-01", **over: str) -> None:
    assert add_agreement(run, code, **over)[0] == 0
    assert run("agreement", "status", code, "active")[0] == 0


def test_agreement_lifecycle_and_overlap(seeded: Runner) -> None:
    status, payload, _ = add_agreement(
        seeded, **{"--import-limit-kw": "100", "--ramp-kw-per-min": "50", "--voltage-v": "33000"}
    )
    assert status == 0
    agreement = payload["grid_agreement"]  # type: ignore[index]
    assert agreement["export_limit_kw"] == "800.000"
    assert agreement["voltage_v"] == 33000
    assert agreement["status"] == "draft"
    # Draft agreements do not bind the effective limit yet.
    _, limit, _ = seeded("limit", "--site", "SITE-01", "--at", "2026-06-01T00:00:00Z")
    assert limit["limit"]["effective_limit_w"] == 1_000_000  # type: ignore[index]
    assert limit["limit"]["agreement"] is None  # type: ignore[index]
    assert seeded("agreement", "status", "AGR-01", "active")[0] == 0
    _, limit, _ = seeded("limit", "--site", "SITE-01", "--at", "2026-06-01T00:00:00Z")
    assert limit["limit"]["effective_limit_w"] == 800_000  # type: ignore[index]
    assert limit["limit"]["binding_source"] == "agreement"  # type: ignore[index]
    # A second overlapping agreement cannot activate.
    assert add_agreement(seeded, "AGR-02")[0] == 0
    status, payload, _ = seeded("agreement", "status", "AGR-02", "active")
    assert status == 1
    assert payload["error"] == "agreement_overlap"  # type: ignore[index]
    # Suspended still governs the slot; expiry before the end is refused.
    assert seeded("agreement", "status", "AGR-01", "suspended")[0] == 0
    status, payload, _ = seeded("agreement", "status", "AGR-02", "active")
    assert status == 1
    assert seeded("agreement", "status", "AGR-01", "active")[0] == 0
    status, payload, _ = seeded("agreement", "status", "AGR-01", "expired")
    assert status == 1
    assert payload["error"] == "agreement_not_ended"  # type: ignore[index]
    status, _, _ = seeded("agreement", "status", "AGR-01", "draft")
    assert status == 1  # no way back to draft
    _, listing, _ = seeded("agreement", "list", "--site", "SITE-01", "--status", "active")
    assert listing["count"] == 1  # type: ignore[index]
    _, shown, _ = seeded("agreement", "show", "AGR-01")
    assert shown["grid_agreement"]["operator"] == "Grid Operator"  # type: ignore[index]
    status, _, text = seeded("agreement", "list", as_json=False)
    assert status == 0 and "AGR-01" in text


def test_agreement_validation(seeded: Runner) -> None:
    status, payload, _ = add_agreement(seeded, **{"--export-limit-kw": "0"})
    assert status == 2
    assert payload["error"] == "non_positive_value"  # type: ignore[index]
    status, _, _ = add_agreement(seeded, **{"--ends-on": "2026-01-01"})
    assert status == 2
    status, payload, _ = add_agreement(seeded, **{"--site": "NOPE-01"})
    assert status == 1
    assert add_agreement(seeded)[0] == 0
    status, payload, _ = add_agreement(seeded)
    assert status == 1
    assert payload["error"] == "duplicate_code"  # type: ignore[index]
    status, _, _ = seeded("agreement", "show", "NOPE-01")
    assert status == 1


def add_schedule(run: Runner, code: str = "SCH-01", **over: str) -> tuple[int, object, str]:
    fields = {
        "--agreement": "AGR-01",
        "--starts-at": "2026-06-01T10:00:00Z",
        "--ends-at": "2026-06-01T14:00:00Z",
        "--limit-kw": "300",
    }
    fields.update(over)
    argv = ["schedule", "add", code]
    for flag, value in fields.items():
        if value:
            argv += [flag, value]
    return run(*argv)


def test_schedule_tightens_and_validates(seeded: Runner) -> None:
    active_agreement(seeded)
    status, payload, _ = add_schedule(seeded, **{"--label": "maintenance outage"})
    assert status == 0
    assert payload["grid_schedule"]["export_limit_kw"] == "300.000"  # type: ignore[index]
    _, inside, _ = seeded("limit", "--site", "SITE-01", "--at", "2026-06-01T12:00:00Z")
    assert inside["limit"]["effective_limit_w"] == 300_000  # type: ignore[index]
    assert inside["limit"]["binding_source"] == "schedule"  # type: ignore[index]
    _, outside, _ = seeded("limit", "--site", "SITE-01", "--at", "2026-06-01T15:00:00Z")
    assert outside["limit"]["effective_limit_w"] == 800_000  # type: ignore[index]
    status, payload, _ = add_schedule(seeded, "SCH-02", **{"--limit-kw": "900"})
    assert status == 2
    assert payload["error"] == "schedule_above_agreement"  # type: ignore[index]
    status, payload, _ = add_schedule(
        seeded,
        "SCH-03",
        **{"--starts-at": "2026-06-01T13:00:00Z", "--ends-at": "2026-06-01T16:00:00Z"},
    )
    assert status == 1
    assert payload["error"] == "schedule_overlap"  # type: ignore[index]
    status, payload, _ = add_schedule(
        seeded,
        "SCH-04",
        **{"--starts-at": "2027-06-01T10:00:00Z", "--ends-at": "2027-06-01T12:00:00Z"},
    )
    assert status == 2
    assert payload["error"] == "schedule_outside_agreement"  # type: ignore[index]
    _, listing, _ = seeded("schedule", "list", "--agreement", "AGR-01")
    assert listing["count"] == 1  # type: ignore[index]
    assert seeded("agreement", "status", "AGR-01", "terminated")[0] == 0
    status, payload, _ = add_schedule(
        seeded,
        "SCH-05",
        **{"--starts-at": "2026-07-01T10:00:00Z", "--ends-at": "2026-07-01T12:00:00Z"},
    )
    assert status == 1
    assert payload["error"] == "agreement_closed"  # type: ignore[index]


def test_curtailment_capped_by_agreement_and_headroom(seeded: Runner) -> None:
    active_agreement(seeded)
    status, payload, _ = seeded(
        "curtailment",
        "add",
        "CUR-01",
        "--site",
        "SITE-01",
        "--starts-at",
        "2026-06-01T10:00:00Z",
        "--ends-at",
        "2026-06-01T12:00:00Z",
        "--limit-kw",
        "900",
    )
    assert status == 2
    assert payload["error"] == "curtailment_above_agreement"  # type: ignore[index]
    assert (
        seeded(
            "curtailment",
            "add",
            "CUR-01",
            "--site",
            "SITE-01",
            "--starts-at",
            "2026-06-01T10:00:00Z",
            "--ends-at",
            "2026-06-01T12:00:00Z",
            "--limit-kw",
            "250",
        )[0]
        == 0
    )
    _, limit, _ = seeded("limit", "--site", "SITE-01", "--at", "2026-06-01T11:00:00Z")
    assert limit["limit"]["effective_limit_w"] == 250_000  # type: ignore[index]
    assert limit["limit"]["binding_source"] == "curtailment"  # type: ignore[index]
    # Operating rated is 750 kW: over the 250 kW ceiling, under 800 kW.
    status, payload, _ = seeded("headroom", "--site", "SITE-01", "--at", "2026-06-01T11:00:00Z")
    assert status == 1
    assert payload["headroom"]["over_limit"] is True  # type: ignore[index]
    assert payload["headroom"]["headroom_w"] == -500_000  # type: ignore[index]
    status, payload, _ = seeded("headroom", "--site", "SITE-01", "--at", "2026-06-02T11:00:00Z")
    assert status == 0
    assert payload["headroom"]["headroom_w"] == 50_000  # type: ignore[index]
    assert payload["headroom"]["utilisation_bp"] == 9375  # type: ignore[index]
    status, _, text = seeded(
        "headroom", "--site", "SITE-01", "--at", "2026-06-02T11:00:00Z", as_json=False
    )
    assert status == 0 and "headroom_w" in text


def issue(run: Runner, code: str = "INS-01", **over: str) -> tuple[int, object, str]:
    fields = {
        "--site": "SITE-01",
        "--kind": "curtailment",
        "--issued-at": "2026-06-01T09:00:00Z",
        "--starts-at": "2026-06-01T10:00:00Z",
        "--ends-at": "2026-06-01T12:00:00Z",
        "--limit-kw": "200",
    }
    fields.update(over)
    argv = ["instruction", "issue", code]
    for flag, value in fields.items():
        if value:
            argv += [flag, value]
    return run(*argv)


def test_instruction_workflow_creates_curtailment(seeded: Runner) -> None:
    active_agreement(seeded)
    status, payload, _ = issue(seeded)
    assert status == 0
    assert payload["grid_instruction"]["agreement"] == "AGR-01"  # type: ignore[index]
    # Complying before acknowledgement is refused.
    status, _, _ = seeded("instruction", "comply", "INS-01", "--at", "2026-06-01T09:30:00Z")
    assert status == 1
    status, _, _ = seeded("instruction", "ack", "INS-01", "--at", "2026-06-01T08:00:00Z")
    assert status == 2  # acknowledgement precedes issuance
    assert seeded("instruction", "ack", "INS-01", "--at", "2026-06-01T09:05:00Z")[0] == 0
    status, payload, _ = seeded(
        "instruction",
        "comply",
        "INS-01",
        "--at",
        "2026-06-01T09:10:00Z",
        actor="ops.tech",
    )
    assert status == 0
    assert payload["grid_instruction"]["curtailment"] == "INS-01-C"  # type: ignore[index]
    _, limit, _ = seeded("limit", "--site", "SITE-01", "--at", "2026-06-01T11:00:00Z")
    assert limit["limit"]["effective_limit_w"] == 200_000  # type: ignore[index]
    assert limit["limit"]["curtailments"] == ["INS-01-C"]  # type: ignore[index]
    # Verification: too early, then self-verification, then a second person.
    status, _, _ = seeded(
        "instruction",
        "verify",
        "INS-01",
        "--at",
        "2026-06-01T11:00:00Z",
        "--measured-peak-kw",
        "190",
        actor="ops.lead",
    )
    assert status == 2
    status, payload, _ = seeded(
        "instruction",
        "verify",
        "INS-01",
        "--at",
        "2026-06-01T12:30:00Z",
        "--measured-peak-kw",
        "190",
        actor="ops.tech",
    )
    assert status == 1
    assert payload["error"] == "segregation_of_duties"  # type: ignore[index]
    status, payload, _ = seeded(
        "instruction",
        "verify",
        "INS-01",
        "--at",
        "2026-06-01T12:30:00Z",
        "--measured-peak-kw",
        "190",
        actor="ops.lead",
    )
    assert status == 0
    assert payload["grid_instruction"]["compliant"] is True  # type: ignore[index]
    _, listing, _ = seeded("instruction", "list", "--status", "verified")
    assert listing["count"] == 1  # type: ignore[index]
    _, shown, _ = seeded("instruction", "show", "INS-01")
    assert shown["grid_instruction"]["measured_peak_w"] == 190_000  # type: ignore[index]


def test_instruction_kinds_and_exits(seeded: Runner) -> None:
    active_agreement(seeded)
    status, payload, _ = issue(seeded, "INS-02", **{"--limit-kw": ""})
    assert status == 2
    assert payload["error"] == "limit_required"  # type: ignore[index]
    status, payload, _ = issue(seeded, "INS-03", **{"--limit-kw": "900"})
    assert status == 2
    assert payload["error"] == "instruction_above_agreement"  # type: ignore[index]
    status, payload, _ = issue(seeded, "INS-04", **{"--issued-at": "2026-06-01T10:30:00Z"})
    assert status == 2
    assert payload["error"] == "instruction_issued_late"  # type: ignore[index]
    # Disconnect carries a zero ceiling and enforces a full stop.
    assert issue(seeded, "INS-05", **{"--kind": "disconnect", "--limit-kw": ""})[0] == 0
    assert seeded("instruction", "ack", "INS-05", "--at", "2026-06-01T09:05:00Z")[0] == 0
    assert seeded("instruction", "comply", "INS-05", "--at", "2026-06-01T09:10:00Z")[0] == 0
    _, limit, _ = seeded("limit", "--site", "SITE-01", "--at", "2026-06-01T11:00:00Z")
    assert limit["limit"]["effective_limit_w"] == 0  # type: ignore[index]
    assert limit["limit"]["binding_source"] == "curtailment"  # type: ignore[index]
    status, payload, _ = seeded(
        "instruction",
        "verify",
        "INS-05",
        "--at",
        "2026-06-01T12:30:00Z",
        "--measured-peak-kw",
        "5",
        actor="ops.lead2",
    )
    assert status == 0
    assert payload["grid_instruction"]["compliant"] is False  # type: ignore[index]
    # Reconnect carries no limit and creates no curtailment.
    assert issue(seeded, "INS-06", **{"--kind": "reconnect", "--limit-kw": ""})[0] == 0
    assert seeded("instruction", "ack", "INS-06", "--at", "2026-06-01T09:05:00Z")[0] == 0
    status, payload, _ = seeded("instruction", "comply", "INS-06", "--at", "2026-06-01T09:10:00Z")
    assert status == 0
    assert payload["grid_instruction"]["curtailment"] is None  # type: ignore[index]
    # Reject and cancel exits; termination blocked by a pending instruction.
    assert issue(seeded, "INS-07")[0] == 0
    status, _, _ = seeded("agreement", "status", "AGR-01", "terminated")
    assert status == 1
    status, payload, _ = seeded(
        "instruction", "reject", "INS-07", "--reason", "limit below minimum stable output"
    )
    assert status == 0
    assert payload["grid_instruction"]["status"] == "rejected"  # type: ignore[index]
    assert issue(seeded, "INS-08")[0] == 0
    assert seeded("instruction", "cancel", "INS-08")[0] == 0
    status, _, _ = seeded("instruction", "cancel", "INS-08")
    assert status == 1


def test_compliance_report_breaches_and_partial(seeded: Runner) -> None:
    active_agreement(seeded)
    assert seeded("meter", "add", "M-EXP-01", "--site", "SITE-01", "--kind", "export")[0] == 0
    readings = [
        ("2026-06-01T00:00:00Z", "0"),
        ("2026-06-01T01:00:00Z", "400"),  # 400 kW average: compliant
        ("2026-06-01T02:00:00Z", "1300"),  # 900 kW average: breach of 800
        ("2026-06-01T03:00:00Z", "1700"),  # 400 kW, estimated: partial
    ]
    for at, value in readings:
        extra = ("--quality", "estimated") if at.endswith("03:00:00Z") else ()
        assert (
            seeded("reading", "add", "M-EXP-01", "--at", at, "--cumulative-kwh", value, *extra)[0]
            == 0
        )
    status, payload, _ = seeded(
        "compliance",
        "--site",
        "SITE-01",
        "--from",
        "2026-06-01T00:00:00Z",
        "--to",
        "2026-06-01T04:00:00Z",
    )
    assert status == 1
    report = payload["compliance"]  # type: ignore[index]
    assert report["intervals"] == 3
    assert report["breach_count"] == 1
    assert report["excess_wh"] == 100_000
    assert report["peak_average_w"] == 900_000
    assert report["partial"] is True
    assert report["breaches"][0]["ceiling_w"] == 800_000
    status, _, text = seeded(
        "compliance",
        "--site",
        "SITE-01",
        "--from",
        "2026-06-01T00:00:00Z",
        "--to",
        "2026-06-01T04:00:00Z",
        as_json=False,
    )
    assert status == 1 and "breaches" in text


def test_compliance_unassessed_without_ceiling(seeded: Runner) -> None:
    assert (
        seeded(
            "site",
            "add",
            "SITE-02",
            "--name",
            "No Limit",
            "--kind",
            "solar",
            "--grid-limit-kw",
            "0",
        )[0]
        == 0
    )
    assert seeded("meter", "add", "M-EXP-02", "--site", "SITE-02", "--kind", "export")[0] == 0
    for at, value in (("2026-06-01T00:00:00Z", "0"), ("2026-06-01T01:00:00Z", "100")):
        assert seeded("reading", "add", "M-EXP-02", "--at", at, "--cumulative-kwh", value)[0] == 0
    status, payload, _ = seeded(
        "compliance",
        "--site",
        "SITE-02",
        "--from",
        "2026-06-01T00:00:00Z",
        "--to",
        "2026-06-01T02:00:00Z",
    )
    assert status == 1  # unassessed is partial, never clean success
    report = payload["compliance"]  # type: ignore[index]
    assert report["unassessed_intervals"] == 1
    assert report["compliance_bp"] is None
    assert report["partial"] is True
