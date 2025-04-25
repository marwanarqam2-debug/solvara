"""Upgrades, agreements, milestones, withdrawals and the queue report."""

from __future__ import annotations

from solvara.schema import SCHEMA_VERSION
from tests.conftest import (
    Runner,
    err,
    err_status,
    ix_add_deposit,
    ix_completed_study,
    ix_queued_request,
    ok,
)


def _in_study_with_facilities(run: Runner) -> None:
    ix_queued_request(run)
    ix_completed_study(run, "ST-01", "feasibility")
    ok(run, "ixrequest status IX-01 in_study")
    ix_completed_study(run, "ST-02", "system_impact")
    ix_completed_study(run, "ST-03", "facilities")


def test_upgrade_share_must_match_responsible(run: Runner) -> None:
    ix_queued_request(run)
    assert (
        err(
            run,
            "ixupgrade add UP-01 --request IX-01 --kind network --name Reconductor"
            " --estimated-usd 200000 --share-percent 50 --responsible applicant",
        )
        == "share_responsible_mismatch"
    )
    upgrade = ok(
        run,
        "ixupgrade add UP-01 --request IX-01 --kind network --name Reconductor"
        " --estimated-usd 200000 --share-percent 50 --responsible shared",
    )["ix_upgrade"]
    assert upgrade["applicant_estimated_cents"] == 10000000
    ok(run, "ixupgrade status UP-01 in_progress")
    # Completion records the actual; without it, refused.
    assert err(run, "ixupgrade status UP-01 completed --on 2026-06-01") == "actual_required"
    done = ok(run, "ixupgrade status UP-01 completed --on 2026-06-01 --actual-usd 240000")[
        "ix_upgrade"
    ]
    assert done["over_estimate"] is True
    assert done["applicant_actual_cents"] == 12000000


def test_agreement_execution_gates_and_moves_request(run: Runner) -> None:
    ix_queued_request(run)
    ok(
        run,
        "ixagreement add AG-01 --request IX-01 --kind interconnection"
        " --signed-on 2026-05-01 --effective-on 2026-06-01 --expires-on 2046-06-01"
        " --export-limit-kw 4500",
    )
    # Not in study yet, no facilities study: execution refused.
    assert err(run, "ixagreement status AG-01 executed") == "ix_request_not_in_study"
    ix_completed_study(run, "ST-01", "feasibility")
    ok(run, "ixrequest status IX-01 in_study")
    assert err(run, "ixagreement status AG-01 executed") == "ix_facilities_incomplete"
    ix_completed_study(run, "ST-02", "system_impact")
    ix_completed_study(run, "ST-03", "facilities")
    # A due deposit blocks execution.
    ix_add_deposit(run, "DEP-09", **{"--kind": "security", "--amount-usd": "5000"})
    assert err(run, "ixagreement status AG-01 executed") == "ix_deposit_unpaid"
    ok(run, "ixdeposit status DEP-09 paid --on 2026-05-10")
    executed = ok(run, "ixagreement status AG-01 executed")["ix_agreement"]
    assert executed["status"] == "executed"
    request = ok(run, "ixrequest show IX-01")["ix_request"]
    assert request["status"] == "agreement"
    assert request["executed_agreements"] == 1
    # Export limit above the request is refused, not clamped.
    assert (
        err(
            run,
            "ixagreement add AG-02 --request IX-01 --kind interconnection"
            " --signed-on 2026-05-01 --effective-on 2026-06-01 --expires-on 2046-06-01"
            " --export-limit-kw 9999",
        )
        == "export_limit_above_request"
    )


def test_milestones_block_connection(run: Runner) -> None:
    _in_study_with_facilities(run)
    ok(
        run,
        "ixagreement add AG-01 --request IX-01 --kind interconnection"
        " --signed-on 2026-05-01 --effective-on 2026-06-01 --expires-on 2046-06-01"
        " --export-limit-kw 4500",
    )
    ok(run, "ixagreement status AG-01 executed")
    ok(run, "ixmilestone add MS-01 --request IX-01 --kind commissioning --due-on 2027-05-01")
    assert err(run, "ixrequest status IX-01 connected") == "ix_milestones_open"
    # Completion is second-person; early completion is allowed.
    assert err(run, "ixmilestone status MS-01 completed --on 2027-04-01") == (
        "segregation_of_duties"
    )
    ok(run, "ixmilestone status MS-01 completed --on 2027-04-01", actor="ops.two")
    connected = ok(run, "ixrequest status IX-01 connected")["ix_request"]
    assert connected["status"] == "connected"
    assert connected["queue_position"] is None


