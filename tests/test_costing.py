"""Contractors, assignments, cost entries, rollups and performance."""

import pytest

from solvara import assignments, contractors, costing, entity
from solvara.errors import ValidationError
from solvara.store import Store
from tests.conftest import Runner
from tests.test_indexation import err, ok


def add_work(run: Runner, code: str = "WO-01", extra: str = "") -> dict:  # type: ignore[type-arg]
    return ok(
        run,
        f"work add {code} --asset PV-01 --title InspectArray {extra}".strip(),
    )["work_order"]


def add_contractor(run: Runner, code: str = "CON-01", extra: str = "") -> dict:  # type: ignore[type-arg]
    return ok(
        run,
        f"contractor add {code} --name AcmeEnergy --kind om_provider {extra}".strip(),
    )["contractor"]


def work_and_contractor(run: Runner) -> None:
    add_work(run)
    add_contractor(run)


def add_entry(
    run: Runner,
    code: str,
    *,
    work_order: str = "WO-01",
    kind: str = "labour",
    quantity: str = "1",
    rate: str = "50",
    on: str = "2026-02-01",
    extra: str = "",
    actor: str = "ops.lead",
) -> dict:  # type: ignore[type-arg]
    return ok(
        run,
        f"cost add {code} --work-order {work_order} --kind {kind}"
        f" --description CrewDay --quantity {quantity} --unit-rate-usd {rate}"
        f" --incurred-on {on} {extra}".strip(),
        actor=actor,
    )["cost_entry"]


def test_contractor_registry_update_and_lifecycle(seeded: Runner) -> None:
    created = add_contractor(
        seeded,
        extra="--contact-email ops@acme.example --day-rate-usd 800"
        " --hourly-rate-usd 120.50 --insurance-expiry-on 2027-06-30"
        " --rating-percent 87.5",
    )
    assert created["day_rate_cents"] == 80_000
    assert created["hourly_rate_usd"] == "120.50"
    assert created["rating_bp"] == 8750
    assert created["open_assignments"] == 0
    assert err(seeded, "contractor add CON-01 --name Again --kind general") == "duplicate_code"
    assert (
        err(seeded, "contractor add CON-02 --name Bad --kind general --contact-email nope")
        == "bad_email"
    )
    assert (
        err(
            seeded,
            "contractor add CON-02 --name Bad --kind general" " --contact-email a@localhost",
        )
        == "bad_email"
    )
    status, payload, _ = seeded(
        "contractor",
        "add",
        "CON-02",
        "--name",
        "Bad",
        "--kind",
        "general",
        "--contact-email",
        "a b@acme.example",
    )
    assert status == 2 and payload["error"] == "bad_email"  # type: ignore[index]
    assert (
        err(seeded, "contractor add CON-02 --name Bad --kind general --rating-percent 101")
        == "bad_rating"
    )
    assert (
        err(seeded, "contractor add CON-02 --name Bad --kind general --day-rate-usd=-1")
        == "negative_value"
    )
    add_contractor(seeded, "CON-02", "--insurance-expiry-on 2026-01-15")
    listed = ok(seeded, "contractor list --kind om_provider --status active")["contractors"]
    assert [item["code"] for item in listed] == ["CON-01", "CON-02"]
    assert ok(seeded, "contractor list --kind oem")["count"] == 0
    assert err(seeded, "contractor show CON-99") == "contractor_not_found"
    updated = ok(
        seeded,
        "contractor update CON-01 --day-rate-usd 850 --rating-percent 90"
        " --contact-email desk@acme.example",
    )["contractor"]
    assert updated["day_rate_cents"] == 85_000 and updated["rating_bp"] == 9000
    cleared = ok(seeded, "contractor update CON-01 --clear-insurance --clear-rating")["contractor"]
    assert cleared["insurance_expiry_on"] is None and cleared["rating_bp"] is None
    assert err(seeded, "contractor update CON-01") == "no_changes"
    assert err(seeded, "contractor update CON-01 --rating-percent=-5") == "bad_rating"
    assert err(seeded, "contractor update CON-99 --day-rate-usd 1") == "contractor_not_found"
    suspended = ok(seeded, "contractor status CON-01 suspended")["contractor"]
    assert suspended["status"] == "suspended"
    assert err(seeded, "contractor status CON-01 suspended") == "already_in_status"
    assert ok(seeded, "contractor status CON-01 active")["contractor"]["status"] == "active"
    assert ok(seeded, "contractor status CON-01 terminated")["contractor"]["status"] == "terminated"
    assert err(seeded, "contractor status CON-01 active") == "bad_transition"
    assert err(seeded, "contractor update CON-01 --day-rate-usd 900") == "contractor_terminated"
    shown = ok(seeded, "contractor show CON-02")["contractor"]
    assert shown["insurance_expiry_on"] == "2026-01-15"
    status, _, text = seeded("contractor", "list", as_json=False)
    assert status == 0 and "CON-02" in text


