"""Grid agreements, schedules, instructions and limit compliance."""

from __future__ import annotations

from tests.conftest import Runner, command

_AGREEMENT_DEFAULTS = {
    "--site": "SITE-01",
    "--operator": "Grid Operator",
    "--export-limit-kw": "800",
    "--starts-on": "2026-01-01",
    "--ends-on": "2027-01-01",
}


add_agreement = lambda run, code="AGR-01", **over: command(  # noqa: E731
    run, ("agreement", "add"), _AGREEMENT_DEFAULTS, code, **over
)


def active_agreement(run: Runner, code: str = "AGR-01", **over: str) -> None:
    assert add_agreement(run, code, **over)[0] == 0
    assert run("agreement", "status", code, "active")[0] == 0


def curtail(run: Runner, limit_kw: str) -> tuple[int, object, str]:
    return run(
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
        limit_kw,
    )


def compliance(run: Runner, site: str, **kw: bool) -> tuple[int, object, str]:
    return run(
        "compliance",
        "--site",
        site,
        "--from",
        "2026-06-01T00:00:00Z",
        "--to",
        "2026-06-01T04:00:00Z",
        **kw,  # type: ignore[arg-type]
    )


def limit_at(run: Runner, at: str) -> dict:  # type: ignore[type-arg]
    _, payload, _ = run("limit", "--site", "SITE-01", "--at", at)
    return payload["limit"]  # type: ignore[index,no-any-return]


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
    assert limit_at(seeded, "2026-06-01T00:00:00Z")["effective_limit_w"] == 1_000_000
    assert limit_at(seeded, "2026-06-01T00:00:00Z")["agreement"] is None
    assert seeded("agreement", "status", "AGR-01", "active")[0] == 0
    assert limit_at(seeded, "2026-06-01T00:00:00Z")["effective_limit_w"] == 800_000
    assert limit_at(seeded, "2026-06-01T00:00:00Z")["binding_source"] == "agreement"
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
    assert payload["error"] == "not_ended"  # type: ignore[index]
    status, _, _ = seeded("agreement", "status", "AGR-01", "draft")
    assert status == 1  # no way back to draft
    _, listing, _ = seeded("agreement", "list", "--site", "SITE-01", "--status", "active")
    assert listing["count"] == 1  # type: ignore[index]
    _, shown, _ = seeded("agreement", "show", "AGR-01")
    assert shown["grid_agreement"]["operator"] == "Grid Operator"  # type: ignore[index]
    status, _, text = seeded("agreement", "list", as_json=False)
    assert status == 0 and "AGR-01" in text


def test_agreement_validation(seeded: Runner) -> None:
    status, payload, _ = add_agreement(seeded, "AGR-01", **{"--export-limit-kw": "0"})
    assert status == 2
    assert payload["error"] == "non_positive_value"  # type: ignore[index]
    status, _, _ = add_agreement(seeded, "AGR-01", **{"--ends-on": "2026-01-01"})
    assert status == 2
    status, payload, _ = add_agreement(seeded, "AGR-01", **{"--site": "NOPE-01"})
    assert status == 1
    assert add_agreement(seeded, "AGR-01")[0] == 0
    status, payload, _ = add_agreement(seeded)
    assert status == 1
    assert payload["error"] == "duplicate_code"  # type: ignore[index]
    status, _, _ = seeded("agreement", "show", "NOPE-01")
    assert status == 1


_SCHEDULE_DEFAULTS = {
    "--agreement": "AGR-01",
    "--starts-at": "2026-06-01T10:00:00Z",
    "--ends-at": "2026-06-01T14:00:00Z",
    "--limit-kw": "300",
}


add_schedule = lambda run, code="SCH-01", **over: command(  # noqa: E731
    run, ("schedule", "add"), _SCHEDULE_DEFAULTS, code, **over
)


