"""Carbon registry: projects, batches, movements, emissions, reports."""

from __future__ import annotations

import json
from pathlib import Path

from solvara.schema import SCHEMA_VERSION
from tests.conftest import Runner, err, err_status, ok


def add_project(run: Runner, code: str = "CP-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "--site": "SITE-01",
        "--standard": "vcs",
        "--project-type": "renewable_energy",
        "--vintage-start": "2024",
        "--vintage-end": "2026",
        "--expected-annual-tco2e": "1000",
        "--validator": "VerifierCo",
    }
    fields.update(over)
    argv = ["carbon", "project-add", code]
    for flag, value in fields.items():
        if value:
            argv += [flag, value]
    status, payload, _ = run(*argv)
    assert status == 0, payload
    return payload["carbon_project"]  # type: ignore[index,return-value]


def verify_project(run: Runner, code: str = "CP-01") -> None:
    ok(run, f"carbon project-status {code} validated")
    ok(run, f"carbon project-status {code} verified")


def issue_batch(run: Runner, code: str = "CB-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "--project": "CP-01",
        "--vintage-year": "2025",
        "--quantity-tco2e": "500",
        "--serial-start": "1001",
        "--serial-end": "1500",
        "--issued-on": "2026-02-01",
    }
    fields.update(over)
    argv = ["credit", "issue", code]
    for flag, value in fields.items():
        if value:
            argv += [flag, value]
    status, payload, _ = run(*argv)
    assert status == 0, payload
    return payload["credit_batch"]  # type: ignore[index,return-value]


def live_batch(run: Runner, code: str = "CB-01", **over: str) -> dict:  # type: ignore[type-arg]
    batch = issue_batch(run, code, **over)
    ok(run, f"credit activate {code}")
    return batch


def seeded_project(run: Runner) -> None:
    add_project(run)
    verify_project(run)


# -- projects ---------------------------------------------------------


def test_project_lifecycle_and_totals(seeded: Runner) -> None:
    project = add_project(seeded)
    assert project["status"] == "registered"
    assert project["site"] == "SITE-01" and project["standard"] == "vcs"
    assert project["batch_count"] == 0 and project["issued_tco2e"] == 0
    assert project["expected_total_tco2e"] == 3000
    # Cannot skip validation.
    assert err(seeded, "carbon project-status CP-01 verified") == "bad_transition"
    assert err(seeded, "carbon project-status CP-01 registered") == "already_in_status"
    verify_project(seeded)
    shown = ok(seeded, "carbon project-show CP-01")["carbon_project"]
    assert shown["status"] == "verified" and shown["validator"] == "VerifierCo"
    # Suspend and reinstate through validation again.
    ok(seeded, "carbon project-status CP-01 suspended")
    assert err(seeded, "carbon project-status CP-01 verified") == "bad_transition"
    ok(seeded, "carbon project-status CP-01 validated")
    ok(seeded, "carbon project-status CP-01 verified")
    listed = ok(seeded, "carbon project-list --site SITE-01 --status verified")
    assert listed["count"] == 1
    assert ok(seeded, "carbon project-list --standard gold_standard")["count"] == 0
    assert err_status(seeded, "carbon project-show CP-99")[0] == 1


def test_project_validation_rules(seeded: Runner) -> None:
    base = (
        "carbon project-add {code} --site SITE-01 --standard vcs"
        " --project-type avoidance --vintage-start {start} --vintage-end {end}"
        " --expected-annual-tco2e {expected}"
    )
    assert err(seeded, base.format(code="CP-02", start=2027, end=2026, expected=10)) == (
        "bad_vintage_range"
    )
    assert err(seeded, base.format(code="CP-02", start=1800, end=2026, expected=10)) == (
        "bad_vintage"
    )
    assert err(seeded, base.format(code="CP-02", start=2024, end=2026, expected=0)) == (
        "non_positive_value"
    )
    assert err(
        seeded,
        "carbon project-add CP-02 --site SITE-99 --standard vcs"
        " --project-type avoidance --vintage-start 2024 --vintage-end 2026"
        " --expected-annual-tco2e 10",
    )
    add_project(seeded)
    assert (
        err(
            seeded,
            "carbon project-add CP-01 --site SITE-01 --standard other"
            " --project-type removal --vintage-start 2024 --vintage-end 2026"
            " --expected-annual-tco2e 10",
        )
        == "duplicate_code"
    )