def test_contractor_insurance_expiring_report(seeded: Runner) -> None:
    add_contractor(seeded, "CON-OLD", "--insurance-expiry-on 2026-01-10")
    add_contractor(seeded, "CON-SOON", "--insurance-expiry-on 2026-03-01")
    add_contractor(seeded, "CON-FAR", "--insurance-expiry-on 2028-01-01")
    add_contractor(seeded, "CON-NONE")
    status, payload, _ = seeded(
        "contractor", "expiring", "--as-of", "2026-02-01", "--within-days", "60"
    )
    assert status == 1  # one live contractor is already uninsured
    report = payload["expiring"]  # type: ignore[index]
    assert [item["code"] for item in report["contractors"]] == ["CON-OLD", "CON-SOON"]
    assert report["expired_count"] == 1
    assert report["contractors"][0]["expired"] is True
    assert report["contractors"][0]["days_remaining"] == -22
    assert report["contractors"][1]["days_remaining"] == 28
    ok(seeded, "contractor status CON-OLD terminated")
    status, payload, _ = seeded("contractor", "expiring", "--as-of", "2026-02-01")
    assert status == 0
    assert payload["expiring"]["count"] == 1  # type: ignore[index]
    assert err(seeded, "contractor expiring --as-of 2026-02-01 --within-days=-1") == (
        "negative_value"
    )


