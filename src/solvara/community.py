"""Community benefit funds and the grants paid from them.

A fund is a site's standing community-benefit commitment: an exact
annual amount in a named currency, running from a start year, which
may be paused or finally closed. Grants are applications against one
fund for one beneficiary and purpose. A grant is applied for,
approved or rejected by a second person, and then paid; approval is
the moment money is committed, so the cap is enforced there —
approved plus paid grants whose application falls in a year may
never exceed that fund's annual amount for the year. Payment of an
already-approved grant therefore never double-counts, and a paused
or closed fund takes no new applications, approvals or payments.
"""

from __future__ import annotations

import re

from solvara import entity, sites
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import format_cents, ratio_bp, require_positive
from solvara.validate import (
    choice_filter,
    name_filter,
    optional_code,
    optional_text,
    require_choice,
    require_code,
    require_name,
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
    for key in ("grant_count", "committed_cents", "paid_cents", "pending_cents"):
        presented[key] = int(totals[key])
    presented["committed"] = format_cents(presented["committed_cents"])
    presented["paid"] = format_cents(presented["paid_cents"])
    return presented


def get_fund(store: Store, code: str) -> Payload:
    return present_fund(store, fund_row(store, code))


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
    currency = currency.strip().upper()
    if not _CURRENCY_RE.match(currency):
        raise ValidationError(
            f"currency must be a three-letter code: {currency!r}", code="bad_currency"
        )
    note = optional_text(note, "note")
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
            detail=(
                f"{currency} {format_cents(annual_amount_cents)} a year"
                f" from {start_year} at {site_code}"
            ),
            present_row=lambda s, c: get_fund(s, c),
        )


def set_fund_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = require_choice(status, FUND_STATUSES, "status")

    def guard(row: Row) -> None:
        if target != "closed":
            return
        open_grant = store.fetch_one(
            "SELECT code FROM community_grants WHERE fund_id = ?"
            " AND status IN ('applied','approved') ORDER BY code LIMIT 1",
            (row["id"],),
        )
        if open_grant is not None:
            raise ConflictError(
                f"community fund {code} still has open grant"
                f" {open_grant['code']}; decide and pay it before closing",
                code="fund_grants_open",
            )

    return entity.lifecycle_status(
        store,
        actor,
        table="community_funds",
        label="community fund",
        lookup=fund_row,
        code=code,
        target=target,
        transitions=FUND_TRANSITIONS,
        audit_action="community.fund_status",
        entity="community_fund",
        present_row=lambda s, c, _row: get_fund(s, c),
        guard=guard,
    )


_GRANT_SELECT = (
    "SELECT community_grants.*, community_funds.code AS fund_code,"
    " community_funds.currency AS currency,"
    " community_funds.annual_amount_cents AS fund_annual_cents,"
    " community_funds.status AS fund_status,"
    " community_funds.start_year AS fund_start_year,"
    " sites.code AS site_code FROM community_grants"
    " JOIN community_funds ON community_funds.id = community_grants.fund_id"
    " JOIN sites ON sites.id = community_funds.site_id"
)
_GRANT_SPEC: entity.Spec = (
    "code",
    ("fund", "fund_code"),
    ("site", "site_code"),
    "beneficiary",
    "purpose",
    "amount_cents",
    entity.cents_field("amount", "amount_cents"),
    "currency",
    "application_on",
    "status",
    "created_by",
    "decided_by",
    "decided_on",
    "paid_by",
    "paid_on",
    *entity.SPEC_TAIL,
)
grant_row = entity.row_lookup(_GRANT_SELECT, "community_grants", "community grant")


def present_grant(row: Row) -> Payload:
    presented = entity.present(row, _GRANT_SPEC)
    presented["application_year"] = int(str(row["application_on"])[:4])
    presented["share_of_annual_bp"] = ratio_bp(
        int(row["amount_cents"]), int(row["fund_annual_cents"])
    )
    return presented


def get_grant(store: Store, code: str) -> Payload:
    return present_grant(grant_row(store, code))


def list_grants(
    store: Store,
    *,
    fund_code: str | None = None,
    site_code: str | None = None,
    status: str | None = None,
    beneficiary: str | None = None,
) -> list[Payload]:
    rows = entity.list_filtered(
        store,
        _GRANT_SELECT,
        _GRANT_SPEC,
        "community_grants.application_on, community_grants.code",
        (
            ("community_funds.code", optional_code(fund_code)),
            ("sites.code", optional_code(site_code)),
            (
                "community_grants.status",
                choice_filter(GRANT_STATUSES, "status")(status),
            ),
            (
                "community_grants.beneficiary",
                name_filter("beneficiary", max_len=120)(beneficiary),
            ),
        ),
    )
    return [get_grant(store, str(row["code"])) for row in rows]


