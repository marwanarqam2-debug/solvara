"""Document control: revision families, approval chain, reports."""

from __future__ import annotations

import json
from pathlib import Path

from tests.conftest import Runner
from tests.test_procurement import assert_error_cases, err, ok


def add_doc(
    run: Runner,
    code: str = "DOC-PV-MANUAL",
    revision: int = 1,
    extra: str = "--asset PV-01",
    kind: str = "manual",
    review: str = "2027-01-01",
) -> dict:  # type: ignore[type-arg]
    text = (
        f"document add {code} --revision {revision} --kind {kind}"
        f" --title PvManual --review-due-on {review} {extra}"
    )
    return ok(run, text)["document"]


def coverage(run: Runner) -> tuple[int, dict]:  # type: ignore[type-arg]
    status, payload, _ = run("document", "coverage", "--as-of", "2026-02-01")
    return status, payload  # type: ignore[return-value]


def test_document_register_show_list_history(seeded: Runner) -> None:
    created = add_doc(seeded)
    assert created["status"] == "draft"
    assert created["reference"] == "DOC-PV-MANUAL@1"
    assert created["site"] == "SITE-01"  # derived from the asset
    assert created["asset"] == "PV-01"
    add_doc(seeded, revision=2, extra="--asset PV-01 --supersedes DOC-PV-MANUAL@1")
    shown = ok(seeded, "document show DOC-PV-MANUAL")["document"]
    assert shown["revision"] == 2  # no approved revision yet: highest wins
    first = ok(seeded, "document show DOC-PV-MANUAL --revision 1")["document"]
    assert first["supersedes_code"] is None
    history = ok(seeded, "document history DOC-PV-MANUAL")["document_history"]
    assert history["revision_count"] == 2
    assert history["approved_revision"] is None
    assert history["latest_revision"] == 2
    listed = ok(seeded, "document list --asset PV-01 --kind manual")
    assert listed["count"] == 2
    assert ok(seeded, "document list --status approved")["count"] == 0
    status, _, text = seeded("document", "list", as_json=False)
    assert status == 0 and "DOC-PV-MANUAL" in text


def test_document_family_and_validation_errors(seeded: Runner) -> None:
    add_doc(seeded)
    cases = [
        (
            "document add DOC-PV-MANUAL --revision 1 --kind manual --title X"
            " --review-due-on 2027-01-01 --asset PV-01",
            1,
            "duplicate_revision",
        ),
        (
            "document add DOC-PV-MANUAL --revision 2 --kind drawing --title X"
            " --review-due-on 2027-01-01 --asset PV-01",
            1,
            "document_family_mismatch",
        ),
        (
            "document add DOC-PV-MANUAL --revision 2 --kind manual --title X"
            " --review-due-on 2027-01-01 --asset BAT-01",
            1,
            "document_family_mismatch",
        ),
        (
            "document add DOC-OTHER --revision 0 --kind manual --title X"
            " --review-due-on 2027-01-01",
            2,
            "non_positive_value",
        ),
        (
            "document add DOC-OTHER --revision 1 --kind manual --title X"
            " --review-due-on 2027-13-01",
            2,
            "bad_date",
        ),
        (
            "document add DOC-OTHER --revision 1 --kind manual --title X"
            " --review-due-on 2027-01-01 --asset PV-01 --site SITE-99",
            2,
            "asset_site_mismatch",
        ),
        (
            "document add DOC-OTHER --revision 1 --kind manual --title X"
            " --review-due-on 2027-01-01 --asset NOPE-01",
            1,
            "asset_not_found",
        ),
        (
            "document add DOC-OTHER --revision 1 --kind manual --title X"
            " --review-due-on 2027-01-01 --site SITE-99",
            1,
            "site_not_found",
        ),
        ("document show DOC-99", 1, "document_not_found"),
        ("document show DOC-PV-MANUAL --revision 9", 1, "document_not_found"),
        ("document history DOC-99", 1, "document_not_found"),
    ]
    assert_error_cases(seeded, cases)