def test_assignment_guards_and_lifecycle(seeded: Runner) -> None:
    add_work(seeded)
    add_contractor(seeded, extra="--insurance-expiry-on 2026-12-31")
    assigned = ok(
        seeded,
        "assignment add ASG-01 --work-order WO-01 --contractor CON-01"
        " --role lead --starts-on 2026-02-01 --ends-on 2026-03-01",
    )["assignment"]
    assert assigned["site"] == "SITE-01" and assigned["asset"] == "PV-01"
    assert (
        err(
            seeded,
            "assignment add ASG-02 --work-order WO-01 --contractor CON-01"
            " --starts-on 2026-02-15",
        )
        == "assignment_overlap"
    )
    follow_on = ok(
        seeded,
        "assignment add ASG-02 --work-order WO-01 --contractor CON-01"
        " --role support --starts-on 2026-03-01 --ends-on 2026-04-01",
    )["assignment"]
    assert follow_on["role"] == "support"
    assert err(seeded, "contractor status CON-01 terminated") == "open_assignments"
    listed = ok(seeded, "assignment list --contractor CON-01 --status active")["assignments"]
    assert [item["code"] for item in listed] == ["ASG-01", "ASG-02"]
    assert ok(seeded, "assignment list --work-order WO-01")["count"] == 2
    assert ok(seeded, "assignment show ASG-01")["assignment"]["contractor"] == "CON-01"
    assert err(seeded, "assignment show ASG-99") == "assignment_not_found"
    completed = ok(seeded, "assignment status ASG-01 completed")["assignment"]
    assert completed["status"] == "completed"
    assert err(seeded, "assignment status ASG-01 cancelled") == "bad_transition"
    assert ok(seeded, "assignment status ASG-02 cancelled")["assignment"]["status"] == "cancelled"
    # Insurance must cover the start date; starting on expiry day is fine.
    assert (
        err(
            seeded,
            "assignment add ASG-03 --work-order WO-01 --contractor CON-01"
            " --starts-on 2027-01-01",
        )
        == "insurance_expired"
    )
    ok(
        seeded,
        "assignment add ASG-03 --work-order WO-01 --contractor CON-01"
        " --starts-on 2026-12-31 --ends-on 2027-02-01",
    )
    ok(seeded, "assignment status ASG-03 completed")
    assert (
        err(
            seeded,
            "assignment add ASG-04 --work-order WO-01 --contractor CON-01"
            " --starts-on 2026-05-01 --ends-on 2026-05-01",
        )
        == "bad_period"
    )
    assert (
        err(
            seeded,
            "assignment add ASG-04 --work-order WO-99 --contractor CON-01"
            " --starts-on 2026-05-01",
        )
        == "work_order_not_found"
    )
    assert (
        err(
            seeded,
            "assignment add ASG-04 --work-order WO-01 --contractor CON-99"
            " --starts-on 2026-05-01",
        )
        == "contractor_not_found"
    )
    ok(seeded, "contractor status CON-01 suspended")
    assert (
        err(
            seeded,
            "assignment add ASG-04 --work-order WO-01 --contractor CON-01"
            " --starts-on 2026-05-01",
        )
        == "contractor_not_active"
    )
    ok(seeded, "contractor status CON-01 terminated")
    add_work(seeded, "WO-02")
    ok(seeded, "work status WO-02 cancelled")
    add_contractor(seeded, "CON-02")
    assert (
        err(
            seeded,
            "assignment add ASG-05 --work-order WO-02 --contractor CON-02"
            " --starts-on 2026-05-01",
        )
        == "work_closed"
    )


def test_domain_level_filter_validation(tmp_path) -> None:  # type: ignore[no-untyped-def]
    with Store(tmp_path / "x.db") as store:
        store.migrate()
        with pytest.raises(ValidationError):
            contractors.list_contractors(store, kind="bogus")
        with pytest.raises(ValidationError):
            assignments.list_assignments(store, status="bogus")
        with pytest.raises(ValidationError):
            costing.list_costs(store, kind="bogus")
        with pytest.raises(ValidationError) as raised:
            costing.exact_amount_cents(10**12, 10**12)
        assert raised.value.code == "out_of_range"
        with pytest.raises(ValidationError):
            entity.approve_row(
                store,
                "ops.lead",
                table="secrets",
                row={"code": "X-01", "created_by": "other"},
                entity="cost_entry",
                audit_action="cost.approve",
                segregation_message="no",
            )


