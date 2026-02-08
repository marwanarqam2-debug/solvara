"""Guarantee-of-origin audit statements and the account report.

A statement closes one period (annual, quarterly, audit or
disclosure) for one account: the quantities it reports are
derived from the same issuance and movement rows the register
derives from, never typed -- verified MWh issued with a vintage
ending in the period, confirmed transfers and cancellations
dated in the period, certificates that expired in the period
still holding a live balance, and the residual balance carried
forward. Avoided emissions are the cancelled quantity at the
account's grid factor; residual emissions price what remains
uncancelled at the residual-mix factor, so a statement cannot
claim the renewable attribute and hide the residual. One live
statement per account, scope and period. Issue is second-person,
needs an auditor reference for audit scope, and is dated no
earlier than the period end it closes.

The account report is one batched scan as of a date. An active
account is a concern (exit 1 through the CLI) when verified
certificates have expired holding a balance, live balance
expires within ninety days, an issuance sits unverified, a
movement sits unconfirmed, or no issued statement covers the
last twelve months while the account holds or held certificates.
Draft, suspended and closed accounts report without concerns.
"""

from __future__ import annotations

from datetime import timedelta

from solvara import entity, errors, validate
from solvara import go_accounts as accounts
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import date_or_today, day_or_today, parse_day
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
                account_id, start, end,
                account_id, start, end,
                account_id, start, end,
                account_id, start, end,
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
        int(account["issued_mwh"])
        - int(account["transferred_mwh"])
        - int(account["cancelled_mwh"])
    )
    presented["residual_mwh"] = residual
    presented["residual_co2_kg"] = residual * int(
        row["residual_factor_g_kwh"]
    )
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