def _require_active_fund(row: Row, code: str, action: str) -> None:
    if row["status"] != "active":
        raise ConflictError(
            f"community fund {code} is {row['status']}; it cannot {action}",
            code="fund_not_active",
        )


def add_grant(
    store: Store,
    actor: str,
    *,
    code: str,
    fund_code: str,
    beneficiary: str,
    purpose: str,
    amount_cents: int,
    application_on: str,
    note: str = "",
) -> Payload:
    code = require_code(code)
    beneficiary = require_name(beneficiary, "beneficiary", max_len=120)
    purpose = require_name(purpose, "purpose", max_len=300)
    require_positive(amount_cents, "amount")
    applied = parse_day(application_on, "application_on")
    note = optional_text(note, "note")
    with store.transaction():
        fund = fund_row(store, fund_code)
        _require_active_fund(fund, fund_code, "take applications")
        if applied.year < int(fund["start_year"]):
            raise ValidationError(
                f"application_on {applied} precedes fund {fund_code}"
                f" start year {fund['start_year']}",
                code="application_before_fund",
            )
        if amount_cents > int(fund["annual_amount_cents"]):
            raise ValidationError(
                f"grant amount {format_cents(amount_cents)} exceeds the"
                f" whole annual fund {format_cents(int(fund['annual_amount_cents']))}",
                code="grant_above_annual",
            )
        return entity.create_row(
            store,
            actor,
            table="community_grants",
            label="community grant",
            values={
                "code": code,
                "fund_id": fund["id"],
                "beneficiary": beneficiary,
                "purpose": purpose,
                "amount_cents": amount_cents,
                "application_on": applied.isoformat(),
                "status": "applied",
                "created_by": actor,
                "note": note,
            },
            audit_action="community.grant_add",
            entity="community_grant",
            detail=(
                f"{format_cents(amount_cents)} to {beneficiary}" f" from {fund_code} for {purpose}"
            ),
            present_row=lambda s, c: get_grant(s, c),
        )


def set_grant_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """applied -> approved/rejected (second person) -> paid.

    Approval enforces the annual cap for the application year and
    needs an active fund; payment likewise, but never re-checks the
    cap because the money was committed at approval.
    """
    target = require_choice(status, GRANT_STATUSES, "status")
    day = parse_day(on, "decided_on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = grant_row(store, code)
        entity.check_transition(
            "community grant", code, str(row["status"]), target, GRANT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target in ("approved", "rejected"):
            entity.require_second_person(
                row["created_by"],
                actor,
                f"community grant {code} was applied for by {actor};"
                " a second person must decide it",
            )
            if day < str(row["application_on"]):
                raise ValidationError(
                    f"decided_on {day} precedes application {row['application_on']}",
                    code="decided_before_application",
                )
            extra = {"decided_by": actor, "decided_on": day}
        if target == "approved":
            fund = fund_row(store, str(row["fund_code"]))
            _require_active_fund(fund, str(row["fund_code"]), "approve grants")
            year = int(str(row["application_on"])[:4])
            committed = committed_cents(store, row["fund_id"], year)
            if committed + int(row["amount_cents"]) > int(fund["annual_amount_cents"]):
                raise ConflictError(
                    f"approving grant {code} would commit"
                    f" {format_cents(committed + int(row['amount_cents']))}"
                    f" in {year} against an annual fund of"
                    f" {format_cents(int(fund['annual_amount_cents']))}",
                    code="fund_annual_cap",
                )
        if target == "paid":
            fund = fund_row(store, str(row["fund_code"]))
            _require_active_fund(fund, str(row["fund_code"]), "pay grants")
            if day < str(row["decided_on"]):
                raise ValidationError(
                    f"paid_on {day} precedes decision {row['decided_on']}",
                    code="paid_before_decision",
                )
            extra = {"paid_by": actor, "paid_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="community_grants",
            label="community grant",
            row=row,
            target=target,
            transitions=GRANT_TRANSITIONS,
            audit_action="community.grant_status",
            entity="community_grant",
            extra=extra,
        )
        return get_grant(store, code)