def test_schedule_tightens_and_validates(seeded: Runner) -> None:
    active_agreement(seeded)
    status, payload, _ = add_schedule(seeded, "SCH-01", **{"--label": "maintenance outage"})
    assert status == 0
    assert payload["grid_schedule"]["export_limit_kw"] == "300.000"  # type: ignore[index]
    found = limit_at(seeded, "2026-06-01T12:00:00Z")
    assert (found["effective_limit_w"], found["binding_source"]) == (300_000, "schedule")
    assert limit_at(seeded, "2026-06-01T15:00:00Z")["effective_limit_w"] == 800_000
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
    status, payload, _ = curtail(seeded, "900")
    assert status == 2
    assert payload["error"] == "curtailment_above_agreement"  # type: ignore[index]
    assert curtail(seeded, "250")[0] == 0
    assert limit_at(seeded, "2026-06-01T11:00:00Z")["effective_limit_w"] == 250_000
    assert limit_at(seeded, "2026-06-01T11:00:00Z")["binding_source"] == "curtailment"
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


_ISSUE_DEFAULTS = {
    "--site": "SITE-01",
    "--kind": "curtailment",
    "--issued-at": "2026-06-01T09:00:00Z",
    "--starts-at": "2026-06-01T10:00:00Z",
    "--ends-at": "2026-06-01T12:00:00Z",
    "--limit-kw": "200",
}


issue = lambda run, code="INS-01", **over: command(  # noqa: E731
    run, ("instruction", "issue"), _ISSUE_DEFAULTS, code, **over
)


def act(
    run: Runner,
    code: str,
    action: str,
    at: str,
    actor: str = "ops.lead",
    peak_kw: str | None = None,
) -> tuple[int, object, str]:
    extra = ("--measured-peak-kw", peak_kw) if peak_kw is not None else ()
    return run("instruction", action, code, "--at", at, *extra, actor=actor)