def test_document_supersedes_validation(seeded: Runner) -> None:
    add_doc(seeded)
    base = "document add DOC-PV-MANUAL --kind manual --title X --review-due-on 2027-01-01"
    cases = [
        (f"{base} --revision 2 --asset PV-01 --supersedes OTHER@1", 2, "bad_supersedes"),
        (f"{base} --revision 2 --asset PV-01 --supersedes DOC-PV-MANUAL@2", 2, "bad_supersedes"),
        (f"{base} --revision 2 --asset PV-01 --supersedes DOC-PV-MANUAL@x", 2, "bad_supersedes"),
        (
            f"{base} --revision 10 --asset PV-01 --supersedes DOC-PV-MANUAL@9",
            1,
            "document_not_found",
        ),
    ]
    assert_error_cases(seeded, cases)


def approve_doc(
    run: Runner, revision: int, effective: str = "2026-02-01", code: str = "DOC-PV-MANUAL"
) -> dict:  # type: ignore[type-arg]
    text = f"document approve {code} --revision {revision} --effective-on {effective}"
    return ok(run, text, actor="doc.controller")["document"]


def test_document_approval_supersedes_previous_revision(seeded: Runner) -> None:
    add_doc(seeded)
    assert err(seeded, "document approve DOC-PV-MANUAL --revision 1 --effective-on 2026-02-01") == (
        1,
        "segregation_of_duties",
    )
    first = approve_doc(seeded, 1)
    assert first["status"] == "approved"
    assert first["approved_by"] == "doc.controller"
    assert first["effective_on"] == "2026-02-01"
    add_doc(seeded, revision=2)
    second = approve_doc(seeded, 2, effective="2026-06-01")
    assert second["supersedes_code"] == "DOC-PV-MANUAL@1"
    history = ok(seeded, "document history DOC-PV-MANUAL")["document_history"]
    assert history["approved_revision"] == 2
    statuses = {r["revision"]: r["status"] for r in history["revisions"]}
    assert statuses == {1: "superseded", 2: "approved"}
    assert ok(seeded, "document show DOC-PV-MANUAL")["document"]["revision"] == 2
    assert err(
        seeded,
        "document approve DOC-PV-MANUAL --revision 2 --effective-on 2026-07-01",
        actor="doc.controller",
    ) == (1, "bad_transition")


def test_document_stale_revision_and_review_window(seeded: Runner) -> None:
    add_doc(seeded, revision=1)
    add_doc(seeded, revision=3)
    approve_doc(seeded, 3)
    add_doc(seeded, revision=2)
    assert err(
        seeded,
        "document approve DOC-PV-MANUAL --revision 2 --effective-on 2026-03-01",
        actor="doc.controller",
    ) == (1, "stale_revision")
    add_doc(seeded, "DOC-CERT", revision=1, kind="certificate", review="2026-05-01")
    assert err(
        seeded,
        "document approve DOC-CERT --revision 1 --effective-on 2026-05-01",
        actor="doc.controller",
    ) == (2, "bad_period")


def test_document_withdraw_rules(seeded: Runner) -> None:
    add_doc(seeded)
    approve_doc(seeded, 1)
    # Approved manual of operating PV-01 cannot be withdrawn.
    assert err(seeded, "document withdraw DOC-PV-MANUAL --reason obsolete") == (
        1,
        "document_in_use",
    )
    add_doc(seeded, revision=2)
    withdrawn = ok(
        seeded, "document withdraw DOC-PV-MANUAL --revision 2 --reason superseded-draft"
    )["document"]
    assert withdrawn["status"] == "withdrawn"
    assert withdrawn["withdraw_reason"] == "superseded-draft"
    assert err(seeded, "document withdraw DOC-PV-MANUAL --revision 2 --reason again") == (
        1,
        "already_in_status",
    )
    # A site procedure can be withdrawn while approved.
    add_doc(seeded, "DOC-PROC", kind="procedure", extra="--site SITE-01")
    approve_doc(seeded, 1, code="DOC-PROC")
    gone = ok(seeded, "document withdraw DOC-PROC --reason retired")["document"]
    assert gone["status"] == "withdrawn"
    # Superseded history cannot be withdrawn.
    add_doc(seeded, revision=3)
    approve_doc(seeded, 3, effective="2026-06-01")
    assert err(seeded, "document withdraw DOC-PV-MANUAL --revision 1 --reason tidy") == (
        1,
        "bad_transition",
    )


