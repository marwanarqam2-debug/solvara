"""Shadow-flicker calendars/curtailment, complaints, compliance reports."""

from __future__ import annotations

from tests.conftest import (
    Runner,
    assert_cli_surface,
    entity_factory,
    err,
    err_status,
    ok,
    report_payload,
)
from tests.test_noise import active_limit, add_receptor, validated_reading, wind_site

add_calendar = entity_factory(
    ("flicker", "calendar-add"),
    {
        "--receptor": "REC-01",
        "--year": "2026",
        "--annual-budget-minutes": "1800",
        "--daily-cap-minutes": "30",
    },
    "flicker_calendar",
    "CAL-01",
)
add_event = entity_factory(
    ("flicker", "event-add"),
    {
        "--calendar": "CAL-01",
        "--turbine": "T-01",
        "--starts-at": "2026-04-01T06:00:00Z",
        "--ends-at": "2026-04-01T06:25:00Z",
    },
    "flicker_event",
    "EV-01",
)
add_curtail = entity_factory(
    ("flicker", "curtail-add"),
    {
        "--event": "EV-01",
        "--starts-at": "2026-04-01T06:10:00Z",
        "--ends-at": "2026-04-01T06:25:00Z",
    },
    "flicker_curtailment",
    "CUR-01",
)
add_complaint = entity_factory(
    ("complaint", "add"),
    {
        "--receptor": "REC-01",
        "--received-on": "2026-03-01",
        "--complainant": "Resident",
        "--channel": "email",
        "--category": "noise",
        "--severity": "major",
        "--description": "LoudAtNight",
    },
    "complaint",
    "CMP-01",
)


def receptor(run: Runner) -> Runner:
    wind_site(run)
    add_receptor(run)
    return run


def test_calendar_validation_and_activation(seeded: Runner) -> None:
    run = receptor(seeded)
    assert (
        err(
            run,
            "flicker calendar-add CAL-01 --receptor REC-01 --year 2026"
            " --annual-budget-minutes 20 --daily-cap-minutes 30",
        )
        == "cap_above_budget"
    )
    assert (
        err(
            run,
            "flicker calendar-add CAL-01 --receptor REC-01 --year 1800"
            " --annual-budget-minutes 1800 --daily-cap-minutes 30",
        )
        == "bad_year"
    )
    calendar = add_calendar(run)
    assert calendar["status"] == "draft" and calendar["effective_minutes"] == 0
    assert calendar["remaining_minutes"] == 1800 and calendar["utilisation_bp"] == 0
    assert err(run, "flicker calendar-status CAL-01 active --on 2026-01-05") == (
        "segregation_of_duties"
    )
    active = ok(run, "flicker calendar-status CAL-01 active --on 2026-01-05", actor="env.lead")[
        "flicker_calendar"
    ]
    assert active["approved_by"] == "env.lead"
    add_calendar(run, "CAL-02")
    assert (
        err(run, "flicker calendar-status CAL-02 active --on 2026-01-06", actor="env.lead")
        == "calendar_overlap"
    )
    ok(run, "flicker calendar-status CAL-01 superseded")
    ok(run, "flicker calendar-status CAL-02 active --on 2026-01-06", actor="env.lead")
    assert ok(run, "flicker calendar-list --status active")["count"] == 1