def test_cost_entry_exact_arithmetic_and_lifecycle(seeded: Runner) -> None:
    work_and_contractor(seeded)
    estimate = add_entry(seeded, "CST-01", quantity="2.5", rate="40", extra="--contractor CON-01")
    assert estimate["amount_cents"] == 10_000
    assert estimate["quantity"] == "2.500" and estimate["amount_usd"] == "100.00"
    assert estimate["status"] == "estimated"
    # 1.5 units at one cent is 1.5 cents: refused, never rounded.
    assert (
        err(
            seeded,
            "cost add CST-X --work-order WO-01 --kind parts --description Fuse"
            " --quantity 1.5 --unit-rate-usd 0.01 --incurred-on 2026-02-01",
        )
        == "inexact_amount"
    )
    assert (
        err(
            seeded,
            "cost add CST-X --work-order WO-01 --kind parts --description Fuse"
            " --quantity 0 --unit-rate-usd 1 --incurred-on 2026-02-01",
        )
        == "non_positive_value"
    )
    assert (
        err(
            seeded,
            "cost add CST-X --work-order WO-01 --kind parts --description Fuse"
            " --quantity 1.2345 --unit-rate-usd 1 --incurred-on 2026-02-01",
        )
        == "fractional_unit"
    )
    assert (
        err(
            seeded,
            "cost add CST-X --work-order WO-01 --kind parts --description Fuse"
            " --quantity 1 --unit-rate-usd=-1 --incurred-on 2026-02-01",
        )
        == "negative_value"
    )
    assert (
        err(
            seeded,
            "cost add CST-01 --work-order WO-01 --kind parts --description Fuse"
            " --quantity 1 --unit-rate-usd 1 --incurred-on 2026-02-01",
        )
        == "duplicate_code"
    )
    assert (
        err(
            seeded,
            "cost add CST-X --work-order WO-99 --kind parts --description Fuse"
            " --quantity 1 --unit-rate-usd 1 --incurred-on 2026-02-01",
        )
        == "work_order_not_found"
    )
    # Actualize with a repriced quantity: 3 x 40.00 = 120.00 exactly.
    actual = ok(seeded, "cost actualize CST-01 --quantity 3 --incurred-on 2026-02-03")["cost_entry"]
    assert actual["amount_cents"] == 12_000 and actual["status"] == "actual"
    assert err(seeded, "cost actualize CST-01") == "bad_transition"
    assert err(seeded, "cost approve CST-01") == "segregation_of_duties"
    approved = ok(seeded, "cost approve CST-01", actor="finance.lead")["cost_entry"]
    assert approved["approved_by"] == "finance.lead"
    assert err(seeded, "cost approve CST-01", actor="finance.lead") == "bad_transition"
    assert err(seeded, "cost void CST-01") == "cost_approved_immutable"
    add_entry(seeded, "CST-02", kind="parts", quantity="4", rate="25.25")
    assert ok(seeded, "cost void CST-02")["cost_entry"]["status"] == "void"
    assert err(seeded, "cost void CST-02") == "already_in_status"
    add_entry(seeded, "CST-03", kind="travel", rate="80", extra="--status actual")
    listed = ok(seeded, "cost list --work-order WO-01 --status actual")["cost_entries"]
    assert [item["code"] for item in listed] == ["CST-03"]
    by_contractor = ok(seeded, "cost list --contractor CON-01 --kind labour")["cost_entries"]
    assert [item["code"] for item in by_contractor] == ["CST-01"]
    assert ok(seeded, "cost show CST-01")["cost_entry"]["site"] == "SITE-01"
    assert err(seeded, "cost show CST-99") == "cost_entry_not_found"
    status, _, text = seeded("cost", "list", as_json=False)
    assert status == 0 and "CST-01" in text


def test_cost_contractor_status_and_closed_work_guards(seeded: Runner) -> None:
    work_and_contractor(seeded)
    ok(seeded, "contractor status CON-01 suspended")
    assert (
        err(
            seeded,
            "cost add CST-01 --work-order WO-01 --kind labour --description Crew"
            " --quantity 1 --unit-rate-usd 10 --incurred-on 2026-02-01"
            " --contractor CON-01 --status actual",
        )
        == "contractor_suspended"
    )
    # Estimates may still be planned against a suspended contractor.
    add_entry(seeded, "CST-01", extra="--contractor CON-01")
    assert err(seeded, "cost actualize CST-01") == "contractor_suspended"
    ok(seeded, "contractor status CON-01 active")
    assert ok(seeded, "cost actualize CST-01")["cost_entry"]["status"] == "actual"
    ok(seeded, "contractor status CON-01 terminated")
    assert (
        err(
            seeded,
            "cost add CST-02 --work-order WO-01 --kind labour --description Crew"
            " --quantity 1 --unit-rate-usd 10 --incurred-on 2026-02-01"
            " --contractor CON-01",
        )
        == "contractor_terminated"
    )
    add_work(seeded, "WO-02")
    ok(seeded, "work status WO-02 cancelled")
    assert (
        err(
            seeded,
            "cost add CST-03 --work-order WO-02 --kind labour --description Crew"
            " --quantity 1 --unit-rate-usd 10 --incurred-on 2026-02-01",
        )
        == "work_closed"
    )
    assert (
        err(
            seeded,
            "cost add CST-03 --work-order WO-01 --kind labour --description Crew"
            " --quantity 1 --unit-rate-usd 10 --incurred-on 2026-02-01"
            " --contractor CON-99",
        )
        == "contractor_not_found"
    )


