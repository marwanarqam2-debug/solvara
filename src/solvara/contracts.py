"""Contracts and billing-cycle period generation.

A contract binds one site to a counterparty (power purchase, offtake,
lease or service) over a date range with a billing cycle, payment
terms and an optional fixed fee per period. Billing periods are
generated from the contract start, anchored on its day of month, and
generation is idempotent: re-running it creates only missing periods.
Invoicing and payment live in ``billing.py``.
"""

from __future__ import annotations

from datetime import date, timedelta

from solvara.entity import (
    Spec,
    check_transition,
    present,
    present_all,
    require_row,
    require_unique_code,
)
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import add_months, format_instant, now_utc, parse_day
from solvara.units import format_cents, require_non_negative
from solvara.validate import optional_text, require_choice, require_code, require_name

CONTRACT_KINDS = ("ppa", "offtake", "lease", "service")
CONTRACT_STATUSES = ("draft", "active", "suspended", "expired", "terminated")
BILLING_CYCLES = ("monthly", "quarterly", "annual")
CYCLE_MONTHS = {"monthly": 1, "quarterly": 3, "annual": 12}
TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "terminated"),
    "active": ("suspended", "expired", "terminated"),
    "suspended": ("active", "terminated"),
    "expired": (),
    "terminated": (),
}

_SPEC: Spec = (
    ("code", "code"),
    ("site", "site_code"),
    ("counterparty", "counterparty"),
    ("kind", "kind"),
    ("status", "status"),
    ("starts_on", "starts_on"),
    ("ends_on", "ends_on"),
    ("billing_cycle", "billing_cycle"),
    ("payment_terms_days", "payment_terms_days"),
    ("fixed_fee_cents", "fixed_fee_cents"),
    ("fixed_fee_usd", lambda r: format_cents(int(r["fixed_fee_cents"]))),
    ("note", "note"),
)

_SELECT = (
    "SELECT contracts.*, sites.code AS site_code FROM contracts"
    " JOIN sites ON sites.id = contracts.site_id"
)


def contract_row(store: Store, code: str) -> Row:
    row = store.fetch_one(f"{_SELECT} WHERE contracts.code = ?", (require_code(code),))
    return require_row(row, "contract", code)


def _require_no_active_overlap(store: Store, row: Row) -> None:
    overlap = store.fetch_one(
        "SELECT code FROM contracts WHERE site_id = ? AND kind = ? AND id != ?"
        " AND status IN ('active', 'suspended')"
        " AND starts_on < ? AND ? < ends_on LIMIT 1",
        (row["site_id"], row["kind"], row["id"], row["ends_on"], row["starts_on"]),
    )
    if overlap is not None:
        raise ConflictError(
            f"contract overlaps active {row['kind']} contract {overlap['code']}"
            f" at {row['site_code']}",
            code="contract_overlap",
        )


def add_contract(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    counterparty: str,
    kind: str,
    starts_on: str,
    ends_on: str,
    billing_cycle: str = "monthly",
    payment_terms_days: int = 30,
    fixed_fee_cents: int = 0,
    note: str = "",
) -> Payload:
    code = require_code(code)
    counterparty = require_name(counterparty, "counterparty")
    kind = require_choice(kind, CONTRACT_KINDS, "kind")
    billing_cycle = require_choice(billing_cycle, BILLING_CYCLES, "billing_cycle")
    start = parse_day(starts_on, "starts_on")
    end = parse_day(ends_on, "ends_on")
    if end <= start:
        raise ValidationError("contract end must be after start", code="bad_period")
    if not 0 <= payment_terms_days <= 365:
        raise ValidationError(
            "payment terms must be between 0 and 365 days", code="terms_out_of_range"
        )
    require_non_negative(fixed_fee_cents, "fixed_fee")
    note = optional_text(note, "note")
    now = format_instant(now_utc())
    with store.transaction():
        site = get_site_row(store, site_code)
        if site["status"] == "decommissioned":
            raise ConflictError(f"site {site_code} is decommissioned", code="site_closed")
        require_unique_code(store, "contracts", code, "contract")
        store.execute(
            "INSERT INTO contracts(code, site_id, counterparty, kind, status,"
            " starts_on, ends_on, billing_cycle, payment_terms_days,"
            " fixed_fee_cents, note, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, 'draft', ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                site["id"],
                counterparty,
                kind,
                start.isoformat(),
                end.isoformat(),
                billing_cycle,
                payment_terms_days,
                fixed_fee_cents,
                note,
                now,
                now,
            ),
        )
        store.audit(actor, "contract.add", "contract", code, f"{kind} {counterparty}")
        return present(contract_row(store, code), _SPEC)