def test_event_validation_overlap_and_year(seeded: Runner) -> None:
    run = receptor(seeded)
    add_calendar(run)
    event = add_event(run)
    assert event["predicted_minutes"] == 25 and event["effective_minutes"] == 25
    assert (
        err(
            run,
            "flicker event-add EV-02 --calendar CAL-01 --turbine T-01"
            " --starts-at 2026-04-01T06:20:00Z"
            " --ends-at 2026-04-01T06:40:00Z",
        )
        == "event_overlap"
    )
    assert (
        err(
            run,
            "flicker event-add EV-02 --calendar CAL-01 --turbine T-01"
            " --starts-at 2027-04-01T06:00:00Z"
            " --ends-at 2027-04-01T06:20:00Z",
        )
        == "event_outside_calendar_year"
    )
    assert (
        err(
            run,
            "flicker event-add EV-02 --calendar CAL-01 --turbine T-01"
            " --starts-at 2026-04-02T06:00:30Z"
            " --ends-at 2026-04-02T06:20:00Z",
        )
        == "fractional_minutes"
    )
    assert (
        err(
            run,
            "flicker event-add EV-02 --calendar CAL-01 --turbine T-01"
            " --starts-at 2026-04-02T00:00:00Z"
            " --ends-at 2026-04-02T13:00:00Z",
        )
        == "event_too_long"
    )
    assert (
        err(
            run,
            "flicker event-add EV-02 --calendar CAL-01 --turbine PV-01"
            " --starts-at 2026-04-02T06:00:00Z"
            " --ends-at 2026-04-02T06:20:00Z",
        )
        == "not_a_turbine"
    )
    # Touching windows do not overlap.
    add_event(
        run, "EV-02", **{"--starts-at": "2026-04-01T06:25:00Z", "--ends-at": "2026-04-01T06:30:00Z"}
    )
    calendar = ok(run, "flicker calendar-show CAL-01")["flicker_calendar"]
    assert calendar["effective_minutes"] == 30 and calendar["max_day_minutes"] == 30
    assert calendar["daily_breach_count"] == 0


def test_activation_refuses_over_budget_until_curtailed(seeded: Runner) -> None:
    run = receptor(seeded)
    add_calendar(run, **{"--annual-budget-minutes": "60", "--daily-cap-minutes": "30"})
    add_event(run, "EV-01", **{"--ends-at": "2026-04-01T06:45:00Z"})  # 45 > daily 30
    assert (
        err(run, "flicker calendar-status CAL-01 active --on 2026-03-01", actor="env.lead")
        == "calendar_daily_breach"
    )
    add_event(
        run, "EV-02", **{"--starts-at": "2026-04-02T06:00:00Z", "--ends-at": "2026-04-02T06:30:00Z"}
    )
    # Scheduled curtailment does not count; approved does.
    add_curtail(
        run,
        "CUR-01",
        **{"--starts-at": "2026-04-01T06:15:00Z", "--ends-at": "2026-04-01T06:45:00Z"},
    )
    calendar = ok(run, "flicker calendar-show CAL-01")["flicker_calendar"]
    assert calendar["effective_minutes"] == 75 and calendar["over_budget"] is True
    assert (
        err(run, "flicker calendar-status CAL-01 active --on 2026-03-01", actor="env.lead")
        == "calendar_over_budget"
    )
    ok(run, "flicker curtail-status CUR-01 approved --on 2026-03-02", actor="env.lead")
    calendar = ok(run, "flicker calendar-show CAL-01")["flicker_calendar"]
    assert calendar["effective_minutes"] == 45 and calendar["curtailed_minutes"] == 30
    assert calendar["remaining_minutes"] == 15 and calendar["daily_breach_count"] == 0
    ok(run, "flicker calendar-status CAL-01 active --on 2026-03-03", actor="env.lead")


