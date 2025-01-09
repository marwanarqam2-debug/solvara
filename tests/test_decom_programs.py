"""Restoration programs and tasks: activation and completion gates."""

from __future__ import annotations

from solvara.decommissioning import STEPS
from tests.conftest import Runner, err, err_status, ok

PROGRAM = (
    "decomprog add {code} --site {site} --name RestoreNorth"
    " --target-land-use grazing --planned-start-on 2027-01-01"
    " --planned-end-on 2027-12-31 --area-m2 50000 --budget-usd {budget}"
)
TASK = (
    "decomtask add {code} --program {program} --kind dismantle"
    " --title DismantleArrays --planned-start-on 2027-02-01"
    " --due-on 2027-06-30 --area-m2 40000 --estimated-usd 60000"
)
BOND = (
    "decombond add {code} --program {program} --kind surety_bond"
    " --issuer SureCo --amount-usd {amount} --issued-on 2026-12-01"
    " --expires-on {expires}"
)


def add_program(run: Runner, code: str = "PRG-01", site: str = "SITE-01", budget: str = "100000"):
    return ok(run, PROGRAM.format(code=code, site=site, budget=budget))["decom_program"]


def add_task(run: Runner, code: str = "TSK-01", program: str = "PRG-01"):
    return ok(run, TASK.format(code=code, program=program))["decom_task"]


def add_active_bond(
    run: Runner,
    code: str = "BND-01",
    program: str = "PRG-01",
    amount: str = "120000",
    expires: str = "2028-06-30",
):
    bond = ok(run, BOND.format(code=code, program=program, amount=amount, expires=expires))
    ok(run, f"decombond status {code} active")
    return bond["decom_bond"]


def active_program(run: Runner, site: str = "SITE-01") -> None:
    """Program PRG-01 active with one task and full assurance."""
    add_program(run, site=site)
    add_task(run)
    add_active_bond(run)
    ok(run, "decomprog status PRG-01 active")


def test_activation_needs_tasks_and_full_assurance(seeded: Runner) -> None:
    program = add_program(seeded)
    assert program["status"] == "draft" and program["bond_coverage_bp"] == 0
    # One open program per site; a second is refused, not queued.
    assert err(seeded, PROGRAM.format(code="PRG-02", site="SITE-01", budget="1")) == (
        "decom_program_exists"
    )
    assert err(seeded, "decomprog status PRG-01 active") == "decom_tasks_missing"
    add_task(seeded)
    assert err(seeded, "decomprog status PRG-01 active") == "decom_assurance_short"
    # A draft bond does not count, nor one expiring before planned end.
    ok(seeded, BOND.format(code="BND-01", program="PRG-01", amount="120000", expires="2027-06-30"))
    assert err(seeded, "decomprog status PRG-01 active") == "decom_assurance_short"
    ok(seeded, "decombond status BND-01 active")
    assert err(seeded, "decomprog status PRG-01 active") == "decom_assurance_short"
    add_active_bond(seeded, code="BND-02", amount="100000")
    active = ok(seeded, "decomprog status PRG-01 active")["decom_program"]
    assert active["status"] == "active"
    assert active["tasks_total"] == 1 and active["live_assets"] == 2
    # Both bonds are active and unexpired today, so both count
    # toward presented coverage even though only BND-02 runs
    # through the planned end (the activation rule).
    assert active["active_bond_cents"] == 22_000_000
    assert active["bond_coverage_bp"] == 22_000
    # Suspend and resume; completion from suspended is not a transition.
    ok(seeded, "decomprog status PRG-01 suspended")
    assert (
        err(seeded, "decomprog status PRG-01 completed --on 2027-12-01", actor="approver")
        == "bad_transition"
    )
    ok(seeded, "decomprog status PRG-01 active")
    listed = ok(seeded, "decomprog list --site SITE-01 --status active")["decom_programs"]
    assert [row["code"] for row in listed] == ["PRG-01"]


def test_program_validation_and_closed_site(seeded: Runner) -> None:
    status, code = err_status(
        seeded, PROGRAM.format(code="PRG-01", site="NOPE-01", budget="100000")
    )
    assert (status, code) == (1, "site_not_found")
    bad_window = PROGRAM.format(code="PRG-01", site="SITE-01", budget="100000").replace(
        "2027-12-31", "2027-01-01"
    )
    assert err_status(seeded, bad_window) == (2, "decom_window_invalid")
    assert err_status(seeded, PROGRAM.format(code="PRG-01", site="SITE-01", budget="-5"))[0] == 2
    # Restoration may be opened for an already-decommissioned site:
    # that is when the work usually starts.
    ok(seeded, "site add SITE-02 --name OldField --kind solar --grid-limit-kw 100")
    ok(seeded, "site status SITE-02 decommissioned")
    program = add_program(seeded, site="SITE-02")
    assert program["site_status"] == "decommissioned"
    ok(seeded, "decomprog status PRG-01 cancelled")
    assert err(seeded, TASK.format(code="TSK-01", program="PRG-01")) == "decom_program_closed"
    # After cancellation a fresh program may open for the site.
    add_program(seeded, code="PRG-02", site="SITE-02")


