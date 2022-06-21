"""Safety incidents, corrective actions, site access permits."""

from tests.conftest import Runner
from tests.test_indexation import err, ok


def _incident(run: Runner, actor: str = "ops.lead") -> dict:  # type: ignore[type-arg]
    return ok(
        run,
        "incident report INC-01 --site SITE-01 --kind near_miss"
        " --severity major --occurred-at 2026-03-01T09:00:00Z"
        " --description DroppedToolFromTower --asset PV-01",
        actor=actor,
    )["incident"]


def test_incident_investigation_lifecycle(seeded: Runner) -> None:
    incident = _incident(seeded)
    assert incident["status"] == "reported"
    # Major incident: reporter cannot investigate their own report.
    assert err(seeded, "incident investigate INC-01") == "segregation_of_duties"
    assert (
        err(seeded, "incident root-cause INC-01 --root-cause Haste", actor="safety.lead")
        == "bad_transition"
    )
    ok(seeded, "incident investigate INC-01", actor="safety.lead")
    ok(
        seeded,
        "action add ACT-01 --incident INC-01 --title ToolboxTalk"
        " --owner tech.a --due-on 2026-03-10",
    )
    ok(
        seeded,
        "action add ACT-02 --incident INC-01 --title LanyardAudit"
        " --owner tech.b --due-on 2026-03-05",
    )
    ok(
        seeded,
        "incident root-cause INC-01 --root-cause NoToolLanyardProcedure",
        actor="safety.lead",
    )
    assert err(seeded, "incident close INC-01", actor="safety.lead") == "actions_open"
    overdue = ok(seeded, "action overdue --as-of 2026-03-12")["overdue"]
    assert [a["code"] for a in overdue["actions"]] == ["ACT-02", "ACT-01"]
    assert overdue["actions"][0]["days_overdue"] == 7
    ok(seeded, "action complete ACT-01", actor="tech.a")
    assert err(seeded, "action verify ACT-01", actor="tech.a") == "segregation_of_duties"
    ok(seeded, "action verify ACT-01", actor="safety.lead")
    ok(seeded, "action cancel ACT-02")
    closed = ok(seeded, "incident close INC-01", actor="safety.lead")["incident"]
    assert closed["status"] == "closed"
    assert closed["root_cause"] == "NoToolLanyardProcedure"
    shown = ok(seeded, "incident show INC-01")["incident"]
    assert [a["status"] for a in shown["actions"]] == ["cancelled", "verified"]
    summary = ok(seeded, "incident summary --site SITE-01")["summary"]
    assert summary["open_incidents"] == 0
    assert summary["by_severity"]["major"] == {"total": 1, "open": 0, "closed": 1}
    assert (
        err(
            seeded,
            "action add ACT-03 --incident INC-01 --title Late"
            " --owner tech.a --due-on 2026-04-01",
        )
        == "incident_closed"
    )


def test_incident_validation(seeded: Runner) -> None:
    ok(seeded, "site add SITE-02 --name SouthField --kind solar --grid-limit-kw 500")
    assert (
        err(
            seeded,
            "incident report INC-X --site SITE-02 --kind injury --severity minor"
            " --occurred-at 2026-03-01T09:00:00Z --description Fall --asset PV-01",
        )
        == "asset_site_mismatch"
    )
    assert (
        err(
            seeded,
            "incident report INC-X --site SITE-01 --kind injury --severity minor"
            " --occurred-at 2026-03-01T09:00:00Z --description Fall --fault F-99",
        )
        == "not_found"
    )
    # Minor incidents may be investigated by the reporter.
    ok(
        seeded,
        "incident report INC-02 --site SITE-01 --kind equipment"
        " --severity minor --occurred-at 2026-03-02T09:00:00Z"
        " --description CrackedPanel",
    )
    ok(seeded, "incident investigate INC-02")
    listed = ok(seeded, "incident list --severity minor --status investigating")["incidents"]
    assert [i["code"] for i in listed] == ["INC-02"]
    actions = ok(seeded, "action list --status open")["actions"]
    assert actions == []


def _access(run: Runner, code: str, extra: str = "") -> dict:  # type: ignore[type-arg]
    return ok(
        run,
        f"access request {code} --site SITE-01 --visitor JaneDoe"
        " --kind contractor --host ops.lead"
        " --valid-from 2026-03-10T08:00:00Z --valid-to 2026-03-10T17:00:00Z"
        f" {extra}",
    )["access_permit"]


