"""Document approval chain and withdrawal.

Approving a revision is a second person's decision that atomically
supersedes the previously approved revision of the same family, so
exactly one revision is ever current. Withdrawing the approved
manual of an operating asset is refused: the asset would be left
running without controlled instructions, which is the failure this
register exists to prevent. Supersede it instead.
"""

from __future__ import annotations

from solvara import documents, entity, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import format_instant, now_utc, parse_day


def approve_document(
    store: Store,
    actor: str,
    code: str,
    *,
    revision: int | None = None,
    effective_on: str,
) -> Payload:
    effective = parse_day(effective_on, "effective_on")
    with store.transaction():
        row = documents.document_row(store, code, revision)
        if row["status"] != "draft":
            raise ConflictError(
                f"document {code}@{row['revision']} is {row['status']};"
                " only drafts can be approved",
                code="bad_transition",
            )
        entity.require_second_person(
            row["created_by"],
            actor,
            f"{actor} created {code}@{row['revision']} and cannot approve it",
        )
        if parse_day(str(row["review_due_on"])) <= effective:
            raise ValidationError(
                "review_due_on must be after effective_on", code="bad_period"
            )
        family = documents.document_rows(store, code)
        current = next((item for item in family if item["status"] == "approved"), None)
        if current is not None and int(row["revision"]) < int(current["revision"]):
            raise ConflictError(
                f"revision {row['revision']} is older than the approved"
                f" revision {current['revision']} of {code}",
                code="stale_revision",
            )
        stamp = format_instant(now_utc())
        supersedes_code = row["supersedes_code"]
        if current is not None:
            store.execute(
                "UPDATE documents SET status = 'superseded', updated_at = ? WHERE id = ?",
                (stamp, current["id"]),
            )
            store.audit(
                actor,
                "document.supersede",
                "document",
                code,
                f"{code}@{current['revision']} superseded by @{row['revision']}",
            )
            if supersedes_code is None:
                supersedes_code = f"{code}@{current['revision']}"
        store.execute(
            "UPDATE documents SET status = 'approved', approved_by = ?,"
            " effective_on = ?, supersedes_code = ?, updated_at = ? WHERE id = ?",
            (actor, effective.isoformat(), supersedes_code, stamp, row["id"]),
        )
        store.audit(
            actor, "document.approve", "document", code, f"{code}@{row['revision']}"
        )
        return documents.present_document(
            documents.document_row(store, code, int(row["revision"]))
        )


def withdraw_document(
    store: Store,
    actor: str,
    code: str,
    *,
    revision: int | None = None,
    reason: str,
) -> Payload:
    reason = validate.optional_text(reason, "reason")
    if not reason:
        raise ValidationError("withdrawing a document requires a reason", code="note_required")
    with store.transaction():
        row = documents.document_row(store, code, revision)
        if row["status"] == "withdrawn":
            raise ConflictError(
                f"document {code}@{row['revision']} is already withdrawn",
                code="already_in_status",
            )
        if row["status"] == "superseded":
            raise ConflictError(
                f"document {code}@{row['revision']} is superseded history"
                " and cannot be withdrawn",
                code="bad_transition",
            )
        if row["status"] == "approved" and row["kind"] == "manual" and row["asset_id"]:
            asset = store.fetch_one(
                "SELECT code, status FROM assets WHERE id = ?", (row["asset_id"],)
            )
            if asset is not None and asset["status"] == "operating":
                raise ConflictError(
                    f"{code}@{row['revision']} is the approved manual for"
                    f" operating asset {asset['code']}; approve a new"
                    " revision instead of withdrawing it",
                    code="document_in_use",
                )
        store.execute(
            "UPDATE documents SET status = 'withdrawn', withdraw_reason = ?,"
            " updated_at = ? WHERE id = ?",
            (reason, format_instant(now_utc()), row["id"]),
        )
        store.audit(
            actor,
            "document.withdraw",
            "document",
            code,
            f"{code}@{row['revision']}: {reason}",
        )
        return documents.present_document(
            documents.document_row(store, code, int(row["revision"]))
        )
