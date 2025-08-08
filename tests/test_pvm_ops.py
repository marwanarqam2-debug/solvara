"""PV certifications, shipments, warranty claims, scorecards, reports."""

from __future__ import annotations

import json

from solvara.schema import SCHEMA_VERSION
from solvara.tables import TABLE_ORDER
from tests.conftest import (
    Runner,
    assert_cli_surface,
    err,
    err_status,
    ok,
    pvm_add_cert,
    pvm_add_shipment,
    pvm_completed_batch,
    pvm_shipped_batch,
)

_PVM_TABLES = {
    "pvm_lines",
    "pvm_stations",
    "pvm_batches",
    "pvm_flash_tests",
    "pvm_defects",
    "pvm_certifications",
    "pvm_shipments",
    "pvm_claims",
    "pvm_scorecards",
}


def test_certification_and_shipment(seeded: Runner) -> None:
    pvm_completed_batch(seeded)
    # Uncertified modules do not ship.
    assert err(
        seeded,
        "pvshipment add SHIP-01 --batch BATCH-01 --site SITE-01"
        " --modules 10 --carrier RoadHaul --on 2026-02-01",
    ) == ("batch_not_certified")
    cert = pvm_add_cert(seeded)
    assert cert["status"] == "draft" and cert["expired_by_date"] is False
    assert (
        err(
            seeded,
            "pvcert add CERT-02 --batch BATCH-01"
            " --standard iec_61215 --cert-body TUV"
            " --certificate-no OTHER-1 --issued-on 2026-01-01"
            " --expires-on 2031-01-01",
        )
        == "certification_duplicate"
    )
    assert err_status(seeded, "pvcert status CERT-01 active")[1] == ("segregation_of_duties")
    ok(seeded, "pvcert status CERT-01 active --on 2026-01-20", actor="qa.lead")
    # Shipment quantity is capped by verified-passed availability (99).
    assert err(
        seeded,
        "pvshipment add SHIP-01 --batch BATCH-01 --site SITE-01"
        " --modules 100 --carrier RoadHaul --on 2026-02-01",
    ) == ("shipment_over_available")
    shipment = pvm_add_shipment(seeded)
    assert shipment["batch_available_modules"] == 49
    assert shipment["nameplate_w"] == 27500
    # A second planned shipment promises against the same pool.
    assert err(
        seeded,
        "pvshipment add SHIP-02 --batch BATCH-01 --site SITE-01"
        " --modules 50 --carrier RoadHaul --on 2026-02-01",
    ) == ("shipment_over_available")
    ok(
        seeded,
        "pvshipment add SHIP-02 --batch BATCH-01 --site SITE-01"
        " --modules 49 --carrier RoadHaul --on 2026-02-01",
    )
    # Dispatch marks the batch shipped; rejection frees its modules.
    dispatched = ok(seeded, "pvshipment status SHIP-01 dispatched --on 2026-02-02")["pvm_shipment"]
    assert dispatched["shipped_on"] == "2026-02-02"
    assert ok(seeded, "pvbatch show BATCH-01")["pvm_batch"]["status"] == "shipped"
    assert (
        err_status(seeded, "pvshipment status SHIP-01 delivered" " --on 2026-02-01")[1]
        == "delivered_before_shipped"
    )
    ok(seeded, "pvshipment status SHIP-02 dispatched --on 2026-02-02")
    ok(seeded, "pvshipment status SHIP-02 rejected --on 2026-02-06")
    batch = ok(seeded, "pvbatch show BATCH-01")["pvm_batch"]
    assert batch["shipped_modules"] == 50 and batch["available_modules"] == 49
    delivered = ok(seeded, "pvshipment status SHIP-01 delivered --on 2026-02-05")["pvm_shipment"]
    assert delivered["delivered_on"] == "2026-02-05"