def test_document_review_report_overdue_and_due_soon(seeded: Runner) -> None:
    add_doc(seeded, review="2026-03-01")
    approve_doc(seeded, 1, effective="2025-03-01")
    add_doc(seeded, "DOC-PROC", kind="procedure", extra="--site SITE-01", review="2026-04-15")
    approve_doc(seeded, 1, effective="2025-04-15", code="DOC-PROC")
    add_doc(seeded, "DOC-DRAFT", kind="report", extra="", review="2026-01-01")
    status, payload, _ = seeded(
        "document", "review", "--as-of", "2026-03-11", "--within-days", "60"
    )
    assert status == 1
    report = payload["review_report"]  # type: ignore[index]
    assert report["overdue_count"] == 1
    assert report["overdue"][0]["code"] == "DOC-PV-MANUAL"
    assert report["overdue"][0]["days_overdue"] == 10
    assert report["due_soon_count"] == 1
    assert report["due_soon"][0]["days_until_due"] == 35
    assert report["approved_count"] == 2  # the draft is not counted
    status, _, text = seeded("document", "review", "--as-of", "2026-02-01", as_json=False)
    assert status == 0 and "overdue_count: 0" in text
    assert err(seeded, "document review --as-of 2026-02-01 --within-days -1") == (
        2,
        "negative_value",
    )


def test_document_coverage_report(seeded: Runner) -> None:
    # PV-01 and BAT-01 operate at SITE-01; neither has a manual yet.
    status, payload = coverage(seeded)
    assert status == 1
    report = payload["coverage_report"]  # type: ignore[index]
    assert report["operating_assets"] == 2
    assert [row["asset"] for row in report["uncovered"]] == ["BAT-01", "PV-01"]
    add_doc(seeded)
    status, payload = coverage(seeded)
    assert status == 1  # a draft manual covers nothing
    approve_doc(seeded, 1)
    status, payload = coverage(seeded)
    report = payload["coverage_report"]  # type: ignore[index]
    assert [row["asset"] for row in report["uncovered"]] == ["BAT-01"]
    covered = {row["asset"]: row["manuals"] for row in report["covered"]}
    assert covered["PV-01"] == ["DOC-PV-MANUAL@1"]
    # A site-scoped manual covers the remaining asset.
    add_doc(seeded, "DOC-SITE-MANUAL", extra="--site SITE-01")
    approve_doc(seeded, 1, code="DOC-SITE-MANUAL")
    status, payload = coverage(seeded)
    assert status == 0
    assert payload["coverage_report"]["uncovered_count"] == 0  # type: ignore[index]


def test_document_fleet_wide_manual_covers_all(seeded: Runner) -> None:
    add_doc(seeded, "DOC-FLEET", extra="")
    approve_doc(seeded, 1, code="DOC-FLEET")
    status, payload = coverage(seeded)
    assert status == 0
    report = payload["coverage_report"]  # type: ignore[index]
    assert report["covered_count"] == 2
    assert all(row["manuals"] == ["DOC-FLEET@1"] for row in report["covered"])


def test_procurement_and_documents_export_verify_audit(seeded: Runner, tmp_path: Path) -> None:
    from tests.test_procurement import placed_order, receive, stocked_supplier

    stocked_supplier(seeded)
    placed_order(seeded)
    receive(seeded, "GR-01", "FUSE-01:4")
    add_doc(seeded)
    approve_doc(seeded, 1)
    add_doc(seeded, revision=2)
    approve_doc(seeded, 2, effective="2026-06-01")
    export_path = tmp_path / "export.json"
    assert seeded("export", str(export_path))[0] == 0
    document = json.loads(export_path.read_text())
    tables = document["tables"]
    assert [row["code"] for row in tables["suppliers"]] == ["SUP-01"]
    assert len(tables["supplier_parts"]) == 2
    assert [row["code"] for row in tables["purchase_orders"]] == ["PO-01"]
    assert len(tables["purchase_lines"]) == 2
    assert [row["code"] for row in tables["goods_receipts"]] == ["GR-01"]
    assert len(tables["receipt_lines"]) == 1
    # Same family code on two revisions must verify clean.
    assert [(row["code"], row["revision"]) for row in tables["documents"]] == [
        ("DOC-PV-MANUAL", 1),
        ("DOC-PV-MANUAL", 2),
    ]
    assert seeded("verify", str(export_path))[0] == 0
    audit = ok(seeded, "audit --entity document --code DOC-PV-MANUAL")["audit"]
    assert [entry["action"] for entry in audit] == [
        "document.add",
        "document.approve",
        "document.add",
        "document.supersede",
        "document.approve",
    ]
    receipt_audit = ok(seeded, "audit --entity goods_receipt")["audit"]
    assert [entry["action"] for entry in receipt_audit] == ["receipt.record"]