def test_curtailment_validation_and_overlap(seeded: Runner) -> None:
    run = receptor(seeded)
    add_calendar(run)
    add_event(run)
    assert (
        err(
            run,
            "flicker curtail-add CUR-01 --event EV-01"
            " --starts-at 2026-04-01T07:00:00Z"
            " --ends-at 2026-04-01T07:10:00Z",
        )
        == "curtailment_no_overlap"
    )
    assert (
        err(
            run,
            "flicker curtail-add CUR-01 --event EV-01 --turbine PV-01"
            " --starts-at 2026-04-01T06:10:00Z"
            " --ends-at 2026-04-01T06:20:00Z",
        )
        == "curtailment_turbine_mismatch"
    )
    curtail = add_curtail(run)
    assert curtail["saved_minutes"] == 15 and curtail["counts_toward_budget"] is False
    assert err(run, "flicker curtail-status CUR-01 approved --on 2026-03-01") == (
        "segregation_of_duties"
    )
    ok(run, "flicker curtail-status CUR-01 approved --on 2026-03-01", actor="env.lead")
    event = ok(run, "flicker event-show EV-01")["flicker_event"]
    assert event["curtailed_minutes"] == 15 and event["effective_minutes"] == 10
    add_curtail(
        run,
        "CUR-02",
        **{"--starts-at": "2026-04-01T06:20:00Z", "--ends-at": "2026-04-01T06:25:00Z"},
    )
    assert (
        err(run, "flicker curtail-status CUR-02 approved --on 2026-03-01", actor="env.lead")
        == "curtailment_overlap"
    )
    assert err(run, "flicker event-status EV-01 cancelled") == "event_curtailment_live"
    assert err(run, "flicker curtail-status CUR-01 executed --on 2026-03-01") == (
        "executed_before_window"
    )
    ok(run, "flicker curtail-status CUR-01 executed --on 2026-04-01")
    assert ok(run, "flicker curtail-list --event EV-01")["count"] == 2


def test_event_occurred_actual_and_budget_report(seeded: Runner) -> None:
    run = receptor(seeded)
    add_calendar(run, **{"--annual-budget-minutes": "30", "--daily-cap-minutes": "30"})
    add_event(run)
    ok(run, "flicker calendar-status CAL-01 active --on 2026-03-01", actor="env.lead")
    assert err(run, "flicker event-status EV-01 occurred") == "actual_minutes_required"
    assert err(run, "flicker event-status EV-01 confirmed --actual-minutes 20") == (
        "actual_minutes_not_allowed"
    )
    ok(run, "flicker event-status EV-01 confirmed")
    assert err(run, "flicker event-status EV-01 occurred --actual-minutes 40") == (
        "segregation_of_duties"
    )
    occurred = ok(run, "flicker event-status EV-01 occurred --actual-minutes 40", actor="env.lead")[
        "flicker_event"
    ]
    assert occurred["effective_minutes"] == 40 and occurred["actual_minutes"] == 40
    budget = report_payload(run, "flicker_budget", "flicker budget --year 2026", expect=1)
    assert budget["over_budget_count"] == 1 and budget["effective_minutes"] == 40
    assert budget["calendars"][0]["remaining_minutes"] == -10
    assert (
        err(
            run,
            "flicker curtail-add CUR-01 --event EV-01"
            " --starts-at 2026-04-01T06:10:00Z"
            " --ends-at 2026-04-01T06:20:00Z",
        )
        == "event_not_curtailable"
    )


def test_complaint_sla_dates_and_lifecycle(seeded: Runner) -> None:
    run = receptor(seeded)
    complaint = add_complaint(run)
    assert complaint["ack_due_on"] == "2026-03-03"
    assert complaint["resolve_due_on"] == "2026-03-15"  # major: 14 days
    assert complaint["is_open"] is True
    assert err(run, "complaint status CMP-01 investigating --on 2026-03-02") == "bad_transition"
    assert err(run, "complaint status CMP-01 acknowledged --on 2026-02-01") == (
        "complaint_before_received"
    )
    ack = ok(run, "complaint status CMP-01 acknowledged --on 2026-03-04")["complaint"]
    assert ack["acknowledged_late"] is True and ack["days_to_acknowledge"] == 3
    ok(run, "complaint status CMP-01 investigating --on 2026-03-05", actor="env.lead")
    assert (
        err(run, "complaint status CMP-01 resolved --on 2026-03-10", actor="ops.lead")
        == "findings_required"
    )
    assert (
        err(
            run,
            "complaint status CMP-01 resolved --on 2026-03-10" " --findings TonalNoiseConfirmed",
            actor="env.lead",
        )
        == "segregation_of_duties"
    )
    resolved = ok(
        run, "complaint status CMP-01 resolved --on 2026-03-20" " --findings TonalNoiseConfirmed"
    )["complaint"]
    assert resolved["resolved_late"] is True and resolved["days_to_resolve"] == 19
    assert err(run, "complaint status CMP-01 closed --on 2026-03-21") == "segregation_of_duties"
    closed = ok(run, "complaint status CMP-01 closed --on 2026-03-21", actor="env.lead")[
        "complaint"
    ]
    assert closed["status"] == "closed" and closed["is_open"] is False