def test_project_without_validator_cannot_validate(seeded: Runner) -> None:
    add_project(seeded, **{"--validator": ""})
    assert err(seeded, "carbon project-status CP-01 validated") == "validator_required"
    # Closing a registered project with no batches is fine.
    ok(seeded, "carbon project-status CP-01 closed")
    assert err(seeded, "carbon project-status CP-01 validated") == "bad_transition"


def test_project_close_blocked_by_live_batches(seeded: Runner) -> None:
    seeded_project(seeded)
    live_batch(seeded)
    assert err(seeded, "carbon project-status CP-01 closed") == "project_has_live_batches"
    ok(
        seeded,
        "retire add RT-01 --batch CB-01 --quantity-tco2e 500 --beneficiary Buyer"
        " --purpose offset --retired-on 2026-03-01",
    )
    closed = ok(seeded, "carbon project-status CP-01 closed")["carbon_project"]
    assert closed["status"] == "closed" and closed["retired_tco2e"] == 500


# -- batches ----------------------------------------------------------


def test_batch_issue_activate_and_serial_lookup(seeded: Runner) -> None:
    seeded_project(seeded)
    batch = issue_batch(seeded)
    assert batch["status"] == "issued" and batch["available_tco2e"] == 500
    assert batch["project"] == "CP-01" and batch["site"] == "SITE-01"
    # Movements refuse an unactivated batch.
    assert (
        err(
            seeded,
            "retire add RT-01 --batch CB-01 --quantity-tco2e 1 --beneficiary B"
            " --purpose offset --retired-on 2026-03-01",
        )
        == "batch_not_movable"
    )
    ok(seeded, "credit activate CB-01")
    assert err(seeded, "credit activate CB-01") == "already_in_status"
    found = ok(seeded, "credit serial 1001")["serial"]
    assert found["code"] == "CB-01" and found["offset_in_batch"] == 0
    assert ok(seeded, "credit serial 1500")["serial"]["offset_in_batch"] == 499
    assert err(seeded, "credit serial 1501") == "serial_not_found"
    assert err(seeded, "credit serial 0") == "non_positive_value"
    listed = ok(seeded, "credit list --project CP-01 --vintage-year 2025")
    assert listed["count"] == 1
    assert ok(seeded, "credit list --status retired")["count"] == 0


def test_batch_serial_range_and_overlap_rules(seeded: Runner) -> None:
    seeded_project(seeded)
    issue = (
        "credit issue {code} --project CP-01 --vintage-year {vintage}"
        " --quantity-tco2e {qty} --serial-start {start} --serial-end {end}"
        " --issued-on {on}"
    )
    # Range length must equal quantity.
    assert (
        err(
            seeded,
            issue.format(
                code="CB-01", vintage=2025, qty=500, start=1001, end=1499, on="2026-02-01"
            ),
        )
        == "serial_range_mismatch"
    )
    assert (
        err(
            seeded,
            issue.format(code="CB-01", vintage=2025, qty=1, start=100, end=99, on="2026-02-01"),
        )
        == "bad_serial_range"
    )
    # Vintage outside the project range, and issuance before vintage.
    assert (
        err(
            seeded,
            issue.format(code="CB-01", vintage=2027, qty=10, start=1, end=10, on="2027-02-01"),
        )
        == "vintage_out_of_range"
    )
    assert (
        err(
            seeded,
            issue.format(code="CB-01", vintage=2025, qty=10, start=1, end=10, on="2024-12-31"),
        )
        == "issued_before_vintage"
    )
    issue_batch(seeded)  # serials 1001..1500
    # Overlap at either edge and fully inside are all refused.
    for start, end in ((1500, 1599), (901, 1001), (1100, 1199), (1, 2000)):
        qty = end - start + 1
        assert (
            err(
                seeded,
                issue.format(
                    code="CB-02", vintage=2025, qty=qty, start=start, end=end, on="2026-02-02"
                ),
            )
            == "serial_overlap"
        ), (start, end)
    # Adjacent serials are fine.
    issue_batch(
        seeded,
        "CB-02",
        **{"--quantity-tco2e": "100", "--serial-start": "1501", "--serial-end": "1600"},
    )
    assert ok(seeded, "credit list --project CP-01")["count"] == 2


