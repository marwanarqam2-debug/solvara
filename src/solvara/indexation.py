"""Price indices and contract escalation clauses.

A PPA price or fixed fee that never moves is a fiction over a
twenty-year contract: escalation clauses tie it to a published
index. An index is a named series of monthly values (stored as
integer milli-units, parsed exactly); a clause binds one contract to
one index from a base period, with optional cap and floor on the
total movement in basis points. Evaluating a clause for a period
gives the exact multiplier and the escalated fixed fee or tariff
price, with cap/floor applied to the movement, never silently: the
report states the raw movement, the applied movement, and whether
the cap or floor bound.
"""

from __future__ import annotations

import re
from datetime import date

from solvara import entity, validate
from solvara.contracts import contract_row
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import add_months, format_instant, now_utc, parse_day
from solvara.units import (
    escalated_cents,
    escalation_bp,
    format_cents,
    format_milliunits,
    half_up_div,
    ratio_bp,
)

_PERIOD_RE = re.compile(r"^(\d{4})-(\d{2})$")
APPLIES_TO = ("fixed_fee", "tariff_price")
CLAUSE_STATUSES = ("active", "ended")


def parse_period(text: str, field: str = "period") -> str:
    """Validate a YYYY-MM index period; returns it normalised."""
    match = _PERIOD_RE.match(text.strip())
    if match is None or not 1 <= int(match.group(2)) <= 12:
        raise ValidationError(f"{field} must be YYYY-MM: {text!r}", code="bad_period")
    return f"{match.group(1)}-{match.group(2)}"


def period_of(day: date) -> str:
    return f"{day.year:04d}-{day.month:02d}"


def add_periods(period: str, months: int) -> str:
    year, month = (int(part) for part in parse_period(period).split("-"))
    return period_of(add_months(date(year, month, 1), months))


_INDEX_SELECT = "SELECT * FROM price_indices"
_INDEX_SPEC: entity.Spec = ("code", "name", "publisher")
index_row = entity.row_lookup(_INDEX_SELECT, "price_indices", "price index")


def add_index(store: Store, actor: str, *, code: str, name: str, publisher: str = "") -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    publisher = validate.optional_text(publisher, "publisher", max_len=120)
    with store.transaction():
        entity.require_unique_code(store, "price_indices", code, "price index")
        store.execute(
            "INSERT INTO price_indices(code, name, publisher, created_at)" " VALUES (?, ?, ?, ?)",
            (code, name, publisher, format_instant(now_utc())),
        )
        store.audit(actor, "index.add", "price_index", code, name)
        return entity.present(index_row(store, code), _INDEX_SPEC)


def list_indices(store: Store) -> list[Payload]:
    rows = store.fetch_all(
        "SELECT price_indices.*, COUNT(index_values.id) AS values_count,"
        " MIN(index_values.period) AS first_period,"
        " MAX(index_values.period) AS last_period FROM price_indices"
        " LEFT JOIN index_values ON index_values.index_id = price_indices.id"
        " GROUP BY price_indices.id ORDER BY price_indices.code"
    )
    return [
        {
            **entity.present(row, _INDEX_SPEC),
            "values": int(row["values_count"]),
            "first_period": row["first_period"],
            "last_period": row["last_period"],
        }
        for row in rows
    ]


def record_value(
    store: Store, actor: str, *, index_code: str, period: str, value_milli: int
) -> Payload:
    """Record one monthly index value; revisions are refused.

    A published index value is a fact other calculations already
    relied on, so correcting one means a new index series, not a
    silent rewrite of history.
    """
    period = parse_period(period)
    if value_milli <= 0:
        raise ValidationError("index value must be positive", code="non_positive_value")
    with store.transaction():
        index = index_row(store, index_code)
        existing = store.fetch_one(
            "SELECT id FROM index_values WHERE index_id = ? AND period = ?",
            (index["id"], period),
        )
        if existing is not None:
            raise ConflictError(
                f"index {index_code} already has a value for {period}",
                code="duplicate_index_value",
            )
        store.execute(
            "INSERT INTO index_values(index_id, period, value_milli, created_at)"
            " VALUES (?, ?, ?, ?)",
            (index["id"], period, value_milli, format_instant(now_utc())),
        )
        store.audit(actor, "index.value_add", "price_index", str(index["code"]), period)
        return {
            "index": index["code"],
            "period": period,
            "value_milli": value_milli,
            "value": format_milliunits(value_milli),
        }


def list_values(store: Store, index_code: str) -> list[Payload]:
    index = index_row(store, index_code)
    rows = store.fetch_all(
        "SELECT period, value_milli FROM index_values WHERE index_id = ?" " ORDER BY period",
        (index["id"],),
    )
    previous: int | None = None
    values: list[Payload] = []
    for row in rows:
        value = int(row["value_milli"])
        values.append(
            {
                "index": index["code"],
                "period": row["period"],
                "value_milli": value,
                "value": format_milliunits(value),
                "change_bp": (
                    ratio_bp(value - previous, previous) if previous is not None else None
                ),
            }
        )
        previous = value
    return values


