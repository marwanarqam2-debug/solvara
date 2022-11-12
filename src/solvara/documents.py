"""Document control register: manuals, drawings, certificates.

A document family is identified by its code; each revision is a row
unique on (code, revision). At most one revision is approved at a
time — approving a newer revision supersedes the previously
approved one in the same transaction (see document_ops.py) — so
"the current manual for this asset" is always a single answer.
Families are pinned to one kind and one site/asset scope: a code
cannot quietly migrate from one asset's manual to another's.
"""

from __future__ import annotations

from solvara import assets, entity, validate
from solvara.errors import ConflictError, NotFoundError, ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import require_positive

DOCUMENT_KINDS = ("manual", "drawing", "certificate", "report", "procedure", "other")
DOCUMENT_STATUSES = ("draft", "approved", "superseded", "withdrawn")

_SELECT = (
    "SELECT documents.*, sites.code AS site_code, assets.code AS asset_code"
    " FROM documents"
    " LEFT JOIN sites ON sites.id = documents.site_id"
    " LEFT JOIN assets ON assets.id = documents.asset_id"
)
_SPEC: entity.Spec = (
    "code",
    "revision",
    ("site", "site_code"),
    ("asset", "asset_code"),
    "kind",
    "title",
    "status",
    "created_by",
    "approved_by",
    "effective_on",
    "review_due_on",
    "supersedes_code",
    "withdraw_reason",
    "note",
)


def document_rows(store: Store, code: str) -> list[Row]:
    return store.fetch_all(
        f"{_SELECT} WHERE documents.code = ? ORDER BY documents.revision",
        (validate.require_code(code),),
    )


def document_row(store: Store, code: str, revision: int | None = None) -> Row:
    """One revision: the named one, else approved, else the highest."""
    rows = document_rows(store, code)
    if not rows:
        raise NotFoundError(f"document not found: {code}", code="document_not_found")
    if revision is not None:
        require_positive(revision, "revision")
        for row in rows:
            if int(row["revision"]) == revision:
                return row
        raise NotFoundError(
            f"document {code} has no revision {revision}", code="document_not_found"
        )
    for row in rows:
        if row["status"] == "approved":
            return row
    return rows[-1]


def present_document(row: Row) -> Payload:
    result = entity.present(row, _SPEC)
    result["reference"] = f"{row['code']}@{row['revision']}"
    return result


def _parse_supersedes(store: Store, code: str, revision: int, supersedes: str | None) -> str | None:
    if supersedes is None:
        return None
    family, sep, rev_text = supersedes.strip().partition("@")
    if not sep or validate.require_code(family, "supersedes") != code:
        raise ValidationError(
            f"supersedes must name an earlier revision of {code}, as {code}@REV",
            code="bad_supersedes",
        )
    try:
        superseded_revision = int(rev_text)
    except ValueError:
        raise ValidationError(
            f"supersedes revision is not a whole number: {supersedes!r}",
            code="bad_supersedes",
        ) from None
    if superseded_revision >= revision:
        raise ValidationError(
            "a revision can only supersede an earlier revision", code="bad_supersedes"
        )
    document_row(store, code, superseded_revision)
    return f"{code}@{superseded_revision}"


def add_document(
    store: Store,
    actor: str,
    *,
    code: str,
    revision: int,
    kind: str,
    title: str,
    review_due_on: str,
    site_code: str | None = None,
    asset_code: str | None = None,
    supersedes: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    require_positive(revision, "revision")
    kind = validate.require_choice(kind, DOCUMENT_KINDS, "kind")
    title = validate.require_name(title, "title", max_len=200)
    review_due = parse_day(review_due_on, "review_due_on")
    with store.transaction():
        site_id: int | None = None
        asset_id: int | None = None
        if asset_code is not None:
            asset = assets.get_asset_row(store, asset_code)
            asset_id = int(asset["id"])
            site_id = int(asset["site_id"])
            if site_code is not None and site_code != asset["site_code"]:
                raise ValidationError(
                    f"asset {asset_code} is at {asset['site_code']}, not {site_code}",
                    code="asset_site_mismatch",
                )
        elif site_code is not None:
            site_id = int(get_site_row(store, site_code)["id"])
        family = document_rows(store, code)
        for existing in family:
            if int(existing["revision"]) == revision:
                raise ConflictError(
                    f"document {code} revision {revision} already exists",
                    code="duplicate_revision",
                )
            if (
                existing["kind"] != kind
                or existing["site_id"] != site_id
                or existing["asset_id"] != asset_id
            ):
                raise ConflictError(
                    f"document family {code} is a {existing['kind']} for"
                    f" site {existing['site_code']} asset {existing['asset_code']};"
                    " a revision cannot change kind or scope",
                    code="document_family_mismatch",
                )
        supersedes_code = _parse_supersedes(store, code, revision, supersedes)
        entity.insert_coded_row(
            store,
            actor,
            table="documents",
            values={
                "code": code,
                "revision": revision,
                "site_id": site_id,
                "asset_id": asset_id,
                "kind": kind,
                "title": title,
                "status": "draft",
                "created_by": actor,
                "approved_by": "",
                "effective_on": None,
                "review_due_on": review_due.isoformat(),
                "supersedes_code": supersedes_code,
                "withdraw_reason": "",
                "note": validate.optional_text(note, "note"),
            },
            audit_action="document.add",
            entity="document",
            detail=f"{code}@{revision} {kind}",
        )
        return present_document(document_row(store, code, revision))


def get_document(store: Store, code: str, *, revision: int | None = None) -> Payload:
    return present_document(document_row(store, code, revision))


def document_history(store: Store, code: str) -> Payload:
    rows = document_rows(store, code)
    if not rows:
        raise NotFoundError(f"document not found: {code}", code="document_not_found")
    approved = next((row for row in rows if row["status"] == "approved"), None)
    return {
        "code": validate.require_code(code),
        "revisions": [present_document(row) for row in rows],
        "revision_count": len(rows),
        "approved_revision": int(approved["revision"]) if approved else None,
        "latest_revision": int(rows[-1]["revision"]),
    }


def list_documents(
    store: Store,
    *,
    status: str | None = None,
    kind: str | None = None,
    site_code: str | None = None,
    asset_code: str | None = None,
) -> list[Payload]:
    status = validate.optional_choice(status, DOCUMENT_STATUSES, "status")
    kind = validate.optional_choice(kind, DOCUMENT_KINDS, "kind")
    site_filter = validate.optional_code(site_code, "site")
    asset_filter = validate.optional_code(asset_code, "asset")
    rows = store.fetch_all(
        f"{_SELECT} WHERE (? IS NULL OR documents.status = ?)"
        " AND (? IS NULL OR documents.kind = ?)"
        " AND (? IS NULL OR sites.code = ?)"
        " AND (? IS NULL OR assets.code = ?)"
        " ORDER BY documents.code, documents.revision",
        (status, status, kind, kind, site_filter, site_filter, asset_filter, asset_filter),
    )
    return [present_document(row) for row in rows]