def test_batch_requires_verified_project(seeded: Runner) -> None:
    add_project(seeded)
    assert (
        err(
            seeded,
            "credit issue CB-01 --project CP-01 --vintage-year 2025"
            " --quantity-tco2e 10 --serial-start 1 --serial-end 10 --issued-on 2026-02-01",
        )
        == "project_not_verified"
    )
    ok(seeded, "carbon project-status CP-01 validated")
    assert (
        err(
            seeded,
            "credit issue CB-01 --project CP-01 --vintage-year 2025"
            " --quantity-tco2e 10 --serial-start 1 --serial-end 10 --issued-on 2026-02-01",
        )
        == "project_not_verified"
    )
    assert err_status(seeded, "credit show CB-99")[0] == 1


# -- transfers --------------------------------------------------------


def request_transfer(run: Runner, code: str = "TR-01", qty: str = "200", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "--batch": "CB-01",
        "--quantity-tco2e": qty,
        "--counterparty": "BuyerCo",
        "--transfer-on": "2026-03-01",
    }
    fields.update(over)
    argv = ["transfer", "add", code]
    for flag, value in fields.items():
        if value:
            argv += [flag, value]
    status, payload, _ = run(*argv)
    assert status == 0, payload
    return payload["credit_transfer"]  # type: ignore[index,return-value]


def test_transfer_second_person_and_completion(seeded: Runner) -> None:
    seeded_project(seeded)
    live_batch(seeded)
    transfer = request_transfer(seeded)
    assert transfer["status"] == "pending" and transfer["requested_by"] == "ops.lead"
    # Requester cannot approve or reject their own transfer.
    assert err(seeded, "transfer approve TR-01") == "segregation_of_duties"
    assert err(seeded, "transfer reject TR-01") == "segregation_of_duties"
    # Completion requires approval first.
    assert err(seeded, "transfer complete TR-01", actor="finance.lead") == "bad_transition"
    approved = ok(seeded, "transfer approve TR-01 --on 2026-03-02", actor="finance.lead")[
        "credit_transfer"
    ]
    assert approved["status"] == "approved" and approved["approved_by"] == "finance.lead"
    batch = ok(seeded, "credit show CB-01")["credit_batch"]
    assert batch["reserved_tco2e"] == 200 and batch["available_tco2e"] == 500
    assert (
        err(seeded, "transfer complete TR-01 --on 2026-02-01", actor="finance.lead")
        == "completed_before_transfer"
    )
    done = ok(seeded, "transfer complete TR-01 --on 2026-03-03", actor="finance.lead")[
        "credit_transfer"
    ]
    assert done["status"] == "completed" and done["completed_on"] == "2026-03-03"
    batch = ok(seeded, "credit show CB-01")["credit_batch"]
    assert batch["transferred_tco2e"] == 200 and batch["available_tco2e"] == 300
    assert batch["reserved_tco2e"] == 0 and batch["status"] == "available"
    assert err(seeded, "transfer approve TR-01", actor="finance.lead") == "bad_transition"
    assert ok(seeded, "transfer list --batch CB-01 --status completed")["count"] == 1
    assert err_status(seeded, "transfer show TR-99")[0] == 1