def test_work_order_cost_summary_rollup(seeded: Runner) -> None:
    work_and_contractor(seeded)
    empty = ok(seeded, "cost summary WO-01")["summary"]
    assert empty["estimated_cents"] == 0 and empty["variance_bp"] is None
    assert empty["contractor_share_bp"] is None and empty["entries"] == 0
    add_entry(seeded, "CST-E1", quantity="10", rate="50", extra="--contractor CON-01")
    add_entry(seeded, "CST-E2", kind="parts", quantity="2", rate="100")
    add_entry(
        seeded,
        "CST-A1",
        quantity="11",
        rate="50",
        extra="--contractor CON-01 --status actual",
    )
    ok(seeded, "cost approve CST-A1", actor="finance.lead")
    add_entry(seeded, "CST-A2", kind="parts", rate="90", extra="--status actual")
    add_entry(seeded, "CST-V1", kind="travel", rate="30")
    ok(seeded, "cost void CST-V1")
    summary = ok(seeded, "cost summary WO-01")["summary"]
    assert summary["estimated_cents"] == 70_000
    assert summary["actual_cents"] == 64_000
    assert summary["approved_cents"] == 55_000
    assert summary["unapproved_cents"] == 9_000
    assert summary["variance_cents"] == -6_000
    assert summary["variance_bp"] == -857  # -6000/70000 half-up
    assert summary["contractor_cents"] == 55_000
    assert summary["internal_cents"] == 9_000
    assert summary["contractor_share_bp"] == 8594  # 55000/64000
    assert summary["entries"] == 4 and summary["void_count"] == 1
    by_kind = {item["kind"]: item for item in summary["by_kind"]}
    assert by_kind["labour"]["estimated_cents"] == 50_000
    assert by_kind["labour"]["actual_cents"] == 55_000
    assert by_kind["parts"]["approved_cents"] == 0
    assert by_kind["travel"]["actual_cents"] == 0
    assert err(seeded, "cost summary WO-99") == "work_order_not_found"
    status, _, text = seeded("cost", "summary", "WO-01", as_json=False)
    assert status == 0 and "variance_bp" in text