def test_task_window_area_and_actuals(seeded: Runner) -> None:
    add_program(seeded)
    outside = TASK.format(code="TSK-01", program="PRG-01").replace("2027-06-30", "2028-01-31")
    assert err_status(seeded, outside) == (2, "decom_task_outside_window")
    too_big = TASK.format(code="TSK-01", program="PRG-01").replace("40000", "50001")
    assert err_status(seeded, too_big) == (2, "decom_task_area_above_program")
    task = add_task(seeded)
    assert task["status"] == "planned" and task["actual_cents"] is None
    # Physical work needs an active program.
    assert err(seeded, "decomtask status TSK-01 in_progress") == "decom_program_not_active"
    add_active_bond(seeded)
    ok(seeded, "decomprog status PRG-01 active")
    assert (
        err(seeded, "decomtask status TSK-01 in_progress --actual-usd 10") == "decom_actual_early"
    )
    ok(seeded, "decomtask status TSK-01 in_progress")
    ok(seeded, "decomtask status TSK-01 blocked")
    ok(seeded, "decomtask status TSK-01 in_progress")
    assert err(seeded, "decomtask status TSK-01 completed --on 2027-07-01") == (
        "decom_actual_required"
    )
    assert (
        err(seeded, "decomtask status TSK-01 completed --on 2027-01-15 --actual-usd 55000")
        == "decom_completed_before_start"
    )
    done = ok(seeded, "decomtask status TSK-01 completed --on 2027-07-01 --actual-usd 55000")
    assert done["decom_task"]["actual_cents"] == 5_500_000
    assert done["decom_task"]["completed_by"] == "ops.lead"
    program = ok(seeded, "decomprog show PRG-01")["decom_program"]
    assert program["tasks_completed"] == 1
    assert program["budget_remaining_cents"] == 4_500_000
    listed = ok(seeded, "decomtask list --program PRG-01 --kind dismantle")["decom_tasks"]
    assert [row["code"] for row in listed] == ["TSK-01"]


def _decommission_asset(run: Runner, plan: str, asset: str) -> None:
    ok(run, f"decommission start {plan} --asset {asset} --reason end-of-life")
    for step in STEPS:
        ok(run, f"decommission step {plan} {step}")
    ok(run, f"decommission approve {plan}", actor="approver")


def test_completion_gates_and_bond_release(seeded: Runner) -> None:
    active_program(seeded)
    # Open task blocks completion before anything else is judged.
    assert err(seeded, "decomprog status PRG-01 completed --on 2027-12-01", actor="approver") == (
        "decom_tasks_open"
    )
    ok(seeded, "decomtask status TSK-01 in_progress")
    ok(seeded, "decomtask status TSK-01 completed --on 2027-07-01 --actual-usd 90000")
    # Live plant assets block sign-off.
    assert err(seeded, "decomprog status PRG-01 completed --on 2027-12-01", actor="approver") == (
        "decom_assets_live"
    )
    _decommission_asset(seeded, "DEC-01", "PV-01")
    _decommission_asset(seeded, "DEC-02", "BAT-01")
    # No verified passing final survey yet.
    assert err(seeded, "decomprog status PRG-01 completed --on 2027-12-01", actor="approver") == (
        "decom_final_survey_missing"
    )
    ok(
        seeded,
        "decomsurvey add SUR-01 --program PRG-01 --kind final"
        " --surveyed-on 2027-11-01 --score-percent 92 --threshold-percent 85",
    )
    ok(seeded, "decomsurvey status SUR-01 verified --on 2027-11-05", actor="ecologist")
    # The creator cannot complete their own program.
    assert err(seeded, "decomprog status PRG-01 completed --on 2027-12-01") == (
        "segregation_of_duties"
    )
    # Bond release waits for completion.
    assert err(seeded, "decombond status BND-01 released") == "decom_bond_release_early"
    done = ok(seeded, "decomprog status PRG-01 completed --on 2027-12-01", actor="approver")
    assert done["decom_program"]["status"] == "completed"
    assert done["decom_program"]["completed_by"] == "approver"
    assert done["decom_program"]["surveys_passed"] == 1
    ok(seeded, "decombond status BND-01 released")
    # Post-restoration monitoring surveys still land after completion.
    ok(
        seeded,
        "decomsurvey add SUR-02 --program PRG-01 --kind vegetation"
        " --surveyed-on 2028-05-01 --score-percent 88 --threshold-percent 80",
    )
    assert err(seeded, TASK.format(code="TSK-02", program="PRG-01")) == "decom_program_closed"