def test_transfer_reservation_blocks_overcommit(seeded: Runner) -> None:
    seeded_project(seeded)
    live_batch(seeded)  # 500 available
    request_transfer(seeded, "TR-01", qty="400")
    request_transfer(seeded, "TR-02", qty="400")
    ok(seeded, "transfer approve TR-01", actor="finance.lead")
    # Second approval would over-commit the batch.
    assert err(seeded, "transfer approve TR-02", actor="finance.lead") == "insufficient_credits"
    # New requests and retirements see the reservation too.
    assert (
        err(
            seeded,
            "transfer add TR-03 --batch CB-01 --quantity-tco2e 101"
            " --counterparty X --transfer-on 2026-03-01",
        )
        == "insufficient_credits"
    )
    assert (
        err(
            seeded,
            "retire add RT-01 --batch CB-01 --quantity-tco2e 101 --beneficiary B"
            " --purpose offset --retired-on 2026-03-01",
        )
        == "insufficient_credits"
    )
    # Rejecting the approved transfer releases the reservation.
    ok(seeded, "transfer reject TR-01", actor="finance.lead")
    ok(seeded, "transfer approve TR-02", actor="finance.lead")
    ok(seeded, "transfer complete TR-02", actor="finance.lead")
    batch = ok(seeded, "credit show CB-01")["credit_batch"]
    assert batch["available_tco2e"] == 100 and batch["transferred_tco2e"] == 400


def test_transfer_all_credits_marks_transferred_out(seeded: Runner) -> None:
    seeded_project(seeded)
    live_batch(seeded)
    request_transfer(seeded, qty="500")
    ok(seeded, "transfer approve TR-01", actor="finance.lead")
    ok(seeded, "transfer complete TR-01", actor="finance.lead")
    batch = ok(seeded, "credit show CB-01")["credit_batch"]
    assert batch["status"] == "transferred_out" and batch["available_tco2e"] == 0
    assert (
        err(
            seeded,
            "transfer add TR-02 --batch CB-01 --quantity-tco2e 1"
            " --counterparty X --transfer-on 2026-03-02",
        )
        == "batch_not_movable"
    )


def test_transfer_validation_rules(seeded: Runner) -> None:
    seeded_project(seeded)
    live_batch(seeded)
    assert (
        err(
            seeded,
            "transfer add TR-01 --batch CB-01 --quantity-tco2e 501"
            " --counterparty X --transfer-on 2026-03-01",
        )
        == "insufficient_credits"
    )
    assert (
        err(
            seeded,
            "transfer add TR-01 --batch CB-01 --quantity-tco2e 0"
            " --counterparty X --transfer-on 2026-03-01",
        )
        == "non_positive_value"
    )
    assert (
        err(
            seeded,
            "transfer add TR-01 --batch CB-01 --quantity-tco2e 1"
            " --counterparty X --transfer-on 2026-01-01",
        )
        == "movement_before_issuance"
    )
    request_transfer(seeded)
    assert (
        err(
            seeded,
            "transfer add TR-01 --batch CB-01 --quantity-tco2e 1"
            " --counterparty X --transfer-on 2026-03-01",
        )
        == "duplicate_code"
    )


# -- retirements ------------------------------------------------------


def retire(run: Runner, code: str = "RT-01", qty: str = "200", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "--batch": "CB-01",
        "--quantity-tco2e": qty,
        "--beneficiary": "BuyerCo",
        "--purpose": "offset",
        "--retired-on": "2026-03-15",
        "--certificate-ref": "CERT-2026-1",
    }
    fields.update(over)
    argv = ["retire", "add", code]
    for flag, value in fields.items():
        if value:
            argv += [flag, value]
    status, payload, _ = run(*argv)
    assert status == 0, payload
    return payload["credit_retirement"]  # type: ignore[index,return-value]