def value_at(store: Store, index_id: int, period: str) -> int | None:
    row = store.fetch_one(
        "SELECT value_milli FROM index_values WHERE index_id = ? AND period = ?",
        (index_id, period),
    )
    return int(row["value_milli"]) if row is not None else None


_CLAUSE_SELECT = (
    "SELECT escalation_clauses.*, contracts.code AS contract_code,"
    " contracts.fixed_fee_cents AS contract_fixed_fee_cents,"
    " price_indices.code AS index_code FROM escalation_clauses"
    " JOIN contracts ON contracts.id = escalation_clauses.contract_id"
    " JOIN price_indices ON price_indices.id = escalation_clauses.index_id"
)
_CLAUSE_SPEC: entity.Spec = (
    "code",
    ("contract", "contract_code"),
    ("index", "index_code"),
    "base_period",
    "base_value_milli",
    "cap_bp",
    "floor_bp",
    "applies_to",
    "status",
)
clause_row = entity.row_lookup(_CLAUSE_SELECT, "escalation_clauses", "escalation clause")


def add_clause(
    store: Store,
    actor: str,
    *,
    code: str,
    contract_code: str,
    index_code: str,
    base_period: str,
    applies_to: str = "fixed_fee",
    cap_bp: int | None = None,
    floor_bp: int | None = None,
) -> Payload:
    """Bind a contract to an index from a base period with a value."""
    code = validate.require_code(code)
    base_period = parse_period(base_period, "base_period")
    applies_to = validate.require_choice(applies_to, APPLIES_TO, "applies_to")
    if cap_bp is not None and cap_bp < 0:
        raise ValidationError("cap must not be negative", code="bad_cap")
    if floor_bp is not None and floor_bp > 0:
        raise ValidationError("floor must not be positive", code="bad_floor")
    if cap_bp is not None and floor_bp is not None and floor_bp > cap_bp:
        raise ValidationError("floor must not exceed cap", code="bad_cap")
    stamp = format_instant(now_utc())
    with store.transaction():
        contract = contract_row(store, contract_code)
        if contract["status"] in ("expired", "terminated"):
            raise ConflictError(
                f"contract {contract_code} is {contract['status']}",
                code="contract_closed",
            )
        index = index_row(store, index_code)
        base_value = value_at(store, int(index["id"]), base_period)
        if base_value is None:
            raise ValidationError(
                f"index {index_code} has no value for base period {base_period}",
                code="index_value_missing",
            )
        duplicate = store.fetch_one(
            "SELECT code FROM escalation_clauses WHERE contract_id = ?"
            " AND applies_to = ? AND status = 'active' LIMIT 1",
            (contract["id"], applies_to),
        )
        if duplicate is not None:
            raise ConflictError(
                f"contract {contract_code} already has active {applies_to}"
                f" clause {duplicate['code']}",
                code="clause_overlap",
            )
        entity.require_unique_code(store, "escalation_clauses", code, "escalation clause")
        store.execute(
            "INSERT INTO escalation_clauses(code, contract_id, index_id, base_period,"
            " base_value_milli, cap_bp, floor_bp, applies_to, status, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)",
            (
                code,
                contract["id"],
                index["id"],
                base_period,
                base_value,
                cap_bp,
                floor_bp,
                applies_to,
                stamp,
                stamp,
            ),
        )
        store.audit(actor, "index.clause_add", "escalation_clause", code, f"on {contract_code}")
        return entity.present(clause_row(store, code), _CLAUSE_SPEC)


def end_clause(store: Store, actor: str, code: str) -> Payload:
    with store.transaction():
        row = clause_row(store, code)
        entity.require_status_change("escalation clause", code, str(row["status"]), "ended")
        store.execute(
            "UPDATE escalation_clauses SET status = 'ended', updated_at = ? WHERE id = ?",
            (format_instant(now_utc()), row["id"]),
        )
        store.audit(actor, "index.clause_end", "escalation_clause", str(row["code"]))
        return entity.present(clause_row(store, code), _CLAUSE_SPEC)


def get_clause(store: Store, code: str) -> Payload:
    return entity.present(clause_row(store, code), _CLAUSE_SPEC)


list_clauses = entity.lister(
    "list_clauses",
    _CLAUSE_SELECT,
    _CLAUSE_SPEC,
    "escalation_clauses.code",
    (
        ("contract_code", "contracts.code", validate.optional_code),
        (
            "status",
            "escalation_clauses.status",
            validate.choice_filter(CLAUSE_STATUSES, "status"),
        ),
    ),
)


def _applied_movement_bp(clause: Row, current_milli: int) -> tuple[int, int, bool, bool]:
    return escalation_bp(
        current_milli,
        int(clause["base_value_milli"]),
        int(clause["cap_bp"]) if clause["cap_bp"] is not None else None,
        int(clause["floor_bp"]) if clause["floor_bp"] is not None else None,
    )


