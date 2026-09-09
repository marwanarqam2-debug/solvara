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
    ratio_bp,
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


FieldFactory = Callable[..., Field]


def _field_factory(formatter: Callable[[int], str]) -> FieldFactory:
    """Bind ``formatted_field`` to one unit formatter, as a declaration.

    The nine ``*_field`` factories each restated the same
    key/column/optional forwarding over their formatter; they now
    declare ``cents_field = _field_factory(format_cents)`` and the
    forwarding lives here once.
    """

    def make(key: str, column: str, *, optional: bool = False) -> Field:
        return formatted_field(key, column, formatter, optional=optional)

    return make


cents_field = _field_factory(format_cents)
kw_field = _field_factory(format_kw)
kwh_field = _field_factory(format_kwh)
price_field = _field_factory(format_price_micro)
# format_bp already renders None as "n/a"; formatted_field's
# optional rule keeps nulls null before the formatter sees them.
bp_field = _field_factory(lambda bp: format_bp(bp))
milli_field = _field_factory(format_milliunits)
kg_field = _field_factory(format_kg)
# Spec field presenting a grams column as exact tonnes.
tonnes_field = _field_factory(format_tonnes)
# Spec field presenting a tenths column (dB(A), degrees).
tenths_field = _field_factory(format_tenths)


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


def drawn_quantity_presenter(
    spec: Spec,
    drawn: Callable[[Store, object], int],
) -> Callable[[Store, Row], Payload]:
    """Presenter for a drawn-against quantity register (lot/parcel).

    The CO2-lot and green-corridor parcel presenters restated the
    same drawn/remaining/share/passed derivation over their own
    spec and draw query; the derivation lives here once and each
    register declares its spec and draw function.
    """

    def present_row(store: Store, row: Row) -> Payload:
        presented = present(row, spec)
        drawn_milli = drawn(store, row["id"])
        quantity = int(row["quantity_kg_milli"])
        presented["drawn_kg_milli"] = drawn_milli
        presented["remaining_kg_milli"] = quantity - drawn_milli
        presented["drawn_bp"] = ratio_bp(drawn_milli, quantity)
        presented["passed"] = row["result"] == "pass"
        return presented

    return present_row
