"""Community benefit funds and the grants paid from them.

Split from ``community`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``community``, which
import surface.
"""

from __future__ import annotations

import re

from solvara import entity, sites
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import format_cents, require_positive
from solvara.validate import (
    choice_filter,
    optional_code,
    optional_text,
    require_code,
)

FUND_STATUSES = ("active", "paused", "closed")
GRANT_STATUSES = ("applied", "approved", "rejected", "paid")
COMMITTED_STATUSES = ("approved", "paid")

FUND_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("paused", "closed"),
    "paused": ("active", "closed"),
    "closed": (),
}
GRANT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "applied": ("approved", "rejected"),
    "approved": ("paid",),
    "rejected": (),
    "paid": (),
}

_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")

_FUND_SELECT = (
    "SELECT community_funds.*, sites.code AS site_code FROM community_funds"
    " JOIN sites ON sites.id = community_funds.site_id"
)
_FUND_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "annual_amount_cents",
    entity.cents_field("annual_amount", "annual_amount_cents"),
    "currency",
    "start_year",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
fund_row = entity.row_lookup(_FUND_SELECT, "community_funds", "community fund")


def require_year(year: int, field: str = "year") -> int:
    if not 1990 <= year <= 2100:
        raise ValidationError(f"{field} must be 1990..2100: {year}", code="bad_year")
    return year


def committed_cents(store: Store, fund_id: object, year: int) -> int:
    """Approved plus paid grant cents applied for in one year."""
    row = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(amount_cents), 0) AS total"
            " FROM community_grants WHERE fund_id = ?"
            " AND status IN ('approved','paid')"
            " AND CAST(substr(application_on, 1, 4) AS INTEGER) = ?",
            (fund_id, year),
        )
    )
    return int(row["total"])


def present_fund(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _FUND_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS grant_count,"
            " COALESCE(SUM(CASE WHEN status IN ('approved','paid')"
            "   THEN amount_cents ELSE 0 END), 0) AS committed_cents,"
            " COALESCE(SUM(CASE WHEN status = 'paid'"
            "   THEN amount_cents ELSE 0 END), 0) AS paid_cents,"
            " COALESCE(SUM(CASE WHEN status = 'applied'"
            "   THEN amount_cents ELSE 0 END), 0) AS pending_cents"
            " FROM community_grants WHERE fund_id = ?",
            (row["id"],),
        )
    )
    presented.update(
        entity.int_totals(totals, "grant_count", "committed_cents", "paid_cents", "pending_cents")
    )
    presented["committed"] = format_cents(presented["committed_cents"])
    presented["paid"] = format_cents(presented["paid_cents"])
    return presented


get_fund = entity.derived_presenter(fund_row, present_fund)


list_funds = entity.presenting_lister(
    "list_funds",
    _FUND_SELECT,
    _FUND_SPEC,
    "community_funds.code",
    (
        ("site_code", "sites.code", optional_code),
        ("status", "community_funds.status", choice_filter(FUND_STATUSES, "status")),
    ),
    get_fund,
)


def add_fund(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    annual_amount_cents: int,
    start_year: int,
    currency: str = "USD",
    note: str = "",
) -> Payload:
    code = require_code(code)
    require_positive(annual_amount_cents, "annual_amount")
    require_year(start_year, "start_year")
    note = optional_text(note, "note")
    currency = currency.strip().upper()
    if not _CURRENCY_RE.match(currency):
        raise ValidationError(
            f"currency must be a three-letter code: {currency!r}", code="bad_currency"
        )
    detail = f"{currency} {format_cents(annual_amount_cents)} /yr from {start_year} at {site_code}"
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="community_funds",
            label="community fund",
            values={
                "code": code,
                "site_id": site["id"],
                "annual_amount_cents": annual_amount_cents,
                "currency": currency,
                "start_year": start_year,
                "status": "active",
                "created_by": actor,
                "note": note,
            },
            audit_action="community.fund_add",
            entity="community_fund",
            detail=detail,
            present_row=lambda s, c: get_fund(s, c),
        )
