"""Document approval and withdrawal depth, called directly.

``document_ops`` keeps exactly one approved revision per family:
approving a newer draft supersedes the current revision atomically,
approving an older draft is refused as stale, and the approved manual
of an operating asset cannot be withdrawn out from under it. Approval
is a second person's decision and the review date must outlive the
effective date.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from solvara import document_ops
from solvara.errors import ConflictError, NotFoundError, ValidationError
from solvara.store import Store
from tests.conftest import Runner, ok
from tests.test_documents import add_doc


def _audit_actions(run: Runner) -> list[str]:
    payload = ok(run, "audit --entity document")
    return [entry["action"] for entry in payload["audit"]]


def test_approve_first_revision(seeded: Runner, db_path: Path) -> None:
    add_doc(seeded)
    with Store(db_path) as store:
        approved = document_ops.approve_document(
            store, "doc.controller", "DOC-PV-MANUAL", revision=1, effective_on="2026-03-01"
        )
    assert approved["status"] == "approved"
    assert approved["approved_by"] == "doc.controller"
    assert approved["effective_on"] == "2026-03-01"
    assert approved["supersedes_code"] is None
    assert _audit_actions(seeded) == ["document.add", "document.approve"]


def test_approve_newer_revision_supersedes_atomically(seeded: Runner, db_path: Path) -> None:
    add_doc(seeded)
    with Store(db_path) as store:
        document_ops.approve_document(
            store, "doc.controller", "DOC-PV-MANUAL", revision=1, effective_on="2026-03-01"
        )
    add_doc(seeded, revision=2)
    with Store(db_path) as store:
        approved = document_ops.approve_document(
            store, "doc.controller", "DOC-PV-MANUAL", revision=2, effective_on="2026-04-01"
        )
    assert approved["status"] == "approved"
    assert approved["supersedes_code"] == "DOC-PV-MANUAL@1"
    first = ok(seeded, "document show DOC-PV-MANUAL --revision 1")["document"]
    assert first["status"] == "superseded"
    history = ok(seeded, "document history DOC-PV-MANUAL")["document_history"]
    assert history["approved_revision"] == 2
    actions = _audit_actions(seeded)
    assert actions.count("document.supersede") == 1
    assert actions.count("document.approve") == 2


def test_approve_older_draft_after_newer_approved_is_stale(seeded: Runner, db_path: Path) -> None:
    add_doc(seeded)
    add_doc(seeded, revision=2)
    with Store(db_path) as store:
        document_ops.approve_document(
            store, "doc.controller", "DOC-PV-MANUAL", revision=2, effective_on="2026-03-01"
        )
        with pytest.raises(ConflictError) as stale:
            document_ops.approve_document(
                store, "doc.controller", "DOC-PV-MANUAL", revision=1, effective_on="2026-04-01"
            )
    assert stale.value.code == "stale_revision"
    # Revision 1 is still a draft; the refusal changed nothing.
    first = ok(seeded, "document show DOC-PV-MANUAL --revision 1")["document"]
    assert first["status"] == "draft"


def test_approve_error_paths(seeded: Runner, db_path: Path) -> None:
    add_doc(seeded)  # created by ops.lead, review due 2027-01-01
    with Store(db_path) as store:
        with pytest.raises(ConflictError) as own:
            document_ops.approve_document(
                store, "ops.lead", "DOC-PV-MANUAL", revision=1, effective_on="2026-03-01"
            )
        assert own.value.code == "segregation_of_duties"
        with pytest.raises(ValidationError) as review:
            document_ops.approve_document(
                store, "doc.controller", "DOC-PV-MANUAL", revision=1, effective_on="2027-01-01"
            )
        assert review.value.code == "bad_period"
        with pytest.raises(NotFoundError):
            document_ops.approve_document(
                store, "doc.controller", "DOC-99", effective_on="2026-03-01"
            )
        with pytest.raises(ValidationError):
            document_ops.approve_document(
                store, "doc.controller", "DOC-PV-MANUAL", revision=1, effective_on="March"
            )
        document_ops.approve_document(
            store, "doc.controller", "DOC-PV-MANUAL", revision=1, effective_on="2026-03-01"
        )
        with pytest.raises(ConflictError) as again:
            document_ops.approve_document(
                store, "doc.controller", "DOC-PV-MANUAL", revision=1, effective_on="2026-04-01"
            )
        assert again.value.code == "bad_transition"


def test_withdraw_draft_and_non_manual(seeded: Runner, db_path: Path) -> None:
    add_doc(seeded)
    with Store(db_path) as store:
        withdrawn = document_ops.withdraw_document(
            store, "ops.lead", "DOC-PV-MANUAL", revision=1, reason="SupersededByVendorPortal"
        )
    assert withdrawn["status"] == "withdrawn"
    assert withdrawn["withdraw_reason"] == "SupersededByVendorPortal"
    assert "document.withdraw" in _audit_actions(seeded)


def test_withdraw_approved_manual_of_operating_asset_refused(seeded: Runner, db_path: Path) -> None:
    add_doc(seeded)  # manual for PV-01, which is operating
    with Store(db_path) as store:
        document_ops.approve_document(
            store, "doc.controller", "DOC-PV-MANUAL", revision=1, effective_on="2026-03-01"
        )
        with pytest.raises(ConflictError) as in_use:
            document_ops.withdraw_document(
                store, "ops.lead", "DOC-PV-MANUAL", revision=1, reason="Obsolete"
            )
    assert in_use.value.code == "document_in_use"
    shown = ok(seeded, "document show DOC-PV-MANUAL --revision 1")["document"]
    assert shown["status"] == "approved"


def test_withdraw_error_paths(seeded: Runner, db_path: Path) -> None:
    add_doc(seeded)
    add_doc(seeded, revision=2)
    with Store(db_path) as store:
        with pytest.raises(ValidationError) as no_reason:
            document_ops.withdraw_document(
                store, "ops.lead", "DOC-PV-MANUAL", revision=1, reason=""
            )
        assert no_reason.value.code == "note_required"
        with pytest.raises(NotFoundError):
            document_ops.withdraw_document(store, "ops.lead", "DOC-99", reason="Obsolete")
        document_ops.approve_document(
            store, "doc.controller", "DOC-PV-MANUAL", revision=1, effective_on="2026-03-01"
        )
        document_ops.approve_document(
            store, "doc.controller", "DOC-PV-MANUAL", revision=2, effective_on="2026-04-01"
        )
        with pytest.raises(ConflictError) as superseded:
            document_ops.withdraw_document(
                store, "ops.lead", "DOC-PV-MANUAL", revision=1, reason="Obsolete"
            )
        assert superseded.value.code == "bad_transition"
    # Revision 2 is the approved manual of an operating asset, so it
    # stays; withdraw a separate draft family twice instead.
    add_doc(seeded, code="DOC-NOTE", extra="", kind="procedure")
    with Store(db_path) as store:
        document_ops.withdraw_document(store, "ops.lead", "DOC-NOTE", revision=1, reason="Done")
        with pytest.raises(ConflictError) as twice:
            document_ops.withdraw_document(
                store, "ops.lead", "DOC-NOTE", revision=1, reason="DoneAgain"
            )
    assert twice.value.code == "already_in_status"