def evaluate_clause(
    store: Store,
    code: str,
    *,
    period: str,
    base_amount_cents: int | None = None,
    base_price_micro_cents: int | None = None,
) -> Payload:
    """Escalated amount for one period, cap/floor stated explicitly.

    For a fixed-fee clause the base amount defaults to the contract
    fee; for a tariff-price clause the caller supplies the base
    price, because tariffs are site-scoped, not contract-scoped.
    """
    period = parse_period(period)
    clause = clause_row(store, code)
    current = value_at(store, int(clause["index_id"]), period)
    if current is None:
        raise ValidationError(
            f"index {clause['index_code']} has no value for {period}",
            code="index_value_missing",
        )
    raw_bp, applied_bp, capped, floored = _applied_movement_bp(clause, current)
    result: Payload = {
        "clause": clause["code"],
        "contract": clause["contract_code"],
        "index": clause["index_code"],
        "applies_to": clause["applies_to"],
        "base_period": clause["base_period"],
        "base_value_milli": int(clause["base_value_milli"]),
        "period": period,
        "value_milli": current,
        "raw_movement_bp": raw_bp,
        "applied_movement_bp": applied_bp,
        "capped": capped,
        "floored": floored,
    }
    if clause["applies_to"] == "fixed_fee":
        base_cents = (
            int(clause["contract_fixed_fee_cents"])
            if base_amount_cents is None
            else base_amount_cents
        )
        escalated = escalated_cents(base_cents, applied_bp)
        result["base_amount_cents"] = base_cents
        result["escalated_amount_cents"] = escalated
        result["escalated_amount_usd"] = format_cents(escalated)
    else:
        if base_price_micro_cents is None:
            raise ValidationError(
                "a tariff_price clause evaluation requires --base-price-usd-per-kwh",
                code="base_price_required",
            )
        result["base_price_micro_cents_per_kwh"] = base_price_micro_cents
        result["escalated_price_micro_cents_per_kwh"] = half_up_div(
            base_price_micro_cents * (10_000 + applied_bp), 10_000
        )
    return result


def clause_schedule(store: Store, code: str, *, periods: int = 12) -> Payload:
    """Month-by-month evaluation from the base period forward.

    Periods without an index value are reported as missing rather
    than interpolated: an escalation schedule built on invented
    index values would misstate money.
    """
    if not 1 <= periods <= 120:
        raise ValidationError("periods must be 1..120", code="bad_periods")
    clause = clause_row(store, code)
    rows: list[Payload] = []
    missing = 0
    for offset in range(periods):
        period = add_periods(str(clause["base_period"]), offset)
        current = value_at(store, int(clause["index_id"]), period)
        if current is None:
            missing += 1
            rows.append({"period": period, "value_milli": None, "missing": True})
            continue
        raw_bp, applied_bp, capped, floored = _applied_movement_bp(clause, current)
        entry: Payload = {
            "period": period,
            "value_milli": current,
            "raw_movement_bp": raw_bp,
            "applied_movement_bp": applied_bp,
            "capped": capped,
            "floored": floored,
            "missing": False,
        }
        if clause["applies_to"] == "fixed_fee":
            entry["escalated_amount_cents"] = escalated_cents(
                int(clause["contract_fixed_fee_cents"]), applied_bp
            )
        rows.append(entry)
    return {
        "clause": clause["code"],
        "contract": clause["contract_code"],
        "index": clause["index_code"],
        "base_period": clause["base_period"],
        "periods": rows,
        "missing_periods": missing,
        "partial": missing > 0,
    }


def contract_fee_for_period(store: Store, contract_code: str, period_start: str) -> Payload:
    """The fixed fee a billing period starting on a date should carry.

    Uses the active fixed-fee clause evaluated at the period's start
    month when one exists and the index has that month; otherwise
    the contract fee, stated as unescalated rather than guessed.
    """
    contract = contract_row(store, contract_code)
    period = period_of(parse_day(period_start, "period_start"))
    clause = store.fetch_one(
        f"{_CLAUSE_SELECT} WHERE escalation_clauses.contract_id = ?"
        " AND escalation_clauses.applies_to = 'fixed_fee'"
        " AND escalation_clauses.status = 'active' LIMIT 1",
        (contract["id"],),
    )
    base_cents = int(contract["fixed_fee_cents"])
    if clause is None:
        return {
            "contract": contract["code"],
            "period": period,
            "fixed_fee_cents": base_cents,
            "escalated": False,
            "clause": None,
        }
    current = value_at(store, int(clause["index_id"]), period)
    if current is None:
        return {
            "contract": contract["code"],
            "period": period,
            "fixed_fee_cents": base_cents,
            "escalated": False,
            "clause": clause["code"],
            "index_value_missing": True,
        }
    _raw, applied_bp, capped, floored = _applied_movement_bp(clause, current)
    return {
        "contract": contract["code"],
        "period": period,
        "fixed_fee_cents": escalated_cents(base_cents, applied_bp),
        "base_fixed_fee_cents": base_cents,
        "applied_movement_bp": applied_bp,
        "capped": capped,
        "floored": floored,
        "escalated": True,
        "clause": clause["code"],
    }