def add_statement(
    store: Store,
    actor: str,
    *,
    code: str,
    account_code: str,
    period_start: str,
    period_end: str,
    scope: str,
    auditor_ref: str = "",
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    scope = validate.require_choice(scope, STATEMENT_SCOPES, "scope")
    start = parse_day(period_start, "period_start")
    end = parse_day(period_end, "period_end")
    if end < start:
        raise errors.ValidationError(
            "period_end precedes period_start", code="go_period_inverted"
        )
    if (end - start).days + 1 > STATEMENT_STALE_DAYS:
        raise errors.ValidationError(
            "statement period exceeds twelve months",
            code="go_period_too_long",
        )
    auditor_ref = validate.optional_text(auditor_ref, "auditor_ref", max_len=80)
    note = validate.optional_text(note, "note")
    with store.transaction():
        account = accounts.require_open_account(store, account_code)
        if start.isoformat() < str(account["opened_on"]):
            raise errors.ValidationError(
                f"period_start {start} precedes account opened_on"
                f" {account['opened_on']}",
                code="go_period_before_account",
            )
        clash = store.fetch_one(
            "SELECT code FROM go_statements WHERE account_id = ?"
            " AND scope = ? AND period_start = ? AND period_end = ?"
            " AND status <> 'void'",
            (account["id"], scope, start.isoformat(), end.isoformat()),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"{scope} statement {clash['code']} already covers"
                f" {start}..{end} for {account_code}",
                code="go_statement_duplicate_period",
            )
        return entity.create_row(
            store,
            actor,
            table="go_statements",
            label="GO audit statement",
            values={
                "code": code,
                "account_id": account["id"],
                "period_start": start.isoformat(),
                "period_end": end.isoformat(),
                "scope": scope,
                "auditor_ref": auditor_ref,
                "status": "draft",
                "issued_by": None,
                "issued_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="gostmt.add",
            entity="go_statement",
            detail=f"{scope} {start}..{end} for {account_code}",
            present_row=lambda s, c: get_statement(s, c),
        )


def set_statement_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, STATEMENT_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = statement_row(store, code)
        entity.check_transition(
            "GO audit statement",
            code,
            str(row["status"]),
            target,
            STATEMENT_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target == "issued":
            entity.second_person(
                row,
                "created_by",
                actor,
                "GO audit statement",
                code,
                "drafted",
                "issue it",
            )
            if row["scope"] == "audit" and not str(row["auditor_ref"]).strip():
                raise errors.ConflictError(
                    f"audit statement {code} has no auditor_ref",
                    code="go_auditor_ref_missing",
                )
            if day < str(row["period_end"]):
                raise errors.ValidationError(
                    f"issued_on {day} precedes period_end"
                    f" {row['period_end']}",
                    code="go_statement_issued_before_period_end",
                )
            extra = {"issued_by": actor, "issued_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="go_statements",
            label="GO audit statement",
            row=row,
            target=target,
            transitions=STATEMENT_TRANSITIONS,
            audit_action="gostmt.status",
            entity="go_statement",
            extra=extra,
        )
        return get_statement(store, code)


_BALANCE = (
    "(i.quantity_mwh"
    " - COALESCE((SELECT SUM(t.quantity_mwh) FROM go_transfers t"
    "     WHERE t.issuance_id = i.id AND t.status <> 'void'), 0)"
    " - COALESCE((SELECT SUM(c.quantity_mwh)"
    "     FROM go_cancellations c"
    "     WHERE c.issuance_id = i.id AND c.status <> 'void'), 0))"
)


def account_report(
    store: Store, scheme: str | None = None, as_of: str | None = None
) -> Payload:
    if scheme is not None:
        validate.require_choice(scheme, accounts.SCHEMES, "scheme")
    day = date_or_today(as_of, "as_of")
    as_of_text = day.isoformat()
    warning_before = (day + timedelta(days=EXPIRY_WARNING_DAYS)).isoformat()
    stale_before = (day - timedelta(days=STATEMENT_STALE_DAYS)).isoformat()
    rows = store.fetch_all(
        "SELECT go_accounts.code, go_accounts.holder_ref,"  # noqa: S608 - constant fragment
        " go_accounts.scheme, go_accounts.status,"
        " go_accounts.grid_factor_g_kwh,"
        " (SELECT COUNT(*) FROM go_issuances i"
        "   WHERE i.account_id = go_accounts.id"
        "   AND i.status = 'issued') AS unverified_issuances,"
        " (SELECT COALESCE(SUM(i.quantity_mwh), 0)"
        "   FROM go_issuances i"
        "   WHERE i.account_id = go_accounts.id"
        "   AND i.status = 'verified') AS issued_mwh,"
        f" (SELECT COALESCE(SUM({_BALANCE}), 0)"
        "   FROM go_issuances i"
        "   WHERE i.account_id = go_accounts.id"
        "   AND i.status = 'verified'"
        "   AND i.expires_on < ?) AS expired_balance_mwh,"
        f" (SELECT COALESCE(SUM({_BALANCE}), 0)"
        "   FROM go_issuances i"
        "   WHERE i.account_id = go_accounts.id"
        "   AND i.status = 'verified'"
        "   AND i.expires_on >= ? AND i.expires_on <= ?)"
        "   AS expiring_balance_mwh,"
        " (SELECT COUNT(*) FROM go_transfers t"
        "   JOIN go_issuances i ON i.id = t.issuance_id"
        "   WHERE i.account_id = go_accounts.id"
        "   AND t.status = 'recorded') AS unconfirmed_transfers,"
        " (SELECT COUNT(*) FROM go_cancellations c"
        "   JOIN go_issuances i ON i.id = c.issuance_id"
        "   WHERE i.account_id = go_accounts.id"
        "   AND c.status = 'recorded')"
        "   AS unconfirmed_cancellations,"
        " (SELECT COALESCE(SUM(c.quantity_mwh), 0)"
        "   FROM go_cancellations c"
        "   JOIN go_issuances i ON i.id = c.issuance_id"
        "   WHERE i.account_id = go_accounts.id"
        "   AND c.status = 'confirmed') AS cancelled_mwh,"
        " (SELECT MAX(period_end) FROM go_statements"
        "   WHERE account_id = go_accounts.id"
        "   AND status = 'issued') AS latest_statement_end"
        " FROM go_accounts"
        " WHERE (? IS NULL OR go_accounts.scheme = ?)"
        " ORDER BY go_accounts.code",
        (as_of_text, as_of_text, warning_before, scheme, scheme),
    )
    account_rows: list[Payload] = []
    for row in rows:
        active = str(row["status"]) == "active"
        latest = row["latest_statement_end"]
        stale_statement = bool(
            active
            and int(row["issued_mwh"]) > 0
            and (latest is None or str(latest) < stale_before)
        )
        concern = bool(
            active
            and (
                int(row["expired_balance_mwh"]) > 0
                or int(row["expiring_balance_mwh"]) > 0
                or int(row["unverified_issuances"]) > 0
                or int(row["unconfirmed_transfers"]) > 0
                or int(row["unconfirmed_cancellations"]) > 0
                or stale_statement
            )
        )
        account_rows.append(
            {
                "account": row["code"],
                "holder_ref": row["holder_ref"],
                "scheme": row["scheme"],
                "status": row["status"],
                "issued_mwh": int(row["issued_mwh"]),
                "cancelled_mwh": int(row["cancelled_mwh"]),
                "expired_balance_mwh": int(row["expired_balance_mwh"]),
                "expiring_balance_mwh": int(row["expiring_balance_mwh"]),
                "unverified_issuances": int(row["unverified_issuances"]),
                "unconfirmed_transfers": int(row["unconfirmed_transfers"]),
                "unconfirmed_cancellations": int(
                    row["unconfirmed_cancellations"]
                ),
                "latest_statement_end": latest,
                "avoided_co2_kg": int(row["cancelled_mwh"])
                * int(row["grid_factor_g_kwh"]),
                "stale_statement": stale_statement,
                "concern": concern,
            }
        )
    return {
        "as_of": as_of_text,
        "scheme": scheme,
        "account_count": len(account_rows),
        "active_count": entity.count_where(account_rows, "status", "active"),
        "concern_count": entity.count_flag(account_rows, "concern"),
        "issued_mwh": entity.total_of(account_rows, "issued_mwh"),
        "cancelled_mwh": entity.total_of(account_rows, "cancelled_mwh"),
        "expired_balance_mwh": entity.total_of(
            account_rows, "expired_balance_mwh"
        ),
        "has_go_concern": any(bool(r["concern"]) for r in account_rows),
        "accounts": account_rows,
    }