def test_retirement_updates_batch_status(seeded: Runner) -> None:
    seeded_project(seeded)
    live_batch(seeded)
    retirement = retire(seeded)
    assert retirement["status"] == "recorded"
    assert retirement["certificate_ref"] == "CERT-2026-1"
    batch = ok(seeded, "credit show CB-01")["credit_batch"]
    assert batch["status"] == "partially_retired"
    assert batch["retired_tco2e"] == 200 and batch["available_tco2e"] == 300
    assert batch["retired_bp"] == 4000
    retire(seeded, "RT-02", qty="300", **{"--purpose": "compliance"})
    batch = ok(seeded, "credit show CB-01")["credit_batch"]
    assert batch["status"] == "retired" and batch["available_tco2e"] == 0
    assert ok(seeded, "retire list --purpose compliance")["count"] == 1
    assert ok(seeded, "retire show RT-01")["credit_retirement"]["beneficiary"] == "BuyerCo"
    assert err_status(seeded, "retire show RT-99")[0] == 1


def test_retirement_cancel_restores_credits(seeded: Runner) -> None:
    seeded_project(seeded)
    live_batch(seeded)
    retire(seeded, qty="500")
    assert ok(seeded, "credit show CB-01")["credit_batch"]["status"] == "retired"
    # Recorder cannot cancel their own retirement.
    assert err(seeded, "retire cancel RT-01") == "segregation_of_duties"
    assert (
        err(seeded, "retire cancel RT-01 --on 2026-03-01", actor="auditor")
        == "cancelled_before_retirement"
    )
    cancelled = ok(seeded, "retire cancel RT-01 --on 2026-03-20", actor="auditor")[
        "credit_retirement"
    ]
    assert cancelled["status"] == "cancelled" and cancelled["cancelled_by"] == "auditor"
    batch = ok(seeded, "credit show CB-01")["credit_batch"]
    assert batch["status"] == "available" and batch["available_tco2e"] == 500
    assert err(seeded, "retire cancel RT-01", actor="auditor") == "already_in_status"


def test_mixed_movements_exhaust_batch(seeded: Runner) -> None:
    seeded_project(seeded)
    live_batch(seeded)
    retire(seeded, qty="300")
    request_transfer(seeded, qty="200")
    ok(seeded, "transfer approve TR-01", actor="finance.lead")
    ok(seeded, "transfer complete TR-01", actor="finance.lead")
    batch = ok(seeded, "credit show CB-01")["credit_batch"]
    assert batch["available_tco2e"] == 0 and batch["status"] == "retired"
    project = ok(seeded, "carbon project-show CP-01")["carbon_project"]
    assert project["issued_tco2e"] == 500
    assert project["transferred_tco2e"] == 200 and project["retired_tco2e"] == 300


# -- emissions --------------------------------------------------------


def add_emissions(run: Runner, code: str = "EM-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "--site": "SITE-01",
        "--period": "2026-03",
        "--scope": "2",
        "--category": "grid",
        "--tco2e": "250.5",
        "--methodology": "location-based",
    }
    fields.update(over)
    argv = ["emissions", "add", code]
    for flag, value in fields.items():
        if value:
            argv += [flag, value]
    status, payload, _ = run(*argv)
    assert status == 0, payload
    return payload["emissions_entry"]  # type: ignore[index,return-value]


def test_emissions_lifecycle_second_person(seeded: Runner) -> None:
    entry = add_emissions(seeded)
    assert entry["status"] == "draft" and entry["tco2e_milli"] == 250_500
    assert entry["tco2e"] == "250.500" and entry["scope"] == 2
    assert err(seeded, "emissions status EM-01 verified") == "segregation_of_duties"
    assert err(seeded, "emissions status EM-01 locked", actor="auditor") == "bad_transition"
    verified = ok(seeded, "emissions status EM-01 verified --on 2026-04-01", actor="auditor")[
        "emissions_entry"
    ]
    assert verified["verified_by"] == "auditor" and verified["verified_on"] == "2026-04-01"
    # Verified may reopen to draft, clearing the verifier.
    reopened = ok(seeded, "emissions status EM-01 draft")["emissions_entry"]
    assert reopened["verified_by"] is None
    ok(seeded, "emissions status EM-01 verified", actor="auditor")
    ok(seeded, "emissions status EM-01 locked")
    assert err(seeded, "emissions status EM-01 draft") == "bad_transition"
    assert ok(seeded, "emissions list --period 2026-03 --scope 2")["count"] == 1
    assert ok(seeded, "emissions show EM-01")["emissions_entry"]["category"] == "grid"
    assert err_status(seeded, "emissions show EM-99")[0] == 1


