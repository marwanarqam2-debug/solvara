"""Document control commands."""

from __future__ import annotations

from typing import Any

from solvara import document_ops, documents
from solvara.cli_common import CODE_ARG, NOTE_ARG, arg, command_group, entity_handler, list_handler

_COLUMNS = ["code", "revision", "kind", "title", "status", "site", "asset", "review_due_on"]
_REVISION_ARG = arg("--revision", type=int)

_add = entity_handler(
    "document",
    _COLUMNS,
    lambda a, s, actor: documents.add_document(
        s,
        actor,
        code=a.code,
        revision=a.revision,
        kind=a.kind,
        title=a.title,
        review_due_on=a.review_due_on,
        site_code=a.site,
        asset_code=a.asset,
        supersedes=a.supersedes,
        note=a.note or "",
    ),
)
_list = list_handler(
    "documents",
    _COLUMNS,
    lambda a, s: documents.list_documents(
        s, status=a.status, kind=a.kind, site_code=a.site, asset_code=a.asset
    ),
)
_show = entity_handler(
    "document", [], lambda a, s, actor: documents.get_document(s, a.code, revision=a.revision)
)
_history = entity_handler(
    "document_history", [], lambda a, s, actor: documents.document_history(s, a.code)
)


_approve = entity_handler(
    "document",
    _COLUMNS,
    lambda a, s, actor: document_ops.approve_document(
        s, actor, a.code, revision=a.revision, effective_on=a.effective_on
    ),
)
_withdraw = entity_handler(
    "document",
    _COLUMNS,
    lambda a, s, actor: document_ops.withdraw_document(
        s, actor, a.code, revision=a.revision, reason=a.reason
    ),
)


def register(sub: Any) -> None:
    command_group(
        sub,
        "document",
        "document control register",
        (
            (
                "add",
                "register a document revision as a draft",
                _add,
                (
                    CODE_ARG,
                    arg("--revision", type=int, required=True),
                    arg("--kind", required=True, choices=documents.DOCUMENT_KINDS),
                    arg("--title", required=True),
                    arg("--review-due-on", required=True),
                    arg("--site"),
                    arg("--asset"),
                    arg("--supersedes", help="earlier revision as CODE@REV"),
                    NOTE_ARG,
                ),
            ),
            (
                "list",
                "list document revisions",
                _list,
                (
                    arg("--status", choices=documents.DOCUMENT_STATUSES),
                    arg("--kind", choices=documents.DOCUMENT_KINDS),
                    arg("--site"),
                    arg("--asset"),
                ),
            ),
            ("show", "show the approved or named revision", _show, (CODE_ARG, _REVISION_ARG)),
            ("history", "show every revision of a document", _history, (CODE_ARG,)),
            (
                "approve",
                "approve a draft revision, superseding the current one",
                _approve,
                (CODE_ARG, _REVISION_ARG, arg("--effective-on", required=True)),
            ),
            (
                "withdraw",
                "withdraw a draft or approved revision with a reason",
                _withdraw,
                (CODE_ARG, _REVISION_ARG, arg("--reason", required=True)),
            ),
        ),
    )