def test_complaint_severity_sla_and_rejection(seeded: Runner) -> None:
    run = receptor(seeded)
    critical = add_complaint(run, "CMP-C", **{"--severity": "critical"})
    minor = add_complaint(run, "CMP-M", **{"--severity": "minor"})
    assert critical["resolve_due_on"] == "2026-03-08"
    assert minor["resolve_due_on"] == "2026-03-31"
    assert err(run, "complaint status CMP-C rejected --on 2026-03-02") == "findings_required"
    assert (
        err(run, "complaint status CMP-C rejected --on 2026-03-02" " --findings NotOurTurbine")
        == "segregation_of_duties"
    )
    rejected = ok(
        run,
        "complaint status CMP-C rejected --on 2026-03-02" " --findings NotOurTurbine",
        actor="env.lead",
    )["complaint"]
    assert rejected["status"] == "rejected" and rejected["findings"] == "NotOurTurbine"
    assert ok(run, "complaint list --severity minor")["count"] == 1


def test_complaint_close_blocked_by_open_mitigation(seeded: Runner) -> None:
    run = receptor(seeded)
    add_complaint(run)
    ok(
        run,
        "mitigation add MIT-01 --receptor REC-01 --action-type barrier"
        " --description Fence --planned-on 2026-03-05 --due-on 2026-03-20"
        " --complaint CMP-01",
    )
    ok(run, "complaint status CMP-01 acknowledged --on 2026-03-02")
    ok(run, "complaint status CMP-01 investigating --on 2026-03-03", actor="env.lead")
    ok(run, "complaint status CMP-01 resolved --on 2026-03-10 --findings BarrierAgreed")
    assert (
        err(run, "complaint status CMP-01 closed --on 2026-03-11", actor="env.lead")
        == "complaint_mitigation_open"
    )
    ok(run, "mitigation status MIT-01 completed --on 2026-03-15")
    ok(run, "complaint status CMP-01 closed --on 2026-03-16", actor="env.lead")
    assert (
        err(
            run,
            "mitigation add MIT-02 --receptor REC-01 --action-type barrier"
            " --description More --planned-on 2026-03-17 --due-on 2026-03-25"
            " --complaint CMP-01",
        )
        == "complaint_closed"
    )


def test_complaint_sla_report(seeded: Runner) -> None:
    run = receptor(seeded)
    add_complaint(run)
    add_complaint(run, "CMP-02", **{"--severity": "critical", "--received-on": "2026-03-10"})
    ok(run, "complaint status CMP-02 acknowledged --on 2026-03-11")
    report = report_payload(run, "complaint_sla", "complaint sla --as-of 2026-03-20", expect=1)
    assert report["open_count"] == 2 and report["overdue_count"] == 2
    assert report["ack_overdue_count"] == 1 and report["resolve_overdue_count"] == 2
    first = report["complaints"][0]
    assert first["complaint"] == "CMP-01" and first["days_overdue"] == 5
    clean = report_payload(run, "complaint_sla", "complaint sla --as-of 2026-03-02")
    assert clean["overdue_found"] is False