def test_document_control_scenario(seeded: Runner) -> None:
    """Manual, drawing and certificate families across both assets."""
    add_doc(seeded, "DOC-PV-MANUAL", revision=1, review="2026-12-01")
    approve_doc(seeded, 1, effective="2025-12-01")
    add_doc(seeded, "DOC-BAT-MANUAL", revision=1, extra="--asset BAT-01", review="2026-09-15")
    approve_doc(seeded, 1, effective="2025-09-15", code="DOC-BAT-MANUAL")
    add_doc(seeded, "DOC-PV-DRAWING", revision=1, kind="drawing", review="2027-06-30")
    approve_doc(seeded, 1, effective="2026-01-15", code="DOC-PV-DRAWING")
    add_doc(
        seeded,
        "DOC-GRID-CERT",
        revision=1,
        kind="certificate",
        extra="--site SITE-01",
        review="2026-04-01",
    )
    approve_doc(seeded, 1, effective="2025-04-01", code="DOC-GRID-CERT")
    status, payload = coverage(seeded)
    assert status == 0
    covered = {row["asset"]: row["manuals"] for row in payload["coverage_report"]["covered"]}
    assert covered["PV-01"] == ["DOC-PV-MANUAL@1"]
    assert covered["BAT-01"] == ["DOC-BAT-MANUAL@1"]
    drawings = ok(seeded, "document list --kind drawing --status approved")["documents"]
    assert [row["reference"] for row in drawings] == ["DOC-PV-DRAWING@1"]
    certs = ok(seeded, "document list --site SITE-01 --kind certificate")["documents"]
    assert certs[0]["asset"] is None
    assert certs[0]["effective_on"] == "2025-04-01"
    status, payload, _ = seeded(
        "document", "review", "--as-of", "2026-04-11", "--within-days", "200"
    )
    assert status == 1
    review = payload["review_report"]  # type: ignore[index]
    assert [row["code"] for row in review["overdue"]] == ["DOC-GRID-CERT"]
    assert review["overdue"][0]["days_overdue"] == 10
    due_codes = [row["code"] for row in review["due_soon"]]
    assert due_codes == ["DOC-BAT-MANUAL"]
    assert review["approved_count"] == 4
    add_doc(
        seeded,
        "DOC-GRID-CERT",
        revision=2,
        kind="certificate",
        extra="--site SITE-01",
        review="2027-04-01",
    )
    renewed = approve_doc(seeded, 2, effective="2026-04-12", code="DOC-GRID-CERT")
    assert renewed["supersedes_code"] == "DOC-GRID-CERT@1"
    status, payload, _ = seeded("document", "review", "--as-of", "2026-04-13")
    assert status == 0
    assert payload["review_report"]["overdue_count"] == 0  # type: ignore[index]
    history = ok(seeded, "document history DOC-GRID-CERT")["document_history"]
    assert [row["status"] for row in history["revisions"]] == ["superseded", "approved"]
    assert history["approved_revision"] == 2
    site_docs = ok(seeded, "document list --site SITE-01")["documents"]
    assert len(site_docs) == 5
    asset_docs = ok(seeded, "document list --asset BAT-01")["documents"]
    assert [row["code"] for row in asset_docs] == ["DOC-BAT-MANUAL"]


def test_document_kinds_register(seeded: Runner) -> None:
    """Every document kind can be registered and listed back."""
    kinds = ["manual", "drawing", "certificate", "report", "procedure", "other"]
    for index, kind in enumerate(kinds, start=1):
        created = add_doc(
            seeded, f"DOC-KIND-{index}", kind=kind, extra="", review="2028-01-01"
        )
        assert created["kind"] == kind
        assert created["site"] is None
        assert created["asset"] is None
    listed = ok(seeded, "document list --status draft")["documents"]
    assert [row["kind"] for row in listed] == kinds
    assert ok(seeded, "document list --kind other")["count"] == 1
    assert ok(seeded, "document show DOC-KIND-4")["document"]["kind"] == "report"