def test_warranty_claim_and_rma(seeded: Runner) -> None:
    pvm_shipped_batch(seeded)
    # Claims are capped by modules shipped to the site (50).
    assert err(
        seeded,
        "pvclaim add CLM-01 --batch BATCH-01 --site SITE-01"
        " --claim-type product_warranty --modules-affected 51"
        " --reported-on 2027-01-01 --claim-amount-usd 1000",
    ) == ("claim_over_shipped")
    # Warranty expires 25 years after completion (2051-01-15).
    assert err(
        seeded,
        "pvclaim add CLM-01 --batch BATCH-01 --site SITE-01"
        " --claim-type product_warranty --modules-affected 5"
        " --reported-on 2052-01-01 --claim-amount-usd 1000",
    ) == ("warranty_expired")
    claim = ok(
        seeded,
        "pvclaim add CLM-01 --batch BATCH-01 --site SITE-01"
        " --shipment SHIP-01 --claim-type product_warranty"
        " --modules-affected 5 --reported-on 2027-01-01"
        " --claim-amount-usd 1000",
    )["pvm_claim"]
    assert claim["within_warranty"] is True
    assert claim["warranty_expires_on"] == "2051-01-15"
    # Approval is second-person, amount-capped and needs a remedy.
    assert err_status(
        seeded,
        "pvclaim status CLM-01 approved --on 2027-01-10"
        " --approved-amount-usd 800 --remedy replace",
    )[1] == ("segregation_of_duties")
    assert (
        err_status(
            seeded,
            "pvclaim status CLM-01 approved --on 2027-01-10"
            " --approved-amount-usd 1200 --remedy replace",
            actor="qa.lead",
        )[1]
        == "approved_over_claimed"
    )
    assert err_status(
        seeded,
        "pvclaim status CLM-01 approved --on 2027-01-10" " --approved-amount-usd 800",
        actor="qa.lead",
    )[1] == ("remedy_required")
    ok(seeded, "pvclaim status CLM-01 under_review")
    approved = ok(
        seeded,
        "pvclaim status CLM-01 approved --on 2027-01-10"
        " --approved-amount-usd 800 --remedy replace",
        actor="qa.lead",
    )["pvm_claim"]
    assert approved["approved_amount_cents"] == 80000
    assert approved["decided_by"] == "qa.lead"
    # RMA issuance, duplicate refusal, replacement, closure.
    assert err_status(seeded, "pvclaim status CLM-01 rma_issued")[1] == ("rma_code_required")
    ok(seeded, "pvclaim status CLM-01 rma_issued --rma-code RMA-001")
    ok(seeded, "pvclaim status CLM-01 replaced")
    closed = ok(seeded, "pvclaim status CLM-01 closed")["pvm_claim"]
    assert closed["is_open"] is False and closed["rma_code"] == "RMA-001"


def test_degradation_claim(seeded: Runner) -> None:
    pvm_shipped_batch(seeded)
    # Degradation claims need a measured loss.
    assert (
        err_status(
            seeded,
            "pvclaim add CLM-01 --batch BATCH-01"
            " --site SITE-01 --claim-type performance_degradation"
            " --modules-affected 10 --reported-on 2031-01-20"
            " --claim-amount-usd 500",
        )[1]
        == "measured_loss_required"
    )
    # Five whole years at 0.5%/yr warrants 2.5% loss; 2% is inside it.
    inside = ok(
        seeded,
        "pvclaim add CLM-01 --batch BATCH-01 --site SITE-01"
        " --claim-type performance_degradation --modules-affected 10"
        " --reported-on 2031-01-20 --measured-loss-percent 2"
        " --claim-amount-usd 500",
    )["pvm_claim"]
    assert inside["age_years"] == 5 and inside["warranted_loss_bp"] == 250
    assert inside["excess_loss_bp"] == -50 and inside["degradation_breach"] is False
    assert (
        err(
            seeded,
            "pvclaim status CLM-01 approved --on 2031-01-25"
            " --approved-amount-usd 400 --remedy credit",
            actor="qa.lead",
        )
        == "degradation_within_warranty"
    )
    ok(seeded, "pvclaim status CLM-01 rejected --on 2031-01-25", actor="qa.lead")
    # 4% measured loss breaches the warranted rate and can be approved.
    breach = ok(
        seeded,
        "pvclaim add CLM-02 --batch BATCH-01 --site SITE-01"
        " --claim-type performance_degradation --modules-affected 10"
        " --reported-on 2031-01-20 --measured-loss-percent 4"
        " --claim-amount-usd 500",
    )["pvm_claim"]
    assert breach["excess_loss_bp"] == 150 and breach["degradation_breach"] is True
    ok(
        seeded,
        "pvclaim status CLM-02 approved --on 2031-01-25 --approved-amount-usd 400"
        " --remedy credit",
        actor="qa.lead",
    )
    # Credit remedy cannot take an RMA.
    assert err(seeded, "pvclaim status CLM-02 rma_issued --rma-code RMA-009") == (
        "rma_remedy_mismatch"
    )