def set_contract_status(store: Store, actor: str, code: str, status: str) -> Payload:
    status = require_choice(status, CONTRACT_STATUSES, "status")
    with store.transaction():
        row = contract_row(store, code)
        current = str(row["status"])
        check_transition("contract", code, current, status, TRANSITIONS)
        if status == "active":
            _require_no_active_overlap(store, row)
        if status == "expired" and parse_day(str(row["ends_on"])) > now_utc().date():
            raise ConflictError(
                f"contract {code} runs until {row['ends_on']} and cannot expire yet",
                code="contract_not_ended",
            )
        if status == "terminated":
            unpaid = store.fetch_one(
                "SELECT code FROM billing_periods WHERE contract_id = ?"
                " AND status = 'invoiced' LIMIT 1",
                (row["id"],),
            )
            if unpaid is not None:
                raise ConflictError(
                    f"contract {code} has unpaid invoiced period {unpaid['code']}",
                    code="unpaid_billing_period",
                )
        store.execute(
            "UPDATE contracts SET status = ?, updated_at = ? WHERE id = ?",
            (status, format_instant(now_utc()), row["id"]),
        )
        store.audit(actor, "contract.status", "contract", str(row["code"]), f"{current}->{status}")
        return present(contract_row(store, code), _SPEC)


def get_contract(store: Store, code: str) -> Payload:
    return present(contract_row(store, code), _SPEC)


def list_contracts(
    store: Store,
    *,
    site_code: str | None = None,
    status: str | None = None,
    kind: str | None = None,
) -> list[Payload]:
    site_code = require_code(site_code) if site_code is not None else None
    status = require_choice(status, CONTRACT_STATUSES, "status") if status is not None else None
    kind = require_choice(kind, CONTRACT_KINDS, "kind") if kind is not None else None
    rows = store.fetch_all(
        _SELECT + " WHERE (? IS NULL OR sites.code = ?)"
        " AND (? IS NULL OR contracts.status = ?)"
        " AND (? IS NULL OR contracts.kind = ?)"
        " ORDER BY contracts.code",
        (site_code, site_code, status, status, kind, kind),
    )
    return present_all(rows, _SPEC)


def period_windows(start: date, end: date, cycle: str) -> list[tuple[date, date]]:
    """Billing windows from ``start`` to ``end``, last one truncated."""
    months = CYCLE_MONTHS[cycle]
    windows: list[tuple[date, date]] = []
    index = 0
    while True:
        window_start = add_months(start, index * months)
        if window_start >= end:
            return windows
        windows.append((window_start, min(add_months(start, (index + 1) * months), end)))
        index += 1


_PERIOD_SPEC: Spec = (
    ("code", "code"),
    ("contract", "contract_code"),
    ("period_start", "period_start"),
    ("period_end", "period_end"),
    ("due_on", "due_on"),
    ("status", "status"),
    ("fixed_fee_cents", "fixed_fee_cents"),
    ("settlement_cents", "settlement_cents"),
    ("amount_cents", "amount_cents"),
    (
        "amount_usd",
        lambda r: format_cents(int(r["amount_cents"])) if r["amount_cents"] is not None else None,
    ),
    ("paid_cents", "paid_cents"),
    ("partial", lambda r: bool(r["partial"])),
    ("invoiced_at", "invoiced_at"),
    ("invoiced_by", "invoiced_by"),
    ("paid_at", "paid_at"),
)