def test_instruction_workflow_creates_curtailment(seeded: Runner) -> None:
    active_agreement(seeded)
    status, payload, _ = issue(seeded, "INS-01")
    assert status == 0
    assert payload["grid_instruction"]["agreement"] == "AGR-01"  # type: ignore[index]
    # Complying before acknowledgement is refused.
    status, _, _ = act(seeded, "INS-01", "comply", "2026-06-01T09:30:00Z")
    assert status == 1
    status, _, _ = act(seeded, "INS-01", "ack", "2026-06-01T08:00:00Z")
    assert status == 2  # acknowledgement precedes issuance
    assert act(seeded, "INS-01", "ack", "2026-06-01T09:05:00Z")[0] == 0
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
    assert limit_at(seeded, "2026-06-01T11:00:00Z")["effective_limit_w"] == 200_000
    assert limit_at(seeded, "2026-06-01T11:00:00Z")["curtailments"] == ["INS-01-C"]
    # Verification: too early, then self-verification, then a second person.
    status, _, _ = act(
        seeded, "INS-01", "verify", "2026-06-01T11:00:00Z", actor="ops.lead", peak_kw="190"
    )
    assert status == 2
    status, payload, _ = act(
        seeded, "INS-01", "verify", "2026-06-01T12:30:00Z", actor="ops.tech", peak_kw="190"
    )
    assert status == 1
    assert payload["error"] == "segregation_of_duties"  # type: ignore[index]
    status, payload, _ = act(
        seeded, "INS-01", "verify", "2026-06-01T12:30:00Z", actor="ops.lead", peak_kw="190"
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
    assert act(seeded, "INS-05", "ack", "2026-06-01T09:05:00Z")[0] == 0
    assert act(seeded, "INS-05", "comply", "2026-06-01T09:10:00Z")[0] == 0
    assert limit_at(seeded, "2026-06-01T11:00:00Z")["effective_limit_w"] == 0
    assert limit_at(seeded, "2026-06-01T11:00:00Z")["binding_source"] == "curtailment"
    status, payload, _ = act(
        seeded, "INS-05", "verify", "2026-06-01T12:30:00Z", actor="ops.lead2", peak_kw="5"
    )
    assert status == 0
    assert payload["grid_instruction"]["compliant"] is False  # type: ignore[index]
    # Reconnect carries no limit and creates no curtailment.
    assert issue(seeded, "INS-06", **{"--kind": "reconnect", "--limit-kw": ""})[0] == 0
    assert act(seeded, "INS-06", "ack", "2026-06-01T09:05:00Z")[0] == 0
    status, payload, _ = act(seeded, "INS-06", "comply", "2026-06-01T09:10:00Z")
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
    status, payload, _ = compliance(seeded, "SITE-01")
    assert status == 1
    report = payload["compliance"]  # type: ignore[index]
    assert report["intervals"] == 3
    assert report["breach_count"] == 1
    assert report["excess_wh"] == 100_000
    assert report["peak_average_w"] == 900_000
    assert report["partial"] is True
    assert report["breaches"][0]["ceiling_w"] == 800_000
    status, _, text = compliance(seeded, "SITE-01", as_json=False)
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
    status, payload, _ = compliance(seeded, "SITE-02")
    assert status == 1  # unassessed is partial, never clean success
    report = payload["compliance"]  # type: ignore[index]
    assert report["unassessed_intervals"] == 1
    assert report["compliance_bp"] is None
    assert report["partial"] is True


def test_agreement_outlook_successor_coverage(seeded: Runner) -> None:
    active_agreement(seeded)
    status, payload, _ = seeded(
        "agreement", "outlook", "--as-of", "2026-12-01", "--within-days", "60"
    )
    assert status == 1  # expiring with no successor is a negative answer
    report = payload["outlook"]  # type: ignore[index]
    assert report["expiring_count"] == 1
    assert report["uncovered_count"] == 1
    assert report["expiring"][0]["days_remaining"] == 31
    assert report["expiring"][0]["covered"] is False
    # A draft successor starting at expiry covers the site.
    assert (
        add_agreement(seeded, "AGR-02", **{"--starts-on": "2027-01-01", "--ends-on": "2028-01-01"})[
            0
        ]
        == 0
    )
    status, payload, _ = seeded(
        "agreement", "outlook", "--as-of", "2026-12-01", "--within-days", "60"
    )
    assert status == 0
    assert payload["outlook"]["expiring"][0]["successor"] == "AGR-02"  # type: ignore[index]
    # Outside the horizon nothing is reported.
    status, payload, _ = seeded(
        "agreement", "outlook", "--as-of", "2026-01-01", "--within-days", "30"
    )
    assert status == 0
    assert payload["outlook"]["expiring_count"] == 0  # type: ignore[index]
    status, _, text = seeded(
        "agreement",
        "outlook",
        "--as-of",
        "2026-12-01",
        "--within-days",
        "60",
        as_json=False,
    )
    assert status == 0 and "AGR-01" in text


def test_instruction_error_paths(seeded: Runner) -> None:
    active_agreement(seeded)
    cases = [
        ({"--kind": "disconnect", "--limit-kw": "10"}, "bad_limit"),
        ({"--kind": "reconnect", "--limit-kw": "10"}, "bad_limit"),
    ]
    for index, (over, error) in enumerate(cases):
        status, payload, _ = issue(seeded, f"INS-E{index}", **over)
        assert (status, payload["error"]) == (2, error)  # type: ignore[index]
    assert issue(seeded, "INS-09")[0] == 0
    status, payload, _ = seeded("instruction", "reject", "INS-09", "--reason", "")
    assert (status, payload["error"]) == (2, "note_required")  # type: ignore[index]
    assert act(seeded, "INS-09", "ack", "2026-06-01T09:05:00Z")[0] == 0
    status, payload, _ = act(seeded, "INS-09", "comply", "2026-06-01T09:00:00Z")
    assert (status, payload["error"]) == (2, "bad_timestamp")  # type: ignore[index]
    status, payload, _ = act(seeded, "INS-09", "verify", "2026-06-01T12:30:00Z", peak_kw="100")
    assert (status, payload["error"]) == (1, "bad_transition")  # type: ignore[index]
    assert act(seeded, "INS-09", "comply", "2026-06-01T09:10:00Z")[0] == 0
    status, payload, _ = seeded("instruction", "reject", "INS-09", "--reason", "too late")
    assert (status, payload["error"]) == (1, "bad_transition")  # type: ignore[index]
    status, payload, _ = seeded(
        "agreement", "outlook", "--as-of", "2026-12-01", "--within-days", "-1"
    )
    assert (status, payload["error"]) == (2, "negative_value")  # type: ignore[index]


def test_instruction_long_code_derived_curtailment(seeded: Runner) -> None:
    active_agreement(seeded)
    code = "INS-" + "X" * 27  # 31 chars; derived curtailment code overflows
    assert issue(seeded, code)[0] == 0
    assert act(seeded, code, "ack", "2026-06-01T09:05:00Z")[0] == 0
    status, payload, _ = act(seeded, code, "comply", "2026-06-01T09:10:00Z")
    assert (status, payload["error"]) == (2, "bad_code")  # type: ignore[index]


def test_grid_refuses_decommissioned_site(seeded: Runner) -> None:
    assert (
        seeded(
            "site",
            "add",
            "SITE-09",
            "--name",
            "Closed",
            "--kind",
            "solar",
            "--grid-limit-kw",
            "100",
        )[0]
        == 0
    )
    assert seeded("site", "status", "SITE-09", "decommissioned")[0] == 0
    status, payload, _ = add_agreement(seeded, "AGR-09", **{"--site": "SITE-09"})
    assert (status, payload["error"]) == (1, "site_closed")  # type: ignore[index]
    status, payload, _ = seeded(
        "curtailment",
        "add",
        "CUR-09",
        "--site",
        "SITE-09",
        "--starts-at",
        "2026-06-01T10:00:00Z",
        "--ends-at",
        "2026-06-01T12:00:00Z",
        "--limit-kw",
        "50",
    )
    assert (status, payload["error"]) == (1, "site_closed")  # type: ignore[index]
    status, payload, _ = issue(seeded, "INS-10", **{"--site": "SITE-09"})
    assert (status, payload["error"]) == (1, "site_closed")  # type: ignore[index]


def test_compliance_full_stop_and_reset_interval(seeded: Runner) -> None:
    active_agreement(seeded)
    assert (
        seeded(
            "curtailment",
            "add",
            "CUR-00",
            "--site",
            "SITE-01",
            "--starts-at",
            "2026-06-01T00:00:00Z",
            "--ends-at",
            "2026-06-01T02:00:00Z",
            "--limit-kw",
            "0",
        )[0]
        == 0
    )
    assert seeded("meter", "add", "M-EXP-01", "--site", "SITE-01", "--kind", "export")[0] == 0
    assert (
        seeded(
            "reading",
            "add",
            "M-EXP-01",
            "--at",
            "2026-06-01T00:00:00Z",
            "--cumulative-kwh",
            "0",
        )[0]
        == 0
    )
    assert (
        seeded(
            "reading",
            "add",
            "M-EXP-01",
            "--at",
            "2026-06-01T01:00:00Z",
            "--cumulative-kwh",
            "50",
        )[0]
        == 0
    )
    status, payload, _ = compliance(seeded, "SITE-01")
    assert status == 1
    report = payload["compliance"]  # type: ignore[index]
    assert report["breaches"][0]["ceiling_w"] == 0
    assert report["excess_wh"] == 50_000


def test_entity_helper_guards(db_path: object) -> None:
    import pytest

    from solvara import entity
    from solvara.errors import ValidationError
    from solvara.store import Store

    with Store(db_path) as store:  # type: ignore[arg-type]
        store.migrate()
        with pytest.raises(ValueError, match="not a coded table"):
            entity.row_lookup("SELECT * FROM readings", "readings", "reading")
        with pytest.raises(ValidationError):
            entity.require_unique_code(store, "readings", "X-01", "reading")
        with pytest.raises(ValidationError):
            entity.list_filtered(store, "SELECT * FROM sites", (), "code", [("bad-col", 1)])
        with pytest.raises(ValidationError):
            from solvara import grid

            grid.list_agreements(store, bogus="x")  # type: ignore[call-arg]
        with pytest.raises(ValidationError):
            entity.asset_entity_row(store, "sites", "SITE-01", "site")
        with pytest.raises(ValidationError):
            entity.apply_status_change(
                store,
                "ops",
                table="readings",
                label="reading",
                row={"code": "X-01", "status": "a", "id": 1},
                target="b",
                transitions={"a": ("b",)},
                audit_action="x",
                entity="reading",
            )
        row = {"id": 1, "starts_on": "2026-01-01", "ends_on": "2027-01-01"}
        with pytest.raises(ValidationError):
            entity.overlapping_code(store, "readings", equals={}, statuses=("active",), row=row)
        with pytest.raises(ValidationError):
            entity.overlapping_code(
                store,
                "contracts",
                equals={"bad-col": 1},
                statuses=("active",),
                row=row,
            )