def test_emissions_uniqueness_and_validation(seeded: Runner) -> None:
    add_emissions(seeded)
    assert (
        err(
            seeded,
            "emissions add EM-02 --site SITE-01 --period 2026-03 --scope 2"
            " --category grid --tco2e 1",
        )
        == "duplicate_emissions_entry"
    )
    # Same period, different scope/category is a distinct row.
    add_emissions(seeded, "EM-02", **{"--scope": "1", "--category": "diesel", "--tco2e": "10"})
    assert (
        err(
            seeded,
            "emissions add EM-03 --site SITE-01 --period 2026-13 --scope 1"
            " --category x --tco2e 1",
        )
        == "bad_month"
    )
    assert (
        err(
            seeded,
            "emissions add EM-03 --site SITE-01 --period 2026-04 --scope 1"
            " --category x --tco2e -1",
        )
        == "negative_value"
    )
    assert err(seeded, "emissions list --scope 9") == "bad_scope"
    assert err(seeded, "emissions list --period 2026-13") == "bad_month"


# -- reports ----------------------------------------------------------


def test_carbon_summary_per_project_and_vintage(seeded: Runner) -> None:
    seeded_project(seeded)
    live_batch(seeded)  # 2025, 500
    live_batch(
        seeded,
        "CB-02",
        **{
            "--vintage-year": "2024",
            "--quantity-tco2e": "1200",
            "--serial-start": "2001",
            "--serial-end": "3200",
            "--issued-on": "2025-02-01",
        },
    )
    retire(seeded, qty="200")
    request_transfer(seeded, qty="100")
    ok(seeded, "transfer approve TR-01", actor="finance.lead")
    ok(seeded, "transfer complete TR-01", actor="finance.lead")
    summary = ok(seeded, "carbon summary")["carbon_summary"]
    assert summary["issued_tco2e"] == 1700
    assert summary["available_tco2e"] == 1400
    assert summary["transferred_tco2e"] == 100 and summary["retired_tco2e"] == 200
    assert summary["batch_count"] == 2
    (project,) = summary["projects"]
    assert project["project"] == "CP-01" and project["over_expected_vintages"] == [2024]
    vintages = {row["vintage_year"]: row for row in summary["vintages"]}
    assert vintages[2024]["issued_tco2e"] == 1200
    assert vintages[2025]["available_tco2e"] == 200
    filtered = ok(seeded, "carbon summary --project CP-01 --site SITE-01")["carbon_summary"]
    assert filtered["issued_tco2e"] == 1700
    assert err_status(seeded, "carbon summary --project CP-99")[0] == 1
    status, _payload, text = seeded("carbon", "summary", as_json=False)
    assert status == 0 and "issued 1700 tCO2e" in text


def test_net_position_emissions_vs_retirements(seeded: Runner) -> None:
    seeded_project(seeded)
    live_batch(seeded)
    retire(seeded, qty="200")  # retired 2026-03-15
    add_emissions(seeded)  # 250.5 draft
    # Draft emissions: partial, excluded from the net, exit 1.
    status, payload, _ = seeded("carbon", "net-position", "--period", "2026-03")
    assert status == 1
    report = payload["net_position"]  # type: ignore[index]
    assert report["partial"] is True and report["emissions_tco2e_milli"] == 0
    assert report["draft_emissions_tco2e_milli"] == 250_500
    assert report["retired_tco2e"] == 200 and report["net_tco2e_milli"] == -200_000
    ok(seeded, "emissions status EM-01 verified", actor="auditor")
    add_emissions(seeded, "EM-02", **{"--scope": "1", "--category": "diesel", "--tco2e": "49.5"})
    ok(seeded, "emissions status EM-02 verified", actor="auditor")
    status, payload, _ = seeded("carbon", "net-position", "--period", "2026-03")
    assert status == 1  # 300 emitted vs 200 retired: uncovered
    report = payload["net_position"]  # type: ignore[index]
    assert report["emissions_tco2e"] == "300.000"
    assert report["scope_1_tco2e_milli"] == 49_500
    assert report["scope_2_tco2e_milli"] == 250_500
    assert report["net_tco2e"] == "100.000" and report["uncovered"] is True
    assert report["covered_bp"] == 6667
    retire(seeded, "RT-02", qty="100", **{"--retired-on": "2026-03-20"})
    status, payload, _ = seeded(
        "carbon", "net-position", "--period", "2026-03", "--site", "SITE-01"
    )
    assert status == 0
    assert payload["net_position"]["net_tco2e_milli"] == 0  # type: ignore[index]
    # Other months see neither side.
    empty = ok(seeded, "carbon net-position --period 2026-04")["net_position"]
    assert empty["emissions_tco2e_milli"] == 0 and empty["retired_tco2e"] == 0
    assert empty["covered_bp"] is None