def test_contractor_performance_and_period_report(seeded: Runner) -> None:
    add_contractor(seeded, extra="--rating-percent 80 --insurance-expiry-on 2026-06-30")
    add_work(
        seeded,
        "WO-01",
        "--scheduled-start 2027-05-01T00:00:00Z --scheduled-end 2027-06-01T00:00:00Z",
    )
    add_work(
        seeded,
        "WO-02",
        "--scheduled-start 2020-01-01T00:00:00Z --scheduled-end 2020-02-01T00:00:00Z",
    )
    add_work(seeded, "WO-03")
    for code, work_order in (("ASG-01", "WO-01"), ("ASG-02", "WO-02"), ("ASG-03", "WO-03")):
        ok(
            seeded,
            f"assignment add {code} --work-order {work_order} --contractor CON-01"
            " --starts-on 2026-01-05",
        )
    for work_order in ("WO-01", "WO-02"):
        ok(seeded, f"work status {work_order} in_progress")
        ok(seeded, f"work status {work_order} completed --note Done")
    ok(seeded, "assignment status ASG-01 completed")
    ok(seeded, "assignment status ASG-02 completed")
    add_entry(seeded, "CST-E1", quantity="10", rate="50", extra="--contractor CON-01")
    add_entry(
        seeded,
        "CST-A1",
        quantity="12",
        rate="50",
        extra="--contractor CON-01 --status actual",
    )
    ok(seeded, "cost approve CST-A1", actor="finance.lead")
    add_entry(seeded, "CST-I1", kind="parts", rate="40", extra="--status actual")
    add_entry(
        seeded,
        "CST-LATE",
        work_order="WO-03",
        kind="travel",
        rate="25",
        on="2026-05-01",
        extra="--status actual",
    )
    performance = ok(seeded, "contractor performance CON-01 --as-of 2026-07-01")["performance"]
    assert performance["assignments"] == 3
    assert performance["open_assignments"] == 1
    assert performance["completed_assignments"] == 2
    assert performance["completed_work_orders"] == 2
    assert performance["on_time_assessed"] == 2 and performance["on_time"] == 1
    assert performance["on_time_bp"] == 5000
    assert performance["estimated_cents"] == 50_000
    assert performance["actual_cents"] == 60_000
    assert performance["approved_cents"] == 60_000
    assert performance["cost_variance_cents"] == 10_000
    assert performance["cost_variance_bp"] == 2000
    assert performance["rating_bp"] == 8000
    assert performance["insurance_expired"] is True
    assert err(seeded, "contractor performance CON-99 --as-of 2026-07-01") == (
        "contractor_not_found"
    )
    report = ok(seeded, "cost report --from 2026-02-01 --to 2026-02-28 --site SITE-01")["report"]
    assert report["entries"] == 3
    assert report["estimated_cents"] == 50_000
    assert report["actual_cents"] == 64_000
    assert report["internal_cents"] == 4_000
    assert report["contractor_cents"] == 60_000
    assert report["contractors"] == [
        {"contractor": "CON-01", "actual_cents": 60_000, "share_bp": 9375}
    ]
    by_kind = {item["kind"]: item["actual_cents"] for item in report["by_kind"]}
    assert by_kind["labour"] == 60_000 and by_kind["parts"] == 4_000
    fleet = ok(seeded, "cost report --from 2026-01-01 --to 2026-12-31")["report"]
    assert fleet["site"] is None and fleet["actual_cents"] == 66_500
    assert err(seeded, "cost report --from 2026-03-01 --to 2026-02-01") == "bad_period"
    assert err(seeded, "cost report --from 2026-01-01 --to 2026-02-01 --site SITE-99") == (
        "site_not_found"
    )
    status, _, text = seeded(
        "contractor", "performance", "CON-01", "--as-of", "2026-07-01", as_json=False
    )
    assert status == 0 and "on_time_bp" in text


def test_performance_without_assessed_work(seeded: Runner) -> None:
    add_contractor(seeded, "CON-NEW")
    performance = ok(seeded, "contractor performance CON-NEW --as-of 2026-01-01")["performance"]
    assert performance["on_time_bp"] is None
    assert performance["cost_variance_bp"] is None
    assert performance["insurance_expired"] is False
    assert performance["completed_work_orders"] == 0


def test_contractor_insurance_update_and_internal_actualize(seeded: Runner) -> None:
    add_contractor(seeded)
    updated = ok(
        seeded, "contractor update CON-01 --insurance-expiry-on 2028-03-31" " --hourly-rate-usd 99"
    )["contractor"]
    assert updated["insurance_expiry_on"] == "2028-03-31"
    assert updated["hourly_rate_cents"] == 9_900
    add_work(seeded)
    add_entry(seeded, "CST-INT", kind="equipment", quantity="2", rate="15")
    actualized = ok(seeded, "cost actualize CST-INT --unit-rate-usd 16")["cost_entry"]
    assert actualized["amount_cents"] == 3_200
    assert actualized["contractor"] is None
