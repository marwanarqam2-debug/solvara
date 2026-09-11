"""Guarantee-of-origin audit statements and the account report.

Split from ``go_statements`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``go_statements``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara import go_accounts as accounts
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import ratio_bp

STATEMENT_SCOPES = ("annual", "quarterly", "audit", "disclosure")
STATEMENT_STATUSES = ("draft", "issued", "void")
STATEMENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("issued", "void"),
    "issued": (),
    "void": (),
}
EXPIRY_WARNING_DAYS = 90
STATEMENT_STALE_DAYS = 366

_SELECT = (
    "SELECT go_statements.*, go_accounts.code AS account_code,"
    " go_accounts.scheme AS scheme,"
    " go_accounts.holder_ref AS holder_ref,"
    " go_accounts.grid_factor_g_kwh AS grid_factor_g_kwh,"
    " go_accounts.residual_factor_g_kwh AS residual_factor_g_kwh"
    " FROM go_statements"
    " JOIN go_accounts ON go_accounts.id = go_statements.account_id"
)
_SPEC: entity.Spec = (
    "code",
    ("account", "account_code"),
    "holder_ref",
    "scheme",
    "period_start",
    "period_end",
    "scope",
    "auditor_ref",
    "status",
    "created_by",
    "issued_by",
    "issued_on",
    *entity.SPEC_TAIL,
)
statement_row = entity.row_lookup(
    _SELECT, "go_statements", "GO audit statement", "go_statement_not_found"
)


def period_totals(store: Store, row: Row) -> Row:
    """Derived quantities for the statement's account and period."""
    account_id = row["account_id"]
    start, end = row["period_start"], row["period_end"]
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COALESCE(SUM(quantity_mwh), 0)"
            "   FROM go_issuances WHERE account_id = ?"
            "   AND status = 'verified'"
            "   AND vintage_end BETWEEN ? AND ?) AS issued_mwh,"
            " (SELECT COALESCE(SUM(t.quantity_mwh), 0)"
            "   FROM go_transfers t"
            "   JOIN go_issuances i ON i.id = t.issuance_id"
            "   WHERE i.account_id = ? AND t.status = 'confirmed'"
            "   AND t.transferred_on BETWEEN ? AND ?)"
            "   AS transferred_mwh,"
            " (SELECT COALESCE(SUM(c.quantity_mwh), 0)"
            "   FROM go_cancellations c"
            "   JOIN go_issuances i ON i.id = c.issuance_id"
            "   WHERE i.account_id = ? AND c.status = 'confirmed'"
            "   AND c.cancelled_on BETWEEN ? AND ?)"
            "   AS cancelled_mwh,"
            " (SELECT COALESCE(SUM(i.quantity_mwh"
            "     - COALESCE((SELECT SUM(t.quantity_mwh)"
            "         FROM go_transfers t"
            "         WHERE t.issuance_id = i.id"
            "         AND t.status <> 'void'), 0)"
            "     - COALESCE((SELECT SUM(c.quantity_mwh)"
            "         FROM go_cancellations c"
            "         WHERE c.issuance_id = i.id"
            "         AND c.status <> 'void'), 0)), 0)"
            "   FROM go_issuances i WHERE i.account_id = ?"
            "   AND i.status = 'verified'"
            "   AND i.expires_on BETWEEN ? AND ?) AS expired_mwh",
            (
                account_id,
                start,
                end,
                account_id,
                start,
                end,
                account_id,
                start,
                end,
                account_id,
                start,
                end,
            ),
        )
    )


def present_statement(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = period_totals(store, row)
    presented.update(
        entity.int_totals(
            totals,
            "issued_mwh",
            "transferred_mwh",
            "cancelled_mwh",
            "expired_mwh",
        )
    )
    cancelled = int(totals["cancelled_mwh"])
    issued = int(totals["issued_mwh"])
    presented["cancelled_bp"] = ratio_bp(cancelled, issued)
    presented["avoided_co2_kg"] = cancelled * int(row["grid_factor_g_kwh"])
    account = accounts.account_totals(store, row["account_id"])
    residual = (
        int(account["issued_mwh"]) - int(account["transferred_mwh"]) - int(account["cancelled_mwh"])
    )
    presented["residual_mwh"] = residual
    presented["residual_co2_kg"] = residual * int(row["residual_factor_g_kwh"])
    return presented


get_statement = entity.derived_presenter(statement_row, present_statement)
list_statements = entity.presenting_lister(
    "list_statements",
    _SELECT,
    _SPEC,
    "go_statements.period_start, go_statements.code",
    (
        ("account_code", "go_accounts.code", validate.optional_code),
        (
            "scope",
            "go_statements.scope",
            validate.choice_filter(STATEMENT_SCOPES, "scope"),
        ),
        (
            "status",
            "go_statements.status",
            validate.choice_filter(STATEMENT_STATUSES, "status"),
        ),
    ),
    get_statement,
)
