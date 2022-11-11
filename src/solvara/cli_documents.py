"""Document control commands."""

from __future__ import annotations

from typing import Any

from solvara import document_ops, document_reports, documents
from solvara.cli_common import (
    AS_OF_ARG,
    CODE_ARG,
    NOTE_ARG,
    WITHIN_DAYS_ARG,
    Columns,
    arg,
    command_group,
    entity_handler,
    list_handler,
    report_handler,
)

_COLUMNS: Columns = [
    "code",
    "revision",
    "kind",
    "title",
    "status",
    "site",
    "asset",
    "review_due_on",
]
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


_review = report_handler(
    "review_report",
    lambda a, s: document_reports.review_report(s, as_of=a.as_of, within_days=a.within_days),
    negative="overdue_count",
)
_coverage = report_handler(
    "coverage_report",
    lambda a, s: document_reports.coverage_report(s, as_of=a.as_of),
    negative="uncovered_count",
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
            (
                "review",
                "approved documents past or nearing review; exits 1 when overdue",
                _review,
                (AS_OF_ARG, WITHIN_DAYS_ARG),
            ),
            (
                "coverage",
                "operating assets without an approved manual; exits 1 when any",
                _coverage,
                (AS_OF_ARG,),
            ),
        ),
    )
