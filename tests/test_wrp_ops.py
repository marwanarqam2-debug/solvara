"""Repowering works, assessments, report, schema v78 and export."""

from __future__ import annotations

import json
from pathlib import Path

from solvara.schema import SCHEMA_VERSION
from tests.conftest import Runner, err, ok
from tests.test_wrp_projects import add_new, add_project, add_turbine, layout

WORK = (
    "wrpwork add {code} --project WRP-01{turbine} --kind {kind}"
    " --contractor CraneCo --planned-start-on {starts}"
    " --planned-end-on {ends} --estimated-usd {estimated}"
)
ASSESS = (
    "wrpassess add {code} --project WRP-01 --kind {kind} --method {method}"
    " --limit {limit} --measured {measured} --result {result}"
    " --assessed-on {assessed} --next-due-on {due}"
)


def add_work(run: Runner, code: str, **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "code": code,
        "turbine": " --turbine OLD-01",
        "kind": "dismantle",
        "starts": "2026-04-01",
        "ends": "2026-04-20",
        "estimated": "250000",
    }
    fields.update(over)
    return ok(run, WORK.format(**fields))["wrp_work"]


def _work_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "turbine": " --turbine OLD-01",
        "kind": "dismantle",
        "starts": "2026-04-01",
        "ends": "2026-04-20",
        "estimated": "250000",
    }
    fields.update(over)
    return fields


def add_assessment(run: Runner, code: str = "ASM-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "code": code,
        "kind": "noise",
        "method": "modelled",
        "limit": "43",
        "measured": "41.5",
        "result": "pass",
        "assessed": "2026-02-01",
        "due": "2027-02-01",
    }
    fields.update(over)
    return ok(run, ASSESS.format(**fields))["wrp_assessment"]


def building(run: Runner) -> None:
    layout(run)
    ok(run, "wrpproj status WRP-01 approved --on 2026-02-15", actor="chief.engineer")
    ok(run, "wrpproj status WRP-01 in_progress --on 2026-03-01")


def complete_work(run: Runner, code: str, on: str, actual: str = "240000") -> dict:  # type: ignore[type-arg]
    return ok(
        run,
        f"wrpwork status {code} completed --on {on} --actual-usd {actual}",
        actor="site.manager",
    )["wrp_work"]


def test_works_drive_turbine_events_to_completion(seeded: Runner) -> None:
    building(seeded)
    add_assessment(seeded)
    ok(seeded, "wrpassess status ASM-01 verified --on 2026-02-10", actor="chief.engineer")
    plan = [
        ("WRK-D1", "OLD-01", "dismantle", "2026-04-01", "2026-04-20"),
        ("WRK-D2", "OLD-02", "dismantle", "2026-04-01", "2026-04-20"),
        ("WRK-D3", "OLD-03", "dismantle", "2026-04-01", "2026-04-20"),
        ("WRK-L1", "NEW-01", "crane_lift", "2026-06-01", "2026-06-20"),
        ("WRK-L2", "NEW-02", "crane_lift", "2026-06-01", "2026-06-20"),
        ("WRK-C1", "NEW-01", "commissioning", "2026-09-01", "2026-09-15"),
        ("WRK-C2", "NEW-02", "commissioning", "2026-09-01", "2026-09-15"),
    ]
    for code, turbine, kind, starts, ends in plan:
        add_work(seeded, code, turbine=f" --turbine {turbine}", kind=kind, starts=starts, ends=ends)
    # Completion is second-person with an actual cost.
    assert (
        err(seeded, "wrpwork status WRK-D1 completed --on 2026-04-18" " --actual-usd 240000")
        == "segregation_of_duties"
    )
    assert (
        err(seeded, "wrpwork status WRK-D1 completed --on 2026-04-18", actor="site.manager")
        == "wrp_actual_cost_required"
    )
    done = complete_work(seeded, "WRK-D1", "2026-04-18")
    assert done["variance_cents"] == -1_000_000 and done["planned_days"] == 20
    old = ok(seeded, "wrpturb show OLD-01")["wrp_turbine"]
    assert old["status"] == "removed" and old["event_on"] == "2026-04-18"
    assert old["event_by"] == "site.manager"
    # The project cannot complete while old turbines still stand.
    assert (
        err(seeded, "wrpproj status WRP-01 completed --on 2026-10-01", actor="chief.engineer")
        == "wrp_old_turbines_standing"
    )
    for code, on in [
        ("WRK-D2", "2026-04-19"),
        ("WRK-D3", "2026-04-20"),
        ("WRK-L1", "2026-06-18"),
        ("WRK-L2", "2026-06-19"),
        ("WRK-C1", "2026-09-12"),
        ("WRK-C2", "2026-09-14"),
    ]:
        complete_work(seeded, code, on)
    new = ok(seeded, "wrpturb show NEW-01")["wrp_turbine"]
    assert new["status"] == "commissioned" and new["event_on"] == "2026-09-12"
    project = ok(seeded, "wrpproj status WRP-01 completed --on 2026-09-20", actor="chief.engineer")[
        "wrp_project"
    ]
    assert project["status"] == "completed" and project["removed_old"] == 3
    assert project["commissioned_new"] == 2 and project["open_works"] == 0
    assert project["works_actual_cents"] == 7 * 24_000_000
    # A closed project takes no new children.
    fields = _work_fields(
        "WRK-X1", turbine="", kind="restoration", starts="2026-10-01", ends="2026-10-10"
    )
    assert err(seeded, WORK.format(**fields)) == "wrp_project_closed"


