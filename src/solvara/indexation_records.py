"""Price indices and contract escalation clauses.

Split from ``indexation`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``indexation``, which
import surface.
"""

from __future__ import annotations

from datetime import date

from solvara import entity, validate
from solvara.entity_lifecycle import transition_binder
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import add_months, now_stamp, parse_month
from solvara.units import (
    format_milliunits,
    ratio_bp,
)

APPLIES_TO = ("fixed_fee", "tariff_price")
CLAUSE_STATUSES = ("active", "ended")


def parse_period(text: str, field: str = "period") -> str:
    """Validate a YYYY-MM index period; returns it normalised."""
    start, _end = parse_month(text, field, code="bad_period")
    return period_of(start)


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
        return entity.create_row(
            store,
            actor,
            table="price_indices",
            label="price index",
            values={"code": code, "name": name, "publisher": publisher},
            audit_action="index.add",
            entity="price_index",
            detail=name,
            lookup=index_row,
            spec=_INDEX_SPEC,
            stamps=("created_at",),
        )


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
            (index["id"], period, value_milli, now_stamp()),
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
_move = transition_binder(
    clause_row,
    spec=_CLAUSE_SPEC,
    table="escalation_clauses",
    label="escalation clause",
    entity="escalation_clause",
)
