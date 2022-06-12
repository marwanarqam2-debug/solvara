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

from solvara import entity, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import add_months, format_instant, now_utc, parse_day
from solvara.units import escalated_cents, escalation_bp, format_cents, require_non_negative

CONTRACT_KINDS = ("ppa", "offtake", "lease", "service")
CONTRACT_STATUSES = ("draft", "active", "suspended", "expired", "terminated")
BILLING_CYCLES = ("monthly", "quarterly", "annual")
CYCLE_MONTHS = {"monthly": 1, "quarterly": 3, "annual": 12}

_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "counterparty",
    "kind",
    "status",
    "starts_on",
    "ends_on",
    "billing_cycle",
    "payment_terms_days",
    "fixed_fee_cents",
    ("fixed_fee_usd", lambda r: format_cents(int(r["fixed_fee_cents"]))),
    "note",
)

_SELECT = (
    "SELECT contracts.*, sites.code AS site_code FROM contracts"
    " JOIN sites ON sites.id = contracts.site_id"
)


contract_row = entity.row_lookup(_SELECT, "contracts", "contract")


def _require_no_active_overlap(store: Store, row: Row) -> None:
    overlap = entity.overlapping_code(
        store,
        "contracts",
        equals={"site_id": row["site_id"], "kind": row["kind"]},
        statuses=("active", "suspended"),
        row=row,
    )
    if overlap is not None:
        raise ConflictError(
            f"contract overlaps active {row['kind']} contract {overlap}" f" at {row['site_code']}",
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
    code = validate.require_code(code)
    counterparty = validate.require_name(counterparty, "counterparty")
    kind = validate.require_choice(kind, CONTRACT_KINDS, "kind")
    billing_cycle = validate.require_choice(billing_cycle, BILLING_CYCLES, "billing_cycle")
    start = parse_day(starts_on, "starts_on")
    end = parse_day(ends_on, "ends_on")
    if end <= start:
        raise ValidationError("contract end must be after start", code="bad_period")
    if not 0 <= payment_terms_days <= 365:
        raise ValidationError(
            "payment terms must be between 0 and 365 days", code="terms_out_of_range"
        )
    require_non_negative(fixed_fee_cents, "fixed_fee")
    note = validate.optional_text(note, "note")
    now = format_instant(now_utc())
    with store.transaction():
        site = get_site_row(store, site_code)
        if site["status"] == "decommissioned":
            raise ConflictError(f"site {site_code} is decommissioned", code="site_closed")
        entity.require_unique_code(store, "contracts", code, "contract")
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
        return entity.present(contract_row(store, code), _SPEC)


def set_contract_status(store: Store, actor: str, code: str, status: str) -> Payload:
    status = validate.require_choice(status, CONTRACT_STATUSES, "status")
    with store.transaction():
        row = contract_row(store, code)

        def guard() -> None:
            if status == "active":
                _require_no_active_overlap(store, row)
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

        entity.apply_status_change(
            store,
            actor,
            table="contracts",
            label="contract",
            row=row,
            target=status,
            transitions=entity.DRAFT_LIFECYCLE,
            audit_action="contract.status",
            entity="contract",
            guard=guard,
            expires_on=str(row["ends_on"]),
        )
        return entity.present(contract_row(store, code), _SPEC)


def get_contract(store: Store, code: str) -> Payload:
    return entity.present(contract_row(store, code), _SPEC)


list_contracts = entity.lister(
    "list_contracts",
    _SELECT,
    _SPEC,
    "contracts.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "contracts.status", validate.choice_filter(CONTRACT_STATUSES, "status")),
        ("kind", "contracts.kind", validate.choice_filter(CONTRACT_KINDS, "kind")),
    ),
)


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


_PERIOD_SPEC: entity.Spec = (
    "code",
    ("contract", "contract_code"),
    "period_start",
    "period_end",
    "due_on",
    "status",
    "fixed_fee_cents",
    "settlement_cents",
    "amount_cents",
    (
        "amount_usd",
        lambda r: format_cents(int(r["amount_cents"])) if r["amount_cents"] is not None else None,
    ),
    "paid_cents",
    ("partial", lambda r: bool(r["partial"])),
    "invoiced_at",
    "invoiced_by",
    "paid_at",
)

_PERIOD_SELECT = (
    "SELECT billing_periods.*, contracts.code AS contract_code,"
    " contracts.site_id AS site_id, sites.code AS site_code"
    " FROM billing_periods"
    " JOIN contracts ON contracts.id = billing_periods.contract_id"
    " JOIN sites ON sites.id = contracts.site_id"
)


period_row = entity.row_lookup(_PERIOD_SELECT, "billing_periods", "billing period")


def present_period(row: Row) -> Payload:
    return entity.present(row, _PERIOD_SPEC)


def period_fixed_fee_cents(store: Store, contract: Row, window_start: date) -> int:
    """Fixed fee for one billing window, escalated by an active clause.

    The clause is evaluated at the window's start month. Without a
    clause, or without an index value for that month, the contract
    fee stands unescalated — generation never invents an index value.
    """
    base_cents = int(contract["fixed_fee_cents"])
    clause = store.fetch_one(
        "SELECT * FROM escalation_clauses WHERE contract_id = ?"
        " AND applies_to = 'fixed_fee' AND status = 'active' LIMIT 1",
        (contract["id"],),
    )
    if clause is None or base_cents == 0:
        return base_cents
    period = f"{window_start.year:04d}-{window_start.month:02d}"
    value = store.fetch_one(
        "SELECT value_milli FROM index_values WHERE index_id = ? AND period = ?",
        (clause["index_id"], period),
    )
    if value is None:
        return base_cents
    _raw, applied_bp, _capped, _floored = escalation_bp(
        int(value["value_milli"]),
        int(clause["base_value_milli"]),
        int(clause["cap_bp"]) if clause["cap_bp"] is not None else None,
        int(clause["floor_bp"]) if clause["floor_bp"] is not None else None,
    )
    return escalated_cents(base_cents, applied_bp)


def generate_periods(
    store: Store, actor: str, contract_code: str, *, prefix: str | None = None
) -> Payload:
    """Create missing billing periods for a contract; idempotent."""
    prefix = validate.require_code(prefix, "prefix") if prefix else None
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
            entity.require_unique_code(store, "billing_periods", period_code, "billing period")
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
                    period_fixed_fee_cents(store, contract, window_start),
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


list_periods = entity.lister(
    "list_periods",
    _PERIOD_SELECT,
    _PERIOD_SPEC,
    "billing_periods.period_start, billing_periods.code",
    (
        ("contract_code", "contracts.code", validate.optional_code),
        (
            "status",
            "billing_periods.status",
            validate.choice_filter(("open", "invoiced", "paid", "void"), "status"),
        ),
    ),
)


def get_period(store: Store, code: str) -> Payload:
    return present_period(period_row(store, code))
