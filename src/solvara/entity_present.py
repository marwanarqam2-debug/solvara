"""Presentation specs and presenters, split from entity.py.

Each domain module declares a field spec — (payload key, source
column or callable) — instead of hand-writing a presenter dict per
entity. ``entity`` re-exports everything here, so call sites keep
using ``entity.present`` / ``entity.Spec`` and friends; this module
owns only how a stored row becomes a payload, never lookup,
uniqueness or lifecycle rules.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import (
    format_bp,
    format_cents,
    format_kw,
    format_kwh,
    format_milliunits,
    format_price_micro,
)

# A field is either a bare column name (payload key equals the
# column) or a (key, column-or-derivation) pair.
Field = str | tuple[str, str | Callable[[Row], object]]


Spec = tuple[Field, ...]


def present(row: Row, spec: Spec) -> Payload:
    payload: Payload = {}
    for field in spec:
        if isinstance(field, str):
            payload[field] = row[field]
        else:
            key, source = field
            payload[key] = source(row) if callable(source) else row[source]
    return payload


def present_all(rows: list[Row], spec: Spec) -> list[Payload]:
    return [present(row, spec) for row in rows]


def formatted_field(
    key: str,
    column: str,
    formatter: Callable[[int], str],
    *,
    optional: bool = False,
) -> Field:
    """Spec field formatting one integer column; optional keeps nulls.

    The one derivation behind every ``*_usd``/``*_kw``/``*_percent``
    presentation field, instead of a lambda per register restating
    the column, the cast and the null rule.
    """

    def derive(row: Row) -> str | None:
        value = row[column]
        if value is None and optional:
            return None
        return formatter(int(value))

    return (key, derive)


def cents_field(key: str, column: str, *, optional: bool = False) -> Field:
    return formatted_field(key, column, format_cents, optional=optional)


def kw_field(key: str, column: str, *, optional: bool = False) -> Field:
    return formatted_field(key, column, format_kw, optional=optional)


def kwh_field(key: str, column: str, *, optional: bool = False) -> Field:
    return formatted_field(key, column, format_kwh, optional=optional)


def price_field(key: str, column: str, *, optional: bool = False) -> Field:
    return formatted_field(key, column, format_price_micro, optional=optional)


def bp_field(key: str, column: str, *, optional: bool = False) -> Field:
    return formatted_field(key, column, lambda bp: format_bp(bp), optional=optional)


def milli_field(key: str, column: str, *, optional: bool = False) -> Field:
    return formatted_field(key, column, format_milliunits, optional=optional)


def bool_field(key: str, column: str | None = None) -> Field:
    """Spec field presenting a 0/1 column as a boolean."""
    source = column or key
    return (key, lambda row: bool(row[source]))


# select that presents work with its asset/site codes.
# Presentation head for rows presented with their work order,
# contractor, asset and site codes (assignments, cost entries).
WORK_CONTRACTOR_SPEC_HEAD: Spec = (
    "code",
    ("work_order", "work_order_code"),
    ("contractor", "contractor_code"),
    ("asset", "asset_code"),
    ("site", "site_code"),
)


# Presentation tail shared by coded registers carrying note/created_at.
SPEC_TAIL: Spec = ("note", "created_at")


CONFIRMED_SPEC_TAIL: Spec = ("status", "created_by", "confirmed_by", "confirmed_on", *SPEC_TAIL)


def row_presenter(spec: Spec) -> Callable[[Row], Payload]:
    """Build the ``_present(row)`` presenter for one register spec."""

    def present_row(row: Row) -> Payload:
        return present(row, spec)

    return present_row


def presenter(lookup: Callable[[Store, str], Row], spec: Spec) -> Callable[[Store, str], Payload]:
    """Build the ``get_<entity>(store, code)`` presenter for one register.

    Domain modules declare ``get_x = entity.presenter(x_row, _SPEC)``
    instead of repeating the lookup-and-present body per entity.
    """

    def present_one(store: Store, code: str) -> Payload:
        return present(lookup(store, code), spec)

    return present_one


def derived_presenter(
    lookup: Callable[[Store, str], Row],
    present_row: Callable[[Store, Row], Payload],
) -> Callable[[Store, str], Payload]:
    """Build ``get_<entity>`` for registers deriving presentation fields.

    The derived counterpart of ``presenter``: the register's own
    ``present_<entity>(store, row)`` adds totals the spec cannot
    carry, and this owns the lookup-and-present body once.
    """

    def present_one(store: Store, code: str) -> Payload:
        return present_row(store, lookup(store, code))

    return present_one


def grouped_rows(
    rows: list[Payload],
    key: str,
    totals: Callable[[list[Payload]], dict[str, object]],
) -> list[Payload]:
    """Report rows bucketed by ``key`` (sorted), each totalled once.

    The grouping behind per-vehicle/per-charger/per-month report
    breakdowns, instead of a hand-rolled bucket loop per report.
    """
    buckets: dict[str, list[Payload]] = {}
    for row in rows:
        buckets.setdefault(str(row[key]), []).append(row)
    return [{key: name, **totals(buckets[name])} for name in sorted(buckets)]
