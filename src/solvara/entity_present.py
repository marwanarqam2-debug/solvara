"""Entity presentation: field specs and row-to-payload presenters.

Split from entity.py at the presentation seam: domain modules declare
a field spec instead of hand-writing a presenter dict per entity, and
the formatted-field factories keep unit rendering identical everywhere.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import (
    format_bp,
    format_cents,
    format_kg,
    format_kw,
    format_kwh,
    format_milliunits,
    format_price_micro,
    format_tenths,
    format_tonnes,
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


def kg_field(key: str, column: str, *, optional: bool = False) -> Field:
    return formatted_field(key, column, format_kg, optional=optional)


def tonnes_field(key: str, column: str, *, optional: bool = False) -> Field:
    """Spec field presenting a grams column as exact tonnes."""
    return formatted_field(key, column, format_tonnes, optional=optional)


def tenths_field(key: str, column: str, *, optional: bool = False) -> Field:
    """Spec field presenting a tenths column (dB(A), degrees)."""
    return formatted_field(key, column, format_tenths, optional=optional)


def bool_field(key: str, column: str | None = None) -> Field:
    """Spec field presenting a 0/1 column as a boolean."""
    source = column or key
    return (key, lambda row: bool(row[source]))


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


def int_totals(totals: Row, *keys: str) -> dict[str, int]:
    """Integer totals row as a plain dict, key by key.

    The copy behind every derived presenter that folds a totals
    query into its payload (``for key in (...): presented[key] =
    int(totals[key])``), instead of each register restating the loop.
    """
    return {key: int(totals[key]) for key in keys}