def test_aging_report_buckets_old_vintages(seeded: Runner) -> None:
    seeded_project(seeded)
    live_batch(seeded)  # vintage 2025
    live_batch(
        seeded,
        "CB-02",
        **{
            "--vintage-year": "2024",
            "--quantity-tco2e": "100",
            "--serial-start": "2001",
            "--serial-end": "2100",
            "--issued-on": "2025-02-01",
        },
    )
    status, payload, _ = seeded("carbon", "aging", "--as-of", "2029-01-01")
    assert status == 1  # >3y credits remain
    report = payload["carbon_aging"]  # type: ignore[index]
    assert report["batch_count"] == 2 and report["available_tco2e"] == 600
    assert report["buckets"]["over_three_years"] == 600 and report["stale"] is True
    assert [row["batch"] for row in report["batches"]] == ["CB-02", "CB-01"]
    status, payload, _ = seeded("carbon", "aging", "--as-of", "2026-06-01", "--min-age-years", "2")
    assert status == 0
    report = payload["carbon_aging"]  # type: ignore[index]
    assert [row["batch"] for row in report["batches"]] == ["CB-02"]
    assert report["buckets"]["two_to_three_years"] == 100
    assert err(seeded, "carbon aging --as-of 2026-06-01 --min-age-years -1") == "negative_value"


def test_ledger_export_merges_movements(seeded: Runner) -> None:
    seeded_project(seeded)
    live_batch(seeded)
    request_transfer(seeded, qty="100")
    ok(seeded, "transfer approve TR-01", actor="finance.lead")
    ok(seeded, "transfer complete TR-01", actor="finance.lead")
    retire(seeded, qty="200")
    retire(seeded, "RT-02", qty="50", **{"--retired-on": "2026-04-01"})
    ok(seeded, "retire cancel RT-02", actor="auditor")
    ledger = ok(seeded, "carbon ledger")["carbon_ledger"]
    assert ledger["count"] == 3
    assert ledger["completed_transfer_tco2e"] == 100
    assert ledger["recorded_retirement_tco2e"] == 200
    assert [(e["date"], e["kind"], e["code"]) for e in ledger["entries"]] == [
        ("2026-03-01", "transfer", "TR-01"),
        ("2026-03-15", "retirement", "RT-01"),
        ("2026-04-01", "retirement", "RT-02"),
    ]
    window = ok(seeded, "carbon ledger --from 2026-03-10 --to 2026-03-31")["carbon_ledger"]
    assert [e["code"] for e in window["entries"]] == ["RT-01"]
    assert window["entries"][0]["certificate_ref"] == "CERT-2026-1"
    assert err(seeded, "carbon ledger --from 2026-04-01 --to 2026-03-01") == "bad_period"
    status, _payload, text = seeded("carbon", "ledger", as_json=False)
    assert status == 0 and "3 ledger entries" in text