def test_access_induction_escort_and_muster(seeded: Runner) -> None:
    _access(seeded, "ACC-01")
    assert err(seeded, "access approve ACC-01", actor="safety.lead") == "induction_required"
    _access(seeded, "ACC-02", "--induction-completed --company AcmeSolar")
    assert err(seeded, "access approve ACC-02") == "segregation_of_duties"
    ok(seeded, "access approve ACC-02", actor="safety.lead")
    assert err(seeded, "access check-in ACC-02 --at 2026-03-10T07:00:00Z") == "outside_validity"
    ok(seeded, "access check-in ACC-02 --at 2026-03-10T08:30:00Z")
    on_site = ok(seeded, "access on-site --site SITE-01")["on_site"]
    assert on_site["count"] == 1
    assert on_site["people"][0]["visitor_name"] == "JaneDoe"
    # A second live permit for the same person cannot check in.
    _access(seeded, "ACC-03", "--induction-completed")
    ok(seeded, "access approve ACC-03", actor="safety.lead")
    assert err(seeded, "access check-in ACC-03 --at 2026-03-10T09:00:00Z") == "already_on_site"
    assert err(seeded, "access check-out ACC-02 --at 2026-03-10T08:00:00Z") == "bad_period"
    ok(seeded, "access check-out ACC-02 --at 2026-03-10T16:00:00Z")
    assert ok(seeded, "access on-site")["on_site"]["count"] == 0
    unused = ok(seeded, "access unused --as-of 2026-03-11T00:00:00Z")["unused"]
    assert [p["code"] for p in unused["permits"]] == ["ACC-03"]


def test_visitor_escort_and_denial(seeded: Runner) -> None:
    ok(
        seeded,
        "access request ACC-V --site SITE-01 --visitor GuestOne"
        " --kind visitor --host ops.lead"
        " --valid-from 2026-03-10T08:00:00Z --valid-to 2026-03-10T12:00:00Z",
    )
    assert err(seeded, "access approve ACC-V", actor="safety.lead") == "escort_required"
    denied = ok(seeded, "access deny ACC-V", actor="safety.lead")["access_permit"]
    assert denied["status"] == "denied"
    ok(
        seeded,
        "access request ACC-W --site SITE-01 --visitor GuestTwo"
        " --kind visitor --host ops.lead --escort tech.a"
        " --valid-from 2026-03-10T08:00:00Z --valid-to 2026-03-10T12:00:00Z",
    )
    ok(seeded, "access approve ACC-W", actor="safety.lead")
    cancelled = ok(seeded, "access cancel ACC-W")["access_permit"]
    assert cancelled["status"] == "cancelled"
    listed = ok(seeded, "access list --kind visitor")["access_permits"]
    assert [p["code"] for p in listed] == ["ACC-V", "ACC-W"]
    shown = ok(seeded, "access show ACC-W")["access_permit"]
    assert shown["escort_name"] == "tech.a"
    assert (
        err(
            seeded,
            "access request ACC-X --site SITE-01 --visitor Late"
            " --kind delivery --host ops.lead"
            " --valid-from 2026-03-10T12:00:00Z"
            " --valid-to 2026-03-10T08:00:00Z",
        )
        == "bad_period"
    )


def test_more_safety_error_paths(seeded: Runner) -> None:
    _incident(seeded)
    assert err(seeded, "incident close INC-01", actor="safety.lead") == "bad_transition"
    ok(seeded, "incident investigate INC-01", actor="safety.lead")
    assert err(seeded, "incident investigate INC-01", actor="safety.lead") == "bad_transition"
    status, payload, _ = seeded(
        "incident", "root-cause", "INC-01", "--root-cause", "", actor="safety.lead"
    )
    assert (status, payload["error"]) == (2, "note_required")  # type: ignore[index]
    ok(seeded, "incident root-cause INC-01 --root-cause ProcedureGap", actor="safety.lead")
    ok(
        seeded,
        "action add ACT-01 --incident INC-01 --title Fix --owner tech.a" " --due-on 2026-03-10",
    )
    assert err(seeded, "action verify ACT-01", actor="safety.lead") == "bad_transition"
    ok(seeded, "action complete ACT-01", actor="tech.a")
    assert err(seeded, "action complete ACT-01", actor="tech.a") == "bad_transition"
    assert err(seeded, "action cancel ACT-01") == "bad_transition"
    listed = ok(seeded, "action list --incident INC-01 --owner tech.a")["actions"]
    assert [a["code"] for a in listed] == ["ACT-01"]
    summary = ok(seeded, "incident summary")["summary"]
    assert summary["open_incidents"] == 1


def test_more_access_error_paths(seeded: Runner) -> None:
    _access(seeded, "ACC-01", "--induction-completed")
    assert err(seeded, "access check-in ACC-01 --at 2026-03-10T09:00:00Z") == "bad_transition"
    ok(seeded, "access approve ACC-01", actor="safety.lead")
    assert err(seeded, "access approve ACC-01", actor="safety.lead") == "bad_transition"
    assert err(seeded, "access deny ACC-01", actor="safety.lead") == "bad_transition"
    assert err(seeded, "access check-out ACC-01 --at 2026-03-10T10:00:00Z") == "bad_transition"
    status, payload, _ = seeded(
        "access",
        "request",
        "ACC-02",
        "--site",
        "SITE-01",
        "--visitor",
        "NoHost",
        "--kind",
        "delivery",
        "--host",
        "",
        "--valid-from",
        "2026-03-10T08:00:00Z",
        "--valid-to",
        "2026-03-10T09:00:00Z",
    )
    assert (status, payload["error"]) == (2, "note_required")  # type: ignore[index]