def test_withdrawal_approval_frees_queue_and_caps_refund(run: Runner) -> None:
    ix_queued_request(run)
    # Refund above paid deposits held is refused.
    assert (
        err(
            run,
            "ixwithdrawal add WD-01 --request IX-01 --requested-on 2026-03-01"
            " --reason LandLost --refund-usd 99999",
        )
        == "refund_above_deposits"
    )
    ok(
        run,
        "ixwithdrawal add WD-01 --request IX-01 --requested-on 2026-03-01"
        " --reason LandLost --refund-usd 8000",
    )
    # Decision is second-person.
    assert err(run, "ixwithdrawal status WD-01 approved --on 2026-03-05") == (
        "segregation_of_duties"
    )
    approved = ok(run, "ixwithdrawal status WD-01 approved --on 2026-03-05", actor="ops.two")
    assert approved["ix_withdrawal"]["status"] == "approved"
    request = ok(run, "ixrequest show IX-01")["ix_request"]
    assert request["status"] == "withdrawn"
    assert request["queue_position"] is None
    ok(run, "ixwithdrawal status WD-01 processed --on 2026-03-10")
    # Report flags the paid deposit still held after withdrawal.
    status, payload, _ = run("ixrequest", "report", "--as-of", "2026-03-15")
    assert status == 1
    assert payload["ix_queue_report"]["withdrawn_holding_deposits"] == 1  # type: ignore[index]
    # Refunding it clears the concern.
    ok(run, "ixdeposit status DEP-01 refunded --on 2026-03-12", actor="ops.two")
    status, payload, _ = run("ixrequest", "report", "--as-of", "2026-03-15")
    assert status == 0
    assert payload["ix_queue_report"]["has_queue_concern"] is False  # type: ignore[index]


def test_queue_report_overdue_and_schema(run: Runner) -> None:
    assert SCHEMA_VERSION == 69
    assert SCHEMA_VERSION == 69
    assert SCHEMA_VERSION == 69
    ix_queued_request(run)
    ix_add_deposit(
        run, "DEP-09", **{"--kind": "study", "--amount-usd": "5000", "--due-on": "2026-02-01"}
    )
    ok(run, "ixmilestone add MS-01 --request IX-01 --kind permits --due-on 2026-02-01")
    status, payload, _ = run("ixrequest", "report", "--as-of", "2026-03-01")
    assert status == 1
    report = payload["ix_queue_report"]  # type: ignore[index]
    assert report["request_count"] == 1
    assert report["overdue_deposit_count"] == 1
    assert report["overdue_milestone_count"] == 1
    assert report["requests"][0]["queue_position"] == 1
    # Before the due dates the same queue is clean.
    status, _, _ = run("ixrequest", "report", "--as-of", "2026-01-15")
    assert status == 0
    # Unknown site filter is a typed not-found, exit 1.
    assert err_status(run, "ixrequest report --site SOL-99")[0] == 1


def test_viewer_cannot_mutate_interconnect(run: Runner) -> None:
    ix_queued_request(run)
    ok(run, "user add ADMIN1 --name AdminOne --role admin", actor="ADMIN1")
    ok(run, "user add VIEWER1 --name ViewerOne --role viewer", actor="ADMIN1")
    status, payload, _ = run(
        "ixdeposit",
        "add",
        "DEP-99",
        "--request",
        "IX-01",
        "--kind",
        "security",
        "--amount-usd",
        "100",
        "--due-on",
        "2026-02-01",
        actor="VIEWER1",
    )
    assert status == 1
    assert payload["error"] == "viewer_read_only"  # type: ignore[index]
    # Reads stay open to viewers.
    shown = ok(run, "ixrequest show IX-01", actor="VIEWER1")
    assert shown["ix_request"]["code"] == "IX-01"