def test_carbon_tables_export_at_current_schema(seeded: Runner, tmp_path: Path) -> None:
    seeded_project(seeded)
    live_batch(seeded)
    retire(seeded, qty="10")
    add_emissions(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == SCHEMA_VERSION  # type: ignore[index]
    counts = payload["counts"]  # type: ignore[index]
    assert counts["carbon_projects"] == 1 and counts["credit_batches"] == 1
    assert counts["credit_retirements"] == 1 and counts["emissions_inventory"] == 1
    export_path = tmp_path / "export.json"
    assert seeded("export", str(export_path))[0] == 0
    document = json.loads(export_path.read_text())
    assert document["schema_version"] == SCHEMA_VERSION
    assert document["tables"]["carbon_projects"][0]["code"] == "CP-01"
    assert document["tables"]["credit_batches"][0]["serial_start"] == 1001
    assert seeded("verify", str(export_path))[0] == 0


def test_carbon_cli_surface_and_docs() -> None:
    from solvara.cli import MUTATING, build_parser, leaf_commands

    leaves = leaf_commands(build_parser())
    expected_mutating = {
        "carbon project-add",
        "carbon project-status",
        "credit issue",
        "credit activate",
        "transfer add",
        "transfer approve",
        "transfer reject",
        "transfer complete",
        "retire add",
        "retire cancel",
        "emissions add",
        "emissions status",
    }
    expected_reads = {
        "carbon project-list",
        "carbon project-show",
        "carbon summary",
        "carbon net-position",
        "carbon aging",
        "carbon ledger",
        "credit list",
        "credit show",
        "credit serial",
        "transfer list",
        "transfer show",
        "retire list",
        "retire show",
        "emissions list",
        "emissions show",
    }
    for leaf in expected_mutating:
        assert leaf in leaves and leaf in MUTATING, leaf
    for leaf in expected_reads:
        assert leaf in leaves and leaf not in MUTATING, leaf
    docs = Path("docs/commands.md").read_text()
    for leaf in expected_mutating | expected_reads:
        assert f"`{leaf}" in docs, leaf


def test_empty_registry_reports(seeded: Runner) -> None:
    summary = ok(seeded, "carbon summary")["carbon_summary"]
    assert summary["issued_tco2e"] == 0 and summary["projects"] == []
    assert summary["retired_bp"] is None
    aging = ok(seeded, "carbon aging --as-of 2026-01-01")["carbon_aging"]
    assert aging["batch_count"] == 0 and aging["stale"] is False
    ledger = ok(seeded, "carbon ledger")["carbon_ledger"]
    assert ledger["count"] == 0 and ledger["entries"] == []
    assert err_status(seeded, "carbon ledger --project CP-99")[0] == 1
    assert ok(seeded, "carbon project-list")["count"] == 0
    assert ok(seeded, "credit list --site SITE-01")["count"] == 0
    assert ok(seeded, "transfer list")["count"] == 0
    assert ok(seeded, "retire list")["count"] == 0
    assert ok(seeded, "emissions list --site SITE-01")["count"] == 0


def test_carbon_audit_trail_and_text_rendering(seeded: Runner) -> None:
    seeded_project(seeded)
    live_batch(seeded)
    retire(seeded, qty="500")
    status, payload, _ = seeded("audit", "--entity", "credit_batch", "--code", "CB-01")
    assert status == 0
    actions = [entry["action"] for entry in payload["audit"]]  # type: ignore[index]
    assert actions == ["credit.issue", "credit.activate", "credit.status"]
    # Retired batches drop out of aging; serial still resolves.
    aging = ok(seeded, "carbon aging --as-of 2030-01-01")["carbon_aging"]
    assert aging["batch_count"] == 0
    found = ok(seeded, "credit serial 1250")["serial"]
    assert found["status"] == "retired"
    for argv in (
        ("carbon", "project-list"),
        ("credit", "list"),
        ("transfer", "list"),
        ("retire", "list"),
        ("emissions", "list"),
        ("carbon", "aging", "--as-of", "2026-01-01"),
    ):
        status, _payload, text = seeded(*argv, as_json=False)
        assert status == 0 and text.strip(), argv