def test_compliance_report_flags_and_clears(seeded: Runner) -> None:
    run = receptor(seeded)
    active_limit(run)
    validated_reading(run)
    add_calendar(run)
    add_event(run)
    ok(run, "flicker calendar-status CAL-01 active --on 2026-03-01", actor="env.lead")
    add_complaint(run)
    report = report_payload(
        run, "compliance_report", "receptor compliance --as-of 2026-03-20", expect=1
    )
    assert report["noncompliant_count"] == 1 and report["open_exceedances"] == 1
    row = report["receptors"][0]
    assert row["compliant"] is False and row["worst_margin_dba"] == "1.5"
    assert row["flicker_effective_minutes"] == 25 and row["overdue_complaints"] == 1
    # Clear the exceedance and complaint; compliance follows.
    ok(run, "noise exceedance RD-01 waive --on 2026-03-21", actor="env.lead")
    ok(run, "complaint status CMP-01 acknowledged --on 2026-03-21")
    ok(run, "complaint status CMP-01 investigating --on 2026-03-22", actor="env.lead")
    ok(run, "complaint status CMP-01 resolved --on 2026-03-23 --findings Waived")
    report = report_payload(run, "compliance_report", "receptor compliance --as-of 2026-03-24")
    assert report["noncompliant_found"] is False
    assert report["receptors"][0]["compliant"] is True
    assert err(run, "receptor compliance --receptor REC-99") == "noise_receptor_not_found"


def test_empty_reports_and_text_rendering(seeded: Runner) -> None:
    run = receptor(seeded)
    assert report_payload(run, "compliance_report", "receptor compliance")["receptor_count"] == 1
    assert report_payload(run, "noise_summary", "noise summary")["validated_count"] == 0
    assert report_payload(run, "exceedance_register", "noise exceedances")["count"] == 0
    assert report_payload(run, "flicker_budget", "flicker budget")["calendar_count"] == 0
    sla = report_payload(run, "complaint_sla", "complaint sla --as-of 2026-03-01")
    assert sla["open_count"] == 0
    for argv in (
        ("receptor", "list"),
        ("receptor", "compliance"),
        ("noise", "limit-list"),
        ("noise", "reading-list"),
        ("noise", "summary"),
        ("noise", "exceedances"),
        ("flicker", "calendar-list"),
        ("flicker", "event-list"),
        ("flicker", "curtail-list"),
        ("flicker", "budget"),
        ("complaint", "list"),
        ("complaint", "sla", "--as-of", "2026-03-01"),
        ("mitigation", "list"),
    ):
        status, _payload, text = run(*argv, as_json=False)
        assert status in (0, 1) and text.strip(), argv


def test_noise_cli_surface_and_docs() -> None:
    assert_cli_surface(
        {
            "receptor add",
            "receptor status",
            "noise limit-add",
            "noise limit-status",
            "noise reading-add",
            "noise reading-status",
            "noise exceedance",
            "flicker calendar-add",
            "flicker calendar-status",
            "flicker event-add",
            "flicker event-status",
            "flicker curtail-add",
            "flicker curtail-status",
            "complaint add",
            "complaint status",
            "mitigation add",
            "mitigation status",
        },
        {
            "receptor list",
            "receptor show",
            "receptor compliance",
            "noise limit-list",
            "noise limit-show",
            "noise reading-list",
            "noise reading-show",
            "noise summary",
            "noise exceedances",
            "flicker calendar-list",
            "flicker calendar-show",
            "flicker event-list",
            "flicker event-show",
            "flicker curtail-list",
            "flicker curtail-show",
            "flicker budget",
            "complaint list",
            "complaint show",
            "complaint sla",
            "mitigation list",
            "mitigation show",
        },
    )


def test_exit_codes_directly(seeded: Runner) -> None:
    run = receptor(seeded)
    assert err_status(run, "receptor show REC-99")[0] == 1
    assert (
        err_status(
            run,
            "receptor add REC-02 --site SITE-01 --turbine T-01"
            " --kind dwelling --name Cottage --distance-m 620"
            " --bearing-deg 45.05",
        )[0]
        == 2
    )
    assert run("receptor", "show", "REC-01")[0] == 0
