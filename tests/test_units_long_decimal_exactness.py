"""Exact decimal parsing past the default Decimal context width.

``units`` promises fractional stored units are refused, never
rounded silently. The default ``Decimal`` context rounds at 28
significant digits, so scaling ``1.000...0001`` (a fractional tail
beyond digit 28) used to read as exactly one whole unit for every
scaled parser. These tests pin the refusal for each parser, the
exact acceptance of long-but-exact inputs, and that ordinary
parsing/formatting round-trips are unchanged at the int64 edge.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest

from solvara import units
from solvara.errors import ValidationError

Parser = Callable[[str], int]

PARSERS: tuple[tuple[str, Parser], ...] = (
    ("money_cents", units.parse_money_cents),
    ("energy_wh", units.parse_energy_wh),
    ("power_w", units.parse_power_w),
    ("price_micro", units.parse_price_cents_per_kwh),
    ("percent_bp", units.parse_percent_bp),
    ("milliunits", units.parse_milliunits),
    ("tenths", units.parse_tenths),
    ("mass_grams", units.parse_mass_grams),
    ("tonnes_grams", units.parse_tonnes_grams),
)


def _code(parser: Parser, text: str) -> str:
    with pytest.raises(ValidationError) as caught:
        parser(text)
    return caught.value.code


@pytest.mark.parametrize(("name", "parser"), PARSERS)
def test_fractional_tail_past_28_digits_is_refused(name: str, parser: Parser) -> None:
    # One whole unit plus a fractional tail that only appears after
    # thirty zeros: exact arithmetic sees a fraction of the stored
    # unit for every scale, so every parser must refuse it.
    text = "1." + "0" * 30 + "1"
    assert _code(parser, text) == "fractional_unit", name
    # The same tail on a negative amount is equally fractional.
    assert _code(parser, "-" + text) == "fractional_unit", name
    # And a tail hiding behind a large whole part is not rounded
    # away either, even though the whole part alone would fit.
    assert _code(parser, "123456789." + "0" * 25 + "1") == "fractional_unit", name


@pytest.mark.parametrize(("name", "parser"), PARSERS)
def test_long_exact_inputs_still_parse(name: str, parser: Parser) -> None:
    # Trailing zeros past digit 28 carry no fraction: the value is
    # exactly one unit at every scale, so it must still be accepted
    # (the fix widens precision, it does not cap input length).
    assert parser("1." + "0" * 40) == parser("1"), name
    assert parser("0." + "0" * 40) == 0, name
    assert parser("-2." + "0" * 35) == -2 * parser("1"), name


def test_exact_values_at_each_scale() -> None:
    assert units.parse_money_cents("12.34") == 1234
    assert units.parse_energy_wh("1.250") == 1250
    assert units.parse_power_w("499.5") == 499_500
    assert units.parse_price_cents_per_kwh("0.12345678") == 12_345_678
    assert units.parse_percent_bp("87.5") == 8750
    assert units.parse_milliunits("3.141") == 3141
    assert units.parse_tenths("43.5") == 435
    assert units.parse_mass_grams("1250.500") == 1_250_500
    assert units.parse_tonnes_grams("1.250500") == 1_250_500


def test_int64_edge_is_exact_not_rounded() -> None:
    # The largest storable cent amount, and one cent past it.
    assert units.parse_money_cents("92233720368547758.07") == units.MAX_STORED_INT
    assert _code(units.parse_money_cents, "92233720368547758.08") == "out_of_range"
    assert units.parse_money_cents("-92233720368547758.07") == -units.MAX_STORED_INT
    # A fractional tail on the largest amount must not round down
    # to the storable maximum and slip in; it is refused (the
    # magnitude check fires before the fractional check).
    assert _code(units.parse_money_cents, "92233720368547758.07" + "0" * 20 + "1") == "out_of_range"


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("", "blank_value"),
        ("   ", "blank_value"),
        ("not-a-number", "not_a_number"),
        ("1.2.3", "not_a_number"),
        ("NaN", "not_finite"),
        ("Infinity", "not_finite"),
        ("-Infinity", "not_finite"),
        ("1e100000", "out_of_range"),
        ("-1e100000", "out_of_range"),
        ("1e-100000", "fractional_unit"),
    ],
)
def test_parser_error_codes_are_stable(text: str, code: str) -> None:
    assert _code(units.parse_money_cents, text) == code


def test_exponent_and_signed_forms_parse_exactly() -> None:
    assert units.parse_money_cents("1e2") == 10_000
    assert units.parse_money_cents("+12.34") == 1234
    assert units.parse_money_cents(" 12.34 ") == 1234
    assert units.parse_milliunits("1.5e3") == 1_500_000
    assert units.parse_money_cents("-0.00") == 0


def test_format_round_trips_at_edges() -> None:
    for cents in (0, 1, -1, 99, 100, 123_456, -123_456, units.MAX_STORED_INT):
        assert units.parse_money_cents(units.format_cents(cents)) == cents
    for milli in (0, 1, -1, 999, 1000, -1001):
        assert units.parse_milliunits(units.format_milliunits(milli)) == milli
        assert units.parse_energy_wh(units.format_kwh(milli)) == milli
        assert units.parse_power_w(units.format_kw(milli)) == milli
    for grams in (0, 1, 999_999, 1_000_000, 1_250_500):
        assert units.parse_tonnes_grams(units.format_tonnes(grams)) == grams
        assert units.parse_mass_grams(units.format_kg(grams)) == grams


def test_half_up_and_ratio_edges() -> None:
    assert units.half_up_div(5, 2) == 3
    assert units.half_up_div(-5, 2) == -3  # half away from zero
    assert units.half_up_div(1, 3) == 0
    assert units.ratio_bp(1, 0) is None
    assert units.ratio_bp(1, 4) == 2500
    with pytest.raises(ValidationError) as caught:
        units.ratio_bp(1, -4)
    assert caught.value.code == "negative_ratio"
    assert units.mean_int([]) is None
    assert units.mean_int([1, 2]) == 2  # 1.5 rounds half-up
    assert units.format_bp(None) == "n/a"
    assert units.format_bp(-1234) == "-12.34%"


def test_optional_money_blank_means_absent() -> None:
    assert units.parse_optional_money_cents(None) is None
    assert units.parse_optional_money_cents("") is None
    assert units.parse_optional_money_cents("0.01") == 1
    # A long fractional tail is refused through the optional path too.
    with pytest.raises(ValidationError) as caught:
        units.parse_optional_money_cents("1." + "0" * 30 + "1")
    assert caught.value.code == "fractional_unit"
