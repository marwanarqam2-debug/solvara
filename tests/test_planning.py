"""Preventive maintenance plans, generation, compliance, workload."""

from tests.conftest import Runner
from tests.test_indexation import err, ok


def _plan(run: Runner, code: str = "PM-01", **over: str) -> dict:  # type: ignore[type-arg]
    argv = (
        f"plan add {code} --asset PV-01 --title QuarterlyInspection"
        " --starts-on 2026-01-31 --interval-months 3 --lead-days 14"
        " --estimated-hours 4.5 --assigned-to tech.a"
    )
    for flag, value in over.items():
        argv = argv.replace(flag, value)
    return ok(run, argv)["plan"]


def test_plan_generation_idempotent_and_anchored(seeded: Runner) -> None:
    plan = _plan(seeded)
    assert plan["interval_months"] == 3
    assert plan["estimated_hours"] == "4.500"
    generated = ok(seeded, "plan generate PM-01 --horizon-end 2026-12-31")["generation"]
    assert generated["created"] == [
        "PM-01-260131",
        "PM-01-260430",
        "PM-01-260731",
        "PM-01-261031",
    ]
    again = ok(seeded, "plan generate PM-01 --horizon-end 2026-12-31")["generation"]
    assert again["created_count"] == 0
    assert again["existing_count"] == 4
    shown = ok(seeded, "plan show PM-01")["plan"]
    assert shown["occurrences"] == 4
    assert shown["next_due_on"] == "2026-01-31"
    work = ok(seeded, "work show PM-01-260131")["work_order"]
    assert work["kind"] == "preventive"
    assert work["scheduled_start"] == "2026-01-17T00:00:00Z"
    assert work["scheduled_end"] == "2026-01-31T00:00:00Z"
    listed = ok(seeded, "plan list --asset PV-01 --status active")["plans"]
    assert [p["code"] for p in listed] == ["PM-01"]


def test_plan_validation_and_status(seeded: Runner) -> None:
    cases = [
        ("plan add PM-X --asset PV-01 --title T --starts-on 2026-01-01", "bad_interval"),
        (
            "plan add PM-X --asset PV-01 --title T --starts-on 2026-01-01"
            " --interval-days 30 --interval-months 1",
            "bad_interval",
        ),
        (
            "plan add PM-X --asset PV-01 --title T --starts-on 2026-02-01"
            " --interval-days 30 --ends-on 2026-01-01",
            "bad_period",
        ),
        (
            "plan add PM-X --asset PV-01 --title T --starts-on 2026-01-01" " --interval-days=-5",
            "bad_interval",
        ),
        (
            "plan add PM-X --asset PV-01 --title T --starts-on 2026-01-01"
            " --interval-days 30 --lead-days=-1",
            "negative_value",
        ),
    ]
    for argv, code in cases:
        assert err(seeded, argv) == code, argv
    _plan(seeded)
    ok(seeded, "plan status PM-01 paused")
    assert err(seeded, "plan generate PM-01 --horizon-end 2026-12-31") == "plan_not_active"
    ok(seeded, "plan status PM-01 active")
    ok(seeded, "plan status PM-01 ended")
    assert err(seeded, "plan status PM-01 active") == "bad_transition"


def test_due_compliance_and_workload(seeded: Runner) -> None:
    _plan(seeded)
    ok(seeded, "plan generate PM-01 --horizon-end 2026-12-31")
    # Complete the January occurrence (completed_at is today, after
    # its due date, so it counts late) and skip the April one.
    ok(seeded, "work status PM-01-260131 in_progress")
    ok(seeded, "work status PM-01-260131 completed --note inspected")
    skipped = ok(seeded, "plan skip PM-01-260430")["occurrence"]
    assert skipped["status"] == "cancelled"
    assert err(seeded, "plan skip PM-01-260430") == "bad_transition"
    due = ok(seeded, "plan due --as-of 2026-08-15 --within-days 30")["due"]
    assert due["count"] == 1
    assert due["overdue_count"] == 1
    assert due["occurrences"][0]["work_order"] == "PM-01-260731"
    assert due["occurrences"][0]["days_overdue"] == 15
    compliance = ok(seeded, "plan compliance --as-of 2026-08-15")["compliance"]
    assert compliance["due_occurrences"] == 2
    assert compliance["completed_late"] == 1
    assert compliance["open_overdue"] == 1
    assert compliance["cancelled"] == 1
    assert compliance["not_yet_due"] == 1
    assert compliance["compliance_bp"] == 0
    assert compliance["by_plan"][0]["plan"] == "PM-01"
    workload = ok(seeded, "plan workload --from-month 2026-01 --months 12")["workload"]
    by_month = {m["month"]: m for m in workload["months"]}
    assert by_month["2026-01"]["estimated_hours"] == "4.500"
    assert by_month["2026-01"]["open_hours"] == "0.000"
    assert by_month["2026-04"]["occurrences"] == 0  # skipped
    assert by_month["2026-07"]["open_hours"] == "4.500"
    assert workload["total_open_hours"] == "9.000"
    assert err(seeded, "plan workload --from-month 2026-13") in (
        "bad_period",
        "bad_date",
    )
    assert err(seeded, "plan workload --from-month 2026-01 --months 0") == "bad_months"
    assert err(seeded, "plan due --as-of 2026-08-15 --within-days=-1") == "negative_value"


def test_daily_plan_with_end_date_and_clash(seeded: Runner) -> None:
    ok(
        seeded,
        "plan add PM-D --asset BAT-01 --title WeeklyCheck"
        " --starts-on 2026-01-05 --interval-days 7 --ends-on 2026-01-26"
        " --priority high",
    )
    generated = ok(seeded, "plan generate PM-D --horizon-end 2026-12-31")["generation"]
    assert generated["created_count"] == 4
    # An unrelated work order squatting on a generated code blocks
    # generation rather than being adopted into the plan.
    ok(
        seeded,
        "plan add PM-C --asset BAT-01 --title Clash --starts-on 2026-02-01" " --interval-days 30",
    )
    ok(seeded, "work add PM-C-260201 --asset BAT-01 --title Squatter")
    assert err(seeded, "plan generate PM-C --horizon-end 2026-03-31") == "code_clash"
    assert err(seeded, "plan skip PM-C-260201") == "not_an_occurrence"
    site_due = ok(seeded, "plan due --as-of 2026-01-20 --within-days 0 --site SITE-01")["due"]
    assert site_due["overdue_count"] == 3
    site_compliance = ok(seeded, "plan compliance --as-of 2026-01-20 --site SITE-01")["compliance"]
    assert site_compliance["open_overdue"] == 3