def test_work_window_role_overlap_and_duplicate_guards(seeded: Runner) -> None:
    building(seeded)
    cases = [
        ({"starts": "2026-02-01"}, "wrp_work_outside_project"),
        ({"ends": "2027-01-01"}, "wrp_work_outside_project"),
        ({"kind": "crane_lift"}, "wrp_work_turbine_role_mismatch"),
        ({"turbine": ""}, "wrp_work_turbine_required"),
        ({"kind": "grid_outage"}, "wrp_work_turbine_forbidden"),
        ({"starts": "2026-04-20", "ends": "2026-04-01"}, "wrp_work_window_inverted"),
    ]
    for index, (over, code) in enumerate(cases):
        fields = _work_fields(f"WRK-G{index}", **over)
        assert err(seeded, WORK.format(**fields)) == code, over
    add_work(seeded, "WRK-D1")
    overlap = _work_fields("WRK-D2", starts="2026-04-10", ends="2026-05-01")
    assert err(seeded, WORK.format(**overlap)) == "wrp_work_overlap"
    later = _work_fields("WRK-D3", starts="2026-05-01", ends="2026-05-20")
    assert err(seeded, WORK.format(**later)) == "wrp_work_duplicate"
    # Commissioning before the crane lift is refused whole: the work
    # stays planned and the turbine stays planned with it.
    add_work(
        seeded,
        "WRK-C1",
        turbine=" --turbine NEW-01",
        kind="commissioning",
        starts="2026-09-01",
        ends="2026-09-15",
    )
    assert (
        err(
            seeded,
            "wrpwork status WRK-C1 completed --on 2026-09-10" " --actual-usd 1000",
            actor="site.manager",
        )
        == "bad_transition"
    )
    assert ok(seeded, "wrpwork show WRK-C1")["wrp_work"]["status"] == "planned"
    assert ok(seeded, "wrpturb show NEW-01")["wrp_turbine"]["status"] == "planned"


def test_assessment_result_must_agree_with_limit(seeded: Runner) -> None:
    layout(seeded)
    assessment = add_assessment(seeded)
    assert assessment["unit"] == "dB(A)" and assessment["within_limit"] is True
    assert assessment["headroom_milli"] == 1500
    assert assessment["measured_bp_of_limit"] == 9651
    base = {
        "code": "ASM-02",
        "kind": "noise",
        "method": "measured",
        "limit": "43",
        "measured": "44",
        "result": "pass",
        "assessed": "2026-02-02",
        "due": "2027-02-02",
    }
    assert err(seeded, ASSESS.format(**base)) == "wrp_assessment_pass_above_limit"
    base.update(measured="40", result="fail")
    assert err(seeded, ASSESS.format(**base)) == "wrp_assessment_fail_within_limit"
    base.update(measured="41.5", result="pass", assessed="2026-02-01")
    assert err(seeded, ASSESS.format(**base)) == "wrp_assessment_duplicate_day"
    # Verification is second-person and dated after the assessment.
    assert err(seeded, "wrpassess status ASM-01 verified --on 2026-02-10") == (
        "segregation_of_duties"
    )
    assert (
        err(seeded, "wrpassess status ASM-01 verified --on 2026-01-01", actor="chief.engineer")
        == "wrp_verified_before_assessment"
    )
    verified = ok(
        seeded, "wrpassess status ASM-01 verified --on 2026-02-10", actor="chief.engineer"
    )["wrp_assessment"]
    assert verified["status"] == "verified"
    assert verified["verified_by"] == "chief.engineer"


