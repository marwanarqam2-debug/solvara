"""Interconnection requests, queue positions, studies and deposits."""

from __future__ import annotations

from tests.conftest import (
    Runner,
    err,
    err_status,
    ix_add_deposit,
    ix_add_request,
    ix_add_study,
    ix_completed_study,
    ix_queued_request,
    ix_site,
    ok,
)


def test_request_validation_refuses_not_clamps(run: Runner) -> None:
    ix_site(run)
    assert (
        err(
            run,
            "ixrequest add IX-01 --site SOL-01 --applicant Acme --technology solar"
            " --capacity-kw 4000 --export-kw 4500 --voltage-kv 33 --poi NorthGate"
            " --cluster C1 --submitted-on 2026-01-05 --target-cod-on 2027-06-01",
        )
        == "export_above_capacity"
    )
    assert (
        err(
            run,
            "ixrequest add IX-01 --site SOL-01 --applicant Acme --technology solar"
            " --capacity-kw 5000 --export-kw 4500 --voltage-kv 33 --poi NorthGate"
            " --cluster C1 --submitted-on 2026-01-05 --target-cod-on 2026-01-05",
        )
        == "target_cod_not_after"
    )
    request = ix_add_request(run)
    assert request["queue_position"] is None
    assert request["export_w"] == 4500000
    # One live request per site/cluster/POI.
    assert (
        err(
            run,
            "ixrequest add IX-02 --site SOL-01 --applicant Beta --technology wind"
            " --capacity-kw 1000 --export-kw 900 --voltage-kv 33 --poi NorthGate"
            " --cluster C1 --submitted-on 2026-01-06 --target-cod-on 2027-06-01",
        )
        == "ix_request_exists"
    )
    assert err_status(run, "ixrequest show IX-99") == (1, "ix_request_not_found")


def test_queue_position_needs_paid_application_deposit(run: Runner) -> None:
    ix_site(run)
    ix_add_request(run)
    assert err(run, "ixrequest status IX-01 submitted") == "ix_deposit_unpaid"
    ix_add_deposit(run)
    assert err(run, "ixrequest status IX-01 submitted") == "ix_deposit_unpaid"
    ok(run, "ixdeposit status DEP-01 paid --on 2026-01-15")
    queued = ok(run, "ixrequest status IX-01 submitted")["ix_request"]
    assert queued["queue_position"] == 1
    assert queued["deposits_paid_cents"] == 1000000
    # Direct withdrawal is refused; the withdrawal record owns it.
    assert err(run, "ixrequest status IX-01 withdrawn") == "ix_use_withdrawal"


def test_queue_order_and_export_ahead(run: Runner) -> None:
    first = ix_queued_request(run)
    assert first["queue_position"] == 1
    # Second site, later submission, same cluster: position 2.
    ok(run, "site add SOL-02 --name Field2 --kind solar --grid-limit-kw 10000")
    ix_add_request(
        run,
        "IX-02",
        **{
            "--site": "SOL-02",
            "--submitted-on": "2026-01-10",
            "--export-kw": "2000",
            "--capacity-kw": "2000",
        },
    )
    ix_add_deposit(run, "DEP-02", **{"--request": "IX-02"})
    ok(run, "ixdeposit status DEP-02 paid --on 2026-01-15")
    second = ok(run, "ixrequest status IX-02 submitted")["ix_request"]
    assert second["queue_position"] == 2
    assert second["export_ahead_w"] == 4500000
    listed = ok(run, "ixrequest list --cluster C1")["ix_requests"]
    assert [row["code"] for row in listed] == ["IX-01", "IX-02"]


def test_study_order_and_second_person_completion(run: Runner) -> None:
    ix_queued_request(run)
    # System-impact before feasibility completes is refused.
    assert (
        err(
            run,
            "ixstudy add ST-02 --request IX-01 --kind system_impact"
            " --started-on 2026-02-01 --due-on 2026-04-01 --cost-usd 50000",
        )
        == "ix_study_order"
    )
    ix_add_study(run)
    # in_study needs the feasibility study on file: now satisfied.
    assert ok(run, "ixrequest status IX-01 in_study")["ix_request"]["status"] == "in_study"
    ok(run, "ixstudy status ST-01 in_progress")
    # Creator cannot complete their own study.
    assert err(run, "ixstudy status ST-01 completed --on 2026-02-20") == "segregation_of_duties"
    done = ok(run, "ixstudy status ST-01 completed --on 2026-02-20", actor="ops.two")["ix_study"]
    assert done["completed_by"] == "ops.two"
    # Facilities still needs system-impact first.
    assert (
        err(
            run,
            "ixstudy add ST-03 --request IX-01 --kind facilities"
            " --started-on 2026-03-01 --due-on 2026-05-01 --cost-usd 80000",
        )
        == "ix_study_order"
    )
    ix_completed_study(run, "ST-02", "system_impact")
    facilities = ix_add_study(run, "ST-03", **{"--kind": "facilities", "--max-export-kw": "4500"})
    assert facilities["max_export_w"] == 4500000
    # A study may not promise more export than requested.
    assert (
        err(
            run,
            "ixstudy add ST-04 --request IX-01 --kind feasibility"
            " --started-on 2026-03-01 --due-on 2026-05-01 --cost-usd 1"
            " --max-export-kw 9999",
        )
        == "max_export_above_request"
    )


def test_deposit_lifecycle_and_second_person(run: Runner) -> None:
    ix_queued_request(run)
    ix_add_deposit(run, "DEP-09", **{"--kind": "security", "--amount-usd": "5000"})
    # Waiving is second-person.
    assert err(run, "ixdeposit status DEP-09 waived --on 2026-02-01") == "segregation_of_duties"
    waived = ok(run, "ixdeposit status DEP-09 waived --on 2026-02-01", actor="ops.two")
    assert waived["ix_deposit"]["status"] == "waived"
    # Paid application deposit refunds second-person only.
    assert err(run, "ixdeposit status DEP-01 refunded --on 2026-02-01") == "segregation_of_duties"
    refunded = ok(run, "ixdeposit status DEP-01 refunded --on 2026-02-01", actor="ops.two")
    assert refunded["ix_deposit"]["settled_by"] == "ops.two"
    # Terminal states do not move.
    assert err(run, "ixdeposit status DEP-01 paid --on 2026-02-02") == "bad_transition"
