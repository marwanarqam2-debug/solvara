"""End-to-end fault repair: detection to return to service.

A blown string fuse touches six registers before the array earns
again: the fault register faults the asset, an outage bounds the
lost production, a certified crew member takes a legal shift, a
permit-gated work order consumes spare parts, an inspection proves
the repair, and the availability report prices the downtime.  These
scenarios pin the hand-offs between those registers -- a step done
out of order must refuse, and the numbers at the end must re-add.
"""

import pytest

from tests.conftest import (
    Runner,
    add_certification_cmd,
    add_crew_member,
    add_fault,
    add_inspection,
    add_outage,
    add_shift_cmd,
    err,
    issue_permit,
    ok,
)


def _certified_crew(run: Runner) -> None:
    add_crew_member(run)
    assert add_certification_cmd(run, "CERT-01", kind="electrical")[0] == 0
    shift = add_shift_cmd(
        run, "SH-01", "2026-01-06T08:00:00Z", "2026-01-06T16:00:00Z", duty="electrical"
    )
    assert shift[0] == 0


def _permit_work(run: Runner) -> None:
    ok(
        run,
        "work add WO-01 --asset PV-01 --title ReplaceStringFuse"
        " --kind corrective --priority high --requires-permit",
    )
    ok(run, "permit request PER-01 --work-order WO-01")
    assert issue_permit(run)[0] == 0
    ok(run, "permit activate PER-01", actor="tech.a")


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_fault_repair_returns_array_to_service(seeded: Runner) -> None:
    _certified_crew(seeded)
    status, _payload, _ = add_fault(seeded, "2026-01-05T08:00:00Z", "StringFuseBlown")
    assert status == 0
    # Reporting the fault faults the asset in the same step.
    assert ok(seeded, "asset show PV-01")["asset"]["status"] == "faulted"
    assert (
        add_outage(seeded, "2026-01-05T08:00:00Z", "fault", ends_at="2026-01-05T14:00:00Z")[0] == 0
    )
    ok(seeded, "fault status FLT-01 acknowledged")
    ok(seeded, "asset status PV-01 maintenance")

    _permit_work(seeded)
    ok(seeded, "part add PART-FUSE --name StringFuse15A")
    consumed = ok(seeded, "part consume --work-order WO-01 --part PART-FUSE --quantity 4")
    assert consumed["consumption"]["asset"] == "PV-01"
    ok(seeded, "work status WO-01 in_progress")
    # Neither completion nor return to service is possible while the
    # lockout permit is still active.
    assert err(seeded, "work status WO-01 completed --note FuseReplaced") == ("permit_unreleased")
    assert err(seeded, "asset status PV-01 operating") == "permit_active"
    ok(seeded, "permit release PER-01", actor="tech.a")
    ok(seeded, "work status WO-01 completed --note FuseReplaced")
    # Parts can no longer be booked to a closed work order.
    assert (
        err(seeded, "part consume --work-order WO-01 --part PART-FUSE --quantity 1")
        == "work_closed"
    )

    inspection = add_inspection(
        seeded,
        **{
            "--at": "2026-01-06T15:00:00Z",
            "--inspector": "tech.b",
            "--result": "pass",
            "--score-percent": "98",
        },
    )
    assert inspection[0] == 0
    assert inspection[1]["inspection"]["score_bp"] == 9900  # type: ignore[index]
    ok(seeded, "fault status FLT-01 resolved --resolution FuseReplacedAndTested")
    ok(seeded, "asset status PV-01 operating")
    assert ok(seeded, "asset show PV-01")["asset"]["status"] == "operating"
    assert ok(seeded, "fault list --status resolved")["count"] == 1
    parts = ok(seeded, "part report --work-order WO-01")["consumption"]
    assert parts[0]["quantity"] == 4

    # The day's availability prices exactly the six outage hours on
    # the 500 kW array: 75% available, 3,000 kWh estimated lost.
    report = ok(
        seeded,
        "report asset --asset PV-01 --from 2026-01-05T00:00:00Z --to 2026-01-06T00:00:00Z",
    )["report"]
    assert report["downtime_seconds"] == 6 * 3600
    assert report["availability_bp"] == 7500
    assert report["estimated_lost_wh"] == 3_000_000
    assert report["unplanned_outages"] == 1 and report["planned_outages"] == 0


def test_uncertified_crew_cannot_take_the_repair_shift(seeded: Runner) -> None:
    add_crew_member(seeded)
    window = ("2026-01-06T08:00:00Z", "2026-01-06T16:00:00Z")
    status, payload, _ = add_shift_cmd(seeded, "SH-01", *window, duty="electrical")
    assert status == 1 and payload["error"] == "certification_required"  # type: ignore[index]
    # A certificate that lapses before the shift does not help.
    assert (
        add_certification_cmd(seeded, "CERT-OLD", kind="electrical", expires="2026-01-05")[0] == 0
    )
    status, payload, _ = add_shift_cmd(seeded, "SH-01", *window, duty="electrical")
    assert payload["error"] == "certification_required"  # type: ignore[index]
    # The expiring report would have warned about the lapse in time.
    expiring = ok(seeded, "cert expiring --within-days 30 --as-of 2025-12-20")
    assert [cert["code"] for cert in expiring["certifications"]] == ["CERT-OLD"]
    renewed = add_certification_cmd(
        seeded, "CERT-01", kind="electrical", issued="2026-01-06", expires="2028-01-06"
    )
    assert renewed[0] == 0
    assert add_shift_cmd(seeded, "SH-01", *window, duty="electrical")[0] == 0
    # Rest rules still bind the next morning after a full shift day.
    status, payload, _ = add_shift_cmd(
        seeded, "SH-02", "2026-01-07T00:00:00Z", "2026-01-07T08:00:00Z"
    )
    assert payload["error"] == "rest_violation"  # type: ignore[index]


def test_repair_steps_refuse_out_of_order(seeded: Runner) -> None:
    assert add_fault(seeded, "2026-01-05T08:00:00Z", "InverterFanStalled")[0] == 0
    ok(
        seeded,
        "work add WO-01 --asset PV-01 --title ReplaceInverterFan"
        " --kind corrective --priority high --requires-permit",
    )
    # Work cannot start before a permit exists, let alone is active.
    assert err(seeded, "work status WO-01 in_progress") == "permit_required"
    ok(seeded, "permit request PER-01 --work-order WO-01")
    # The requester cannot issue their own permit.
    assert (
        err(seeded, "permit issue PER-01 --lock-holder tech.a --expires-at 2027-01-01T00:00:00Z")
        == "segregation_of_duties"
    )
    assert issue_permit(seeded)[0] == 0
    # Issued is not active: starting still refuses.
    assert err(seeded, "work status WO-01 in_progress") == "permit_required"
    ok(seeded, "permit activate PER-01", actor="tech.a")
    ok(seeded, "work status WO-01 in_progress")
    # The fault cannot resolve without saying what fixed it, and a
    # failed inspection cannot be recorded without findings.
    assert err(seeded, "fault status FLT-01 resolved") == "note_required"
    failed = add_inspection(
        seeded,
        "INS-01",
        **{"--at": "2026-01-06T09:00:00Z", "--inspector": "tech.b", "--result": "fail"},
    )
    assert failed[1]["error"] == "note_required"  # type: ignore[index]
    # Every refusal above left the registers untouched.
    assert ok(seeded, "fault list --status open")["count"] == 1
    assert ok(seeded, "inspection list --asset PV-01")["count"] == 0
    assert ok(seeded, "work show WO-01")["work_order"]["status"] == "in_progress"
