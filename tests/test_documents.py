"""Document control: revision families, approval chain, reports."""

from __future__ import annotations

from tests.conftest import Runner
from tests.test_procurement import err, ok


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
    for text, want_status, want_error in cases:
        assert err(seeded, text) == (want_status, want_error), text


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
    for text, want_status, want_error in cases:
        assert err(seeded, text) == (want_status, want_error), text
