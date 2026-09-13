"""Guarantee-of-origin registry accounts: the portfolio envelope.

Split from ``go_accounts`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``go_accounts``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import ratio_bp

SCHEMES = ("eu_go", "uk_rego", "us_rec", "irec", "other")
ACCOUNT_STATUSES = ("draft", "active", "suspended", "closed")
ACCOUNT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "closed"),
    "active": ("suspended", "closed"),
    "suspended": ("active", "closed"),
    "closed": (),
}
OPEN_STATUSES = ("draft", "active", "suspended")

_SELECT = "SELECT go_accounts.* FROM go_accounts"
_SPEC: entity.Spec = (
    "code",
    "holder_ref",
    "scheme",
    "registry_ref",
    "status",
    "opened_on",
    "expiry_months",
    "grid_factor_g_kwh",
    "residual_factor_g_kwh",
    "created_by",
    "approved_by",
    "approved_on",
    "closed_by",
    "closed_on",
    *entity.SPEC_TAIL,
)
account_row = entity.row_lookup(
    _SELECT, "go_accounts", "GO registry account", "go_account_not_found"
)


def account_totals(store: Store, account_id: object) -> Row:
    """Certificate quantities derived from issuance/movement rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM go_issuances"
            "   WHERE account_id = ? AND status <> 'void')"
            "   AS issuances,"
            " (SELECT COUNT(*) FROM go_issuances"
            "   WHERE account_id = ? AND status = 'verified')"
            "   AS verified_issuances,"
            " (SELECT COUNT(*) FROM go_issuances"
            "   WHERE account_id = ? AND status = 'issued')"
            "   AS unverified_issuances,"
            " (SELECT COALESCE(SUM(quantity_mwh), 0)"
            "   FROM go_issuances WHERE account_id = ?"
            "   AND status = 'verified') AS issued_mwh,"
            " (SELECT COALESCE(SUM(t.quantity_mwh), 0)"
            "   FROM go_transfers t"
            "   JOIN go_issuances i ON i.id = t.issuance_id"
            "   WHERE i.account_id = ? AND t.status = 'confirmed')"
            "   AS transferred_mwh,"
            " (SELECT COALESCE(SUM(c.quantity_mwh), 0)"
            "   FROM go_cancellations c"
            "   JOIN go_issuances i ON i.id = c.issuance_id"
            "   WHERE i.account_id = ? AND c.status = 'confirmed')"
            "   AS cancelled_mwh,"
            " (SELECT COUNT(*) FROM go_transfers t"
            "   JOIN go_issuances i ON i.id = t.issuance_id"
            "   WHERE i.account_id = ? AND t.status = 'recorded')"
            "   AS unconfirmed_transfers,"
            " (SELECT COUNT(*) FROM go_cancellations c"
            "   JOIN go_issuances i ON i.id = c.issuance_id"
            "   WHERE i.account_id = ? AND c.status = 'recorded')"
            "   AS unconfirmed_cancellations,"
            " (SELECT COUNT(*) FROM go_statements"
            "   WHERE account_id = ? AND status = 'issued')"
            "   AS issued_statements",
            (account_id,) * 9,
        )
    )


def present_account(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = account_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "issuances",
            "verified_issuances",
            "unverified_issuances",
            "issued_mwh",
            "transferred_mwh",
            "cancelled_mwh",
            "unconfirmed_transfers",
            "unconfirmed_cancellations",
            "issued_statements",
        )
    )
    issued = int(totals["issued_mwh"])
    cancelled = int(totals["cancelled_mwh"])
    transferred = int(totals["transferred_mwh"])
    presented["residual_mwh"] = issued - transferred - cancelled
    presented["cancelled_bp"] = ratio_bp(cancelled, issued)
    presented["transferred_bp"] = ratio_bp(transferred, issued)
    # 1 MWh at F g/kWh is F kg CO2e, so MWh * factor is kilograms.
    presented["avoided_co2_kg"] = cancelled * int(row["grid_factor_g_kwh"])
    presented["residual_co2_kg"] = presented["residual_mwh"] * int(row["residual_factor_g_kwh"])
    return presented


get_account = entity.derived_presenter(account_row, present_account)
list_accounts = entity.presenting_lister(
    "list_accounts",
    _SELECT,
    _SPEC,
    "go_accounts.opened_on, go_accounts.code",
    (
        ("scheme", "go_accounts.scheme", validate.choice_filter(SCHEMES, "scheme")),
        (
            "status",
            "go_accounts.status",
            validate.choice_filter(ACCOUNT_STATUSES, "status"),
        ),
        ("holder_ref", "go_accounts.holder_ref", validate.name_filter("holder_ref")),
    ),
    get_account,
)


def require_open_account(store: Store, code: str) -> Row:
    """Account row for a child record; closed accounts take none."""
    row = account_row(store, code)
    if row["status"] not in OPEN_STATUSES:
        raise errors.ConflictError(
            f"GO registry account {code} is {row['status']}",
            code="go_account_closed",
        )
    return row
