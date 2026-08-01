"""Direct tests for the converter/field factory seams.

Round 132 declared cli_fields' unit converters and required-field
wrappers, and entity_present's formatted-field factories, through
shared binders instead of per-unit restatements. These pin every
declared name's parsing/formatting and error label so a binder
change cannot silently swap a scale or drop a label.
"""

from __future__ import annotations

import pytest

from solvara import cli_fields as cf
from solvara import entity_present as ep
from solvara.errors import ValidationError


@pytest.mark.parametrize(
    ("factory", "text", "expected"),
    [
        (cf.money, "12.34", 1234),
        (cf.price, "0.10", 10_000_000),
        (cf.energy, "1.250", 1250),
        (cf.power, "499.5", 499_500),
        (cf.percent, "87.5", 8750),
        (cf.milli, "2.500", 2500),
        (cf.mass, "1250.500", 1_250_500),
        (cf.tonnes, "1.250500", 1_250_500),
        (cf.tenths, "43.5", 435),
    ],
)
def test_unit_converters_parse_exactly(factory: object, text: str, expected: int) -> None:
    convert = factory("amount")  # type: ignore[operator]
    assert convert(text) == expected


@pytest.mark.parametrize(
    "factory",
    [cf.money, cf.price, cf.energy, cf.power, cf.percent, cf.milli, cf.mass, cf.tonnes, cf.tenths],
)
def test_unit_converters_name_their_label(factory: object) -> None:
    convert = factory("widget")  # type: ignore[operator]
    with pytest.raises(ValidationError) as raised:
        convert("not-a-number")
    assert "widget" in raised.value.message
    assert raised.value.code == "not_a_number"


def test_opt_money_blank_is_none() -> None:
    convert = cf.opt_money("deductible")
    assert convert(None) is None
    assert convert("") is None
    assert convert("1.00") == 100


def test_converted_field_spec_shape_and_labels() -> None:
    milli_field = cf.converted_field(cf.milli)
    flag, kw, conv, kwargs = milli_field("--depth-m", "depth_milli_m")
    assert (flag, kw) == ("--depth-m", "depth_milli_m")
    assert kwargs == {"required": True}
    assert conv is not None and conv("1.500") == 1500
    # The error label defaults to the keyword...
    with pytest.raises(ValidationError) as raised:
        assert conv is not None
        conv("deep")
    assert "depth_milli_m" in raised.value.message
    # ...and an explicit label replaces it, as the oss/tlag
    # registers declare where label and column differ.
    _flag, _kw, labelled, _kwargs = milli_field("--rated-mva", "rated_milli_mva", "rated")
    with pytest.raises(ValidationError) as explicit:
        assert labelled is not None
        labelled("big")
    assert "rated" in explicit.value.message
    assert "rated_milli_mva" not in explicit.value.message


@pytest.mark.parametrize(
    ("factory", "value", "expected"),
    [
        (ep.cents_field, 1234, "12.34"),
        (ep.kw_field, 499_500, "499.500"),
        (ep.kwh_field, 1250, "1.250"),
        (ep.price_field, 10_000_000, "0.1"),
        (ep.bp_field, 8750, "87.50%"),
        (ep.milli_field, 2500, "2.500"),
        (ep.kg_field, 1_250_500, "1250.500"),
        (ep.tonnes_field, 1_250_500, "1.250500"),
        (ep.tenths_field, 435, "43.5"),
    ],
)
def test_formatted_field_factories(factory: object, value: int, expected: str) -> None:
    field = factory("shown", "stored")  # type: ignore[operator]
    assert ep.present({"stored": value}, (field,)) == {"shown": expected}
    optional = factory("shown", "stored", optional=True)  # type: ignore[operator]
    assert ep.present({"stored": None}, (optional,)) == {"shown": None}


def test_formatted_field_non_optional_none_refuses() -> None:
    field = ep.cents_field("shown", "stored")
    with pytest.raises(TypeError):
        ep.present({"stored": None}, (field,))


def test_bool_field_and_present_spec() -> None:
    spec = ("code", ep.bool_field("active"), ep.bool_field("flagged", "flag"))
    row = {"code": "X-01", "active": 1, "flag": 0, "extra": "dropped"}
    assert ep.present(row, spec) == {"code": "X-01", "active": True, "flagged": False}
    assert ep.present_all([row, row], spec) == [ep.present(row, spec)] * 2


def test_int_totals_copies_named_keys() -> None:
    totals = {"lines": "3", "capacity_w": 400, "ignored": 9}
    assert ep.int_totals(totals, "lines", "capacity_w") == {"lines": 3, "capacity_w": 400}
