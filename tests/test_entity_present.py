"""Entity presentation specs: the row-to-payload seam every register uses.

These pin the exact rendered strings for each formatted-field
factory, because payloads are a public contract: a formatting drift
here would silently change every register's output at once.
"""

from __future__ import annotations

import pytest

from solvara import entity_present as ep
from solvara.store import Row, Store

ROW: Row = {
    "code": "PV-01",
    "label": "Array 1",
    "cents": 12345,
    "watts": 500_000,
    "wh": 2_400_000,
    "price": 10_000_000,
    "bp": 9250,
    "milli": 1500,
    "grams": 2500,
    "bulk_grams": 1_500_000,
    "tenths": 235,
    "active": 1,
    "retired": 0,
    "maybe": None,
}


def test_present_bare_renamed_and_derived_fields() -> None:
    spec = (
        "code",
        ("name", "label"),
        ("shouted", lambda row: str(row["label"]).upper()),
    )
    assert ep.present(ROW, spec) == {
        "code": "PV-01",
        "name": "Array 1",
        "shouted": "ARRAY 1",
    }
    assert ep.present_all([ROW, ROW], ("code",)) == [{"code": "PV-01"}] * 2
    assert ep.present(ROW, ()) == {}


@pytest.mark.parametrize(
    ("field", "key", "expected"),
    [
        (ep.cents_field("amount_usd", "cents"), "amount_usd", "123.45"),
        (ep.kw_field("rated_kw", "watts"), "rated_kw", "500.000"),
        (ep.kwh_field("energy_kwh", "wh"), "energy_kwh", "2400.000"),
        (ep.price_field("price", "price"), "price", "0.1"),
        (ep.bp_field("efficiency", "bp"), "efficiency", "92.50%"),
        (ep.milli_field("reading", "milli"), "reading", "1.500"),
        (ep.kg_field("mass_kg", "grams"), "mass_kg", "2.500"),
        (ep.tonnes_field("mass_t", "bulk_grams"), "mass_t", "1.500000"),
        (ep.tenths_field("temp_c", "tenths"), "temp_c", "23.5"),
    ],
)
def test_formatted_field_factories_render_exactly(field: ep.Field, key: str, expected: str) -> None:
    assert ep.present(ROW, (field,)) == {key: expected}


def test_optional_formatted_field_keeps_null_but_required_refuses() -> None:
    optional = ep.cents_field("deposit_usd", "maybe", optional=True)
    assert ep.present(ROW, (optional,)) == {"deposit_usd": None}
    # A required field over a null column is a programming error in
    # the register spec; it must fail loudly, not render "None".
    with pytest.raises(TypeError):
        ep.present(ROW, (ep.cents_field("deposit_usd", "maybe"),))


def test_bool_field_same_and_renamed_column() -> None:
    spec = (ep.bool_field("active"), ep.bool_field("is_retired", "retired"))
    assert ep.present(ROW, spec) == {"active": True, "is_retired": False}


def test_presenter_wrappers_lookup_then_present() -> None:
    store_sentinel = object()
    # The wrappers are how registers expose get_<entity>; the lookup
    # receives the store and code untouched.
    seen: list[tuple[object, str]] = []

    def lookup(store: Store, code: str) -> Row:
        seen.append((store, code))
        return ROW

    get_one = ep.presenter(lookup, ("code", ep.cents_field("amount_usd", "cents")))
    assert get_one(store_sentinel, "PV-01") == {"code": "PV-01", "amount_usd": "123.45"}  # type: ignore[arg-type]
    assert seen == [(store_sentinel, "PV-01")]

    derived = ep.derived_presenter(
        lookup, lambda store, row: {"code": row["code"], "store": store is store_sentinel}
    )
    assert derived(store_sentinel, "PV-01") == {"code": "PV-01", "store": True}  # type: ignore[arg-type]

    row_presenter = ep.row_presenter(("code", "label"))
    assert row_presenter(ROW) == {"code": "PV-01", "label": "Array 1"}


def test_int_totals_narrows_each_named_key() -> None:
    assert ep.int_totals({"count": "3", "cents": 450, "other": 9}, "count", "cents") == {
        "count": 3,
        "cents": 450,
    }
    assert ep.int_totals({"count": 3}) == {}