def _report(run: Runner, as_of: str) -> tuple[int, dict]:  # type: ignore[type-arg]
    status, payload, _ = run("wrpproj", "report", "--as-of", as_of)
    return status, payload["wrp_project_report"]  # type: ignore[index,return-value]


def test_report_clean_building_project(seeded: Runner) -> None:
    building(seeded)
    add_assessment(seeded)
    ok(seeded, "wrpassess status ASM-01 verified --on 2026-02-10", actor="chief.engineer")
    add_work(seeded, "WRK-D1")
    status, report = _report(seeded, "2026-04-10")
    assert status == 0 and report["concern_count"] == 0
    row = report["projects"][0]
    assert row["capacity_uplift_bp"] == 24242 and row["count_reduction"] == 1
    assert row["open_works"] == 1 and row["overdue_works"] == 0
    assert report["new_capacity_w"] == 12_000_000
    assert report["has_wrp_concern"] is False


def test_report_flags_overdue_unverified_and_missing_noise(seeded: Runner) -> None:
    building(seeded)
    add_work(seeded, "WRK-D1")
    add_assessment(seeded, kind="wake", limit="10", measured="12", result="fail")
    status, report = _report(seeded, "2026-05-01")
    assert status == 1 and report["concern_count"] == 1
    row = report["projects"][0]
    assert row["overdue_work"] is True and row["unverified_assessment"] is True
    assert row["no_verified_noise"] is True and row["failed_assessment"] is False
    # Verifying the failed wake assessment swaps the concern, not clears it.
    ok(seeded, "wrpassess status ASM-01 verified --on 2026-05-02", actor="chief.engineer")
    _, report = _report(seeded, "2026-05-03")
    row = report["projects"][0]
    assert row["failed_assessment"] is True and row["unverified_assessment"] is False
    # Past target COD uncompleted is its own concern.
    _, report = _report(seeded, "2026-12-02")
    assert report["projects"][0]["cod_passed"] is True


def test_export_carries_wrp_tables(seeded: Runner, tmp_path: Path) -> None:
    building(seeded)
    add_work(seeded, "WRK-D1")
    add_assessment(seeded)
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    tables = document["tables"]
    expected = {
        "wrp_projects": ["WRP-01"],
        "wrp_turbines": ["NEW-01", "NEW-02", "OLD-01", "OLD-02", "OLD-03"],
        "wrp_works": ["WRK-D1"],
        "wrp_assessments": ["ASM-01"],
    }
    for table, codes in expected.items():
        assert sorted(row["code"] for row in tables[table]) == codes, table


def test_schema_and_mutating_surface(run: Runner) -> None:
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    from solvara.cli import MUTATING, build_parser, leaf_commands

    groups = ("wrpproj", "wrpturb", "wrpwork", "wrpassess")
    leaves = {leaf for leaf in leaf_commands(build_parser()) if leaf.split()[0] in groups}
    assert "wrpproj report" in leaves and "wrpassess add" in leaves
    assert {leaf for leaf in leaves if leaf in MUTATING} == {
        f"{group} {action}" for group in groups for action in ("add", "status")
    }


def test_cancel_blocked_by_work_in_progress(seeded: Runner) -> None:
    building(seeded)
    add_work(seeded, "WRK-D1")
    ok(seeded, "wrpwork status WRK-D1 in_progress")
    assert err(seeded, "wrpproj status WRP-01 cancelled") == "wrp_works_in_progress"
    ok(seeded, "wrpwork status WRK-D1 cancelled")
    project = ok(seeded, "wrpproj status WRP-01 cancelled")["wrp_project"]
    assert project["status"] == "cancelled"
    # Draft projects report without concerns even with no layout.
    add_project(seeded, code="WRP-02")
    add_turbine(seeded, "OLD-09", project="WRP-02")
    add_new(seeded, "NEW-09", project="WRP-02", rated="3000", rotor="120", hub="90")
    _, report = _report(seeded, "2027-06-01")
    rows = {row["project"]: row for row in report["projects"]}
    assert rows["WRP-02"]["concern"] is False
    assert rows["WRP-01"]["concern"] is False