_PERIOD_SELECT = (
    "SELECT billing_periods.*, contracts.code AS contract_code,"
    " contracts.site_id AS site_id, sites.code AS site_code"
    " FROM billing_periods"
    " JOIN contracts ON contracts.id = billing_periods.contract_id"
    " JOIN sites ON sites.id = contracts.site_id"
)


def period_row(store: Store, code: str) -> Row:
    row = store.fetch_one(f"{_PERIOD_SELECT} WHERE billing_periods.code = ?", (require_code(code),))
    return require_row(row, "billing period", code, "billing_period_not_found")


def present_period(row: Row) -> Payload:
    return present(row, _PERIOD_SPEC)


def generate_periods(
    store: Store, actor: str, contract_code: str, *, prefix: str | None = None
) -> Payload:
    """Create missing billing periods for a contract; idempotent."""
    prefix = require_code(prefix, "prefix") if prefix else None
    now = format_instant(now_utc())
    with store.transaction():
        contract = contract_row(store, contract_code)
        if contract["status"] in ("expired", "terminated"):
            raise ConflictError(
                f"contract {contract_code} is {contract['status']}; no new billing periods",
                code="contract_closed",
            )
        code_prefix = prefix or str(contract["code"])
        windows = period_windows(
            parse_day(str(contract["starts_on"])),
            parse_day(str(contract["ends_on"])),
            str(contract["billing_cycle"]),
        )
        created: list[str] = []
        existing = 0
        for window_start, window_end in windows:
            found = store.fetch_one(
                "SELECT code FROM billing_periods WHERE contract_id = ? AND period_start = ?",
                (contract["id"], window_start.isoformat()),
            )
            if found is not None:
                existing += 1
                continue
            period_code = f"{code_prefix}-{window_start:%y%m%d}"
            if len(period_code) > 32:
                raise ValidationError(
                    f"generated period code {period_code} exceeds 32 characters;"
                    " supply a shorter --prefix",
                    code="bad_code",
                )
            require_unique_code(store, "billing_periods", period_code, "billing period")
            due = window_end + timedelta(days=int(contract["payment_terms_days"]))
            store.execute(
                "INSERT INTO billing_periods(code, contract_id, period_start,"
                " period_end, due_on, status, fixed_fee_cents, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, 'open', ?, ?, ?)",
                (
                    period_code,
                    contract["id"],
                    window_start.isoformat(),
                    window_end.isoformat(),
                    due.isoformat(),
                    int(contract["fixed_fee_cents"]),
                    now,
                    now,
                ),
            )
            created.append(period_code)
        if created:
            store.audit(
                actor,
                "billing.generate",
                "contract",
                str(contract["code"]),
                f"{len(created)} periods",
            )
        return {
            "contract": contract["code"],
            "created": created,
            "created_count": len(created),
            "existing_count": existing,
            "periods": list_periods(store, contract_code=str(contract["code"])),
        }


def list_periods(
    store: Store, *, contract_code: str | None = None, status: str | None = None
) -> list[Payload]:
    contract_code = require_code(contract_code) if contract_code is not None else None
    status = (
        require_choice(status, ("open", "invoiced", "paid", "void"), "status")
        if status is not None
        else None
    )
    rows = store.fetch_all(
        _PERIOD_SELECT + " WHERE (? IS NULL OR contracts.code = ?)"
        " AND (? IS NULL OR billing_periods.status = ?)"
        " ORDER BY billing_periods.period_start, billing_periods.code",
        (contract_code, contract_code, status, status),
    )
    return present_all(rows, _PERIOD_SPEC)


def get_period(store: Store, code: str) -> Payload:
    return present_period(period_row(store, code))