def test_supplier_scorecard(seeded: Runner) -> None:
    ok(seeded, "supplier add SUP-01 --name CellWorks --kind manufacturer" " --lead-time-days 30")
    card = ok(
        seeded,
        "pvscorecard add SC-01 --supplier SUP-01 --period 2026-01"
        " --lots-received 100 --lots-rejected 0 --defect-ppm 300"
        " --on-time-percent 99",
    )["pvm_scorecard"]
    assert card["grade"] == "A" and card["below_standard"] is False
    assert (
        err(
            seeded,
            "pvscorecard add SC-02 --supplier SUP-01"
            " --period 2026-01 --lots-received 10 --lots-rejected 0"
            " --defect-ppm 0 --on-time-percent 100",
        )
        == "scorecard_duplicate"
    )
    assert err_status(
        seeded,
        "pvscorecard add SC-02 --supplier SUP-01"
        " --period 2026-02 --lots-received 10 --lots-rejected 11"
        " --defect-ppm 0 --on-time-percent 100",
    )[1] == ("rejected_over_received")
    poor = ok(
        seeded,
        "pvscorecard add SC-02 --supplier SUP-01 --period 2026-02"
        " --lots-received 100 --lots-rejected 20 --defect-ppm 9000"
        " --on-time-percent 70",
    )["pvm_scorecard"]
    assert poor["grade"] == "D" and poor["reject_bp"] == 2000
    # Confirmation is second-person; then the card locks.
    assert err_status(seeded, "pvscorecard status SC-01 confirmed")[1] == ("segregation_of_duties")
    ok(seeded, "pvscorecard status SC-01 confirmed --on 2026-02-01", actor="qa.lead")
    ok(seeded, "pvscorecard status SC-02 confirmed --on 2026-03-01", actor="qa.lead")
    locked = ok(seeded, "pvscorecard status SC-02 locked")["pvm_scorecard"]
    assert locked["status"] == "locked"
    # Latest confirmed grade is D: supplier report exits 1.
    status, payload, _ = seeded("pvscorecard", "report", "--as-of", "2026-03-15")
    assert status == 1
    report = payload["pvm_supplier_report"]  # type: ignore[index]
    assert report["below_standard_suppliers"] == ["SUP-01"]
    assert report["suppliers"][0]["grade"] == "D"


def test_reports_and_exit_codes(seeded: Runner) -> None:
    pvm_shipped_batch(seeded)
    status, payload, _ = seeded("pvline", "report", "--as-of", "2026-03-01")
    assert status == 0
    quality = payload["pvm_quality_report"]  # type: ignore[index]
    assert quality["yield_bp"] == 9900 and quality["has_quality_concern"] is False
    assert quality["batches"][0]["available_modules"] == 49
    # Certification expiring within the horizon exits 1.
    status, payload, _ = seeded("pvcert", "report", "--as-of", "2030-12-15", "--within-days", "90")
    assert status == 1
    certs = payload["pvm_certification_report"]  # type: ignore[index]
    assert certs["expiring"] == ["CERT-01"] and certs["expired"] == []
    status, payload, _ = seeded("pvcert", "report", "--as-of", "2031-02-01")
    assert status == 1
    assert payload["pvm_certification_report"]["expired"] == ["CERT-01"]  # type: ignore[index]
    # An undecided claim older than 30 days is warranty bad news.
    ok(
        seeded,
        "pvclaim add CLM-01 --batch BATCH-01 --site SITE-01"
        " --claim-type connector --modules-affected 2"
        " --reported-on 2026-03-01 --claim-amount-usd 100",
    )
    status, payload, _ = seeded("pvclaim", "report", "--as-of", "2026-04-15")
    assert status == 1
    warranty = payload["pvm_warranty_report"]  # type: ignore[index]
    assert warranty["stale_claims"] == ["CLM-01"]
    assert warranty["undecided_count"] == 1
    status, _, _ = seeded("pvclaim", "report", "--as-of", "2026-03-20")
    assert status == 0


def test_cli_surface_schema_and_export(seeded: Runner, tmp_path) -> None:  # type: ignore[no-untyped-def]
    assert SCHEMA_VERSION == 75
    assert SCHEMA_VERSION == 75
    assert SCHEMA_VERSION == 75
    assert SCHEMA_VERSION == 75
    assert set(TABLE_ORDER) >= _PVM_TABLES
    mutating = {
        f"{group} {action}"
        for group in (
            "pvline",
            "pvstation",
            "pvbatch",
            "pvflash",
            "pvdefect",
            "pvcert",
            "pvshipment",
            "pvclaim",
            "pvscorecard",
        )
        for action in ("add", "status")
    }
    reads = {
        f"{group} {action}"
        for group in (
            "pvline",
            "pvstation",
            "pvbatch",
            "pvflash",
            "pvdefect",
            "pvcert",
            "pvshipment",
            "pvclaim",
            "pvscorecard",
        )
        for action in ("list", "show")
    } | {"pvline report", "pvcert report", "pvclaim report", "pvscorecard report"}
    assert_cli_surface(mutating, reads)
    pvm_shipped_batch(seeded)
    export_path = tmp_path / "export.json"
    status, _, _ = seeded("export", str(export_path))
    assert status == 0
    exported = json.loads(export_path.read_text())
    tables = exported["tables"]
    for table in _PVM_TABLES:
        assert table in tables, table
    assert len(tables["pvm_batches"]) == 1
    assert len(tables["pvm_shipments"]) == 1
