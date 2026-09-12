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

from __future__ import annotations  # noqa: I001

from collections.abc import Callable

from solvara import entity
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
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

from solvara.community_records import (
    FUND_STATUSES as FUND_STATUSES,
    GRANT_STATUSES as GRANT_STATUSES,
    COMMITTED_STATUSES as COMMITTED_STATUSES,
    FUND_TRANSITIONS as FUND_TRANSITIONS,
    GRANT_TRANSITIONS as GRANT_TRANSITIONS,
    _CURRENCY_RE as _CURRENCY_RE,
    _FUND_SELECT as _FUND_SELECT,
    _FUND_SPEC as _FUND_SPEC,
    fund_row as fund_row,
    require_year as require_year,
    committed_cents as committed_cents,
    present_fund as present_fund,
    get_fund as get_fund,
    list_funds as list_funds,
    add_fund as add_fund,
)


def _set_fund_status_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(_row: Row) -> None:
        if target == "closed":
            open_grants = [
                grant["code"]
                for grant in list_grants(store, fund_code=code)
                if grant["status"] in ("applied", "approved")
            ]
            if open_grants:
                raise ConflictError(
                    f"community fund {code} still has open grant"
                    f" {open_grants[0]}; decide and pay it before closing",
                    code="fund_grants_open",
                )

    return guard


set_fund_status = entity.status_setter(
    FUND_STATUSES,
    table="community_funds",
    label="community fund",
    lookup=fund_row,
    transitions=FUND_TRANSITIONS,
    audit_action="community.fund_status",
    entity="community_fund",
    get_one=get_fund,
    guard_factory=_set_fund_status_guard,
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


def present_grant(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _GRANT_SPEC)
    presented["application_year"] = int(str(row["application_on"])[:4])
    presented["share_of_annual_bp"] = ratio_bp(
        int(row["amount_cents"]), int(row["fund_annual_cents"])
    )
    return presented


get_grant = entity.derived_presenter(grant_row, present_grant)


list_grants = entity.presenting_lister(
    "list_grants",
    _GRANT_SELECT,
    _GRANT_SPEC,
    "community_grants.application_on, community_grants.code",
    (
        ("fund_code", "community_funds.code", optional_code),
        ("site_code", "sites.code", optional_code),
        ("status", "community_grants.status", choice_filter(GRANT_STATUSES, "status")),
        (
            "beneficiary",
            "community_grants.beneficiary",
            name_filter("beneficiary", max_len=120),
        ),
    ),
    get_grant,
)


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
    day = day_or_today(on, "decided_on")
    with store.transaction():
        row = grant_row(store, code)
        entity.check_transition(
            "community grant", code, str(row["status"]), target, GRANT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target in ("approved", "rejected"):
            entity.second_person(
                row, "created_by", actor, "community grant", code, "applied for", "decide it"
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
