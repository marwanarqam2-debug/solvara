"""CLI for the guarantees-of-origin registry and carbon accounting."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import go_accounts, go_issuances, go_movements, go_statements
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_ACCOUNT_REQ, _ACCOUNT_FILTER = _cf.ref_fields("account")
_ISSUANCE_REQ, _ISSUANCE_FILTER = _cf.ref_fields("issuance")

_report_lines = _cf.report_lines(
    "{account_count} GO registry accounts ({active_count} active) "
    "as of {as_of}: {concern_count} with concerns, issued "
    "{issued_mwh} MWh, cancelled {cancelled_mwh} MWh, expired "
    "balance {expired_balance_mwh} MWh",
    (
        "accounts",
        [
            "account",
            "holder_ref",
            "scheme",
            "status",
            "issued_mwh",
            "cancelled_mwh",
            "expired_balance_mwh",
            "expiring_balance_mwh",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "goaccount",
        "GO registry account",
        "go_account",
        ["code", "holder_ref", "scheme", "status", "residual_mwh"],
        add=(
            go_accounts.add_account,
            (
                _F("code"),
                _F("--holder-ref", **REQ),
                _F("--scheme", choices=go_accounts.SCHEMES, **REQ),
                _F("--opened-on", **REQ),
                _F("--expiry-months", conv=int, **REQ),
                _F("--grid-factor-g-kwh", conv=int, **REQ),
                _F("--residual-factor-g-kwh", conv=int, **REQ),
                _F("--registry-ref", conv=_cf.or_empty),
                _NOTE,
            ),
        ),
        list_filters=(
            _F("--scheme", choices=go_accounts.SCHEMES),
            _F("--status", choices=go_accounts.ACCOUNT_STATUSES),
            _F("--holder-ref"),
        ),
        get_one=go_accounts.get_account,
        list_fn=go_accounts.list_accounts,
        status=(
            go_accounts.set_account_status,
            go_accounts.ACCOUNT_STATUSES,
            (_ON,),
        ),
        extra=(
            _cf.lines_report_command(
                "report",
                "expiry, verification and statement concerns",
                "go_account_report",
                go_statements.account_report,
                (
                    _F("--scheme", choices=go_accounts.SCHEMES),
                    _F("--as-of"),
                ),
                _report_lines,
                negative="has_go_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "goissue",
        "GO issuance",
        "go_issuance",
        ["code", "account", "site", "technology", "status", "remaining_mwh"],
        add=(
            go_issuances.add_issuance,
            (
                _F("code"),
                _ACCOUNT_REQ,
                _cf.SITE_FIELD,
                _F("--technology", choices=go_issuances.TECHNOLOGIES, **REQ),
                _F("--meter-ref", **REQ),
                _F("--vintage-start", **REQ),
                _F("--vintage-end", **REQ),
                _F("--issued-on", **REQ),
                _F("--quantity-mwh", conv=int, **REQ),
                _F("--serial-start", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _ACCOUNT_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--technology", choices=go_issuances.TECHNOLOGIES),
            _F("--status", choices=go_issuances.ISSUANCE_STATUSES),
        ),
        get_one=go_issuances.get_issuance,
        list_fn=go_issuances.list_issuances,
        status=(
            go_issuances.set_issuance_status,
            go_issuances.ISSUANCE_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "gotransfer",
        "GO transfer",
        "go_transfer",
        ["code", "issuance", "from_holder", "to_holder", "status", "quantity_mwh"],
        add=(
            go_movements.add_transfer,
            (
                _F("code"),
                _ISSUANCE_REQ,
                _F("--from-holder", **REQ),
                _F("--to-holder", **REQ),
                _F("--quantity-mwh", conv=int, **REQ),
                _F("--transferred-on", **REQ),
                _F(
                    "--price-usd-mwh",
                    kw="price_cents_mwh",
                    conv=_cf.opt(_cf.money("price"), 0),
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _ISSUANCE_FILTER,
            _F("--status", choices=go_movements.MOVEMENT_STATUSES),
            _F("--to-holder"),
        ),
        get_one=go_movements.get_transfer,
        list_fn=go_movements.list_transfers,
        status=(
            go_movements.set_transfer_status,
            go_movements.MOVEMENT_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "gocancel",
        "GO cancellation",
        "go_cancellation",
        ["code", "issuance", "beneficiary_ref", "purpose", "status", "quantity_mwh"],
        add=(
            go_movements.add_cancellation,
            (
                _F("code"),
                _ISSUANCE_REQ,
                _F("--beneficiary-ref", **REQ),
                _F("--purpose", choices=go_movements.CANCEL_PURPOSES, **REQ),
                _F("--quantity-mwh", conv=int, **REQ),
                _F("--cancelled-on", **REQ),
                _F("--reporting-year", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _ISSUANCE_FILTER,
            _F("--purpose", choices=go_movements.CANCEL_PURPOSES),
            _F("--status", choices=go_movements.MOVEMENT_STATUSES),
            _F("--beneficiary-ref"),
        ),
        get_one=go_movements.get_cancellation,
        list_fn=go_movements.list_cancellations,
        status=(
            go_movements.set_cancellation_status,
            go_movements.MOVEMENT_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "gostmt",
        "GO audit statement",
        "go_statement",
        ["code", "account", "scope", "period_start", "period_end", "status"],
        add=(
            go_statements.add_statement,
            (
                _F("code"),
                _ACCOUNT_REQ,
                _F("--period-start", **REQ),
                _F("--period-end", **REQ),
                _F("--scope", choices=go_statements.STATEMENT_SCOPES, **REQ),
                _F("--auditor-ref", conv=_cf.or_empty),
                _NOTE,
            ),
        ),
        list_filters=(
            _ACCOUNT_FILTER,
            _F("--scope", choices=go_statements.STATEMENT_SCOPES),
            _F("--status", choices=go_statements.STATEMENT_STATUSES),
        ),
        get_one=go_statements.get_statement,
        list_fn=go_statements.list_statements,
        status=(
            go_statements.set_statement_status,
            go_statements.STATEMENT_STATUSES,
            (_ON,),
        ),
    )
