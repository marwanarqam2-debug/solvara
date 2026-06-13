"""Decimal-overflow and divider-guard error paths (round 123).

The scaled decimal parsers refused oversize magnitudes with
``out_of_range``, but an exponent past the decimal context ceiling
(``1e999999``) raised raw ``decimal.Overflow`` during the scaling
multiplication, before the magnitude check could run -- a traceback
where every other oversize input gets a typed validation error.
``half_up_div`` likewise accepted the zero/negative denominators
its sibling dividers (``ceil_div``, ``exact_cents``) refuse.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest

from solvara import units
from solvara.errors import ValidationError

Parser = Callable[[str], int]

# Every parser that funnels through the shared scaled-int path,
# with the exact text whose scaled value is MAX_STORED_INT and the
# smallest step past it at that parser's scale.
_PARSERS: list[tuple[str, Parser, str, str]] = [
    (
        "money_cents",
        units.parse_money_cents,
        "92233720368547758.07",
        "92233720368547758.08",
    ),
    (
        "energy_wh",
        units.parse_energy_wh,
        "9223372036854775.807",
        "9223372036854775.808",
    ),
    (
        "power_w",
        units.parse_power_w,
        "9223372036854775.807",
        "9223372036854775.808",
    ),
    (
        "price_micro_cents",
        units.parse_price_cents_per_kwh,
        "92233720368.54775807",
        "92233720368.54775808",
    ),
    (
        "percent_bp",
        units.parse_percent_bp,
        "92233720368547758.07",
        "92233720368547758.08",
    ),
    (
        "milliunits",
        units.parse_milliunits,
        "9223372036854775.807",
        "9223372036854775.808",
    ),
    (
        "tenths",
        units.parse_tenths,
        "922337203685477580.7",
        "922337203685477580.8",
    ),
    (
        "mass_grams",
        units.parse_mass_grams,
        "9223372036854775.807",
        "9223372036854775.808",
    ),
    (
        "tonnes_grams",
        units.parse_tonnes_grams,
        "9223372036854.775807",
        "9223372036854.775808",
    ),
]

_HUGE_EXPONENTS = [
    "1e999999",
    "-1e999999",
    "1e1000000",
    "-1e1000000",
    "9e999999",
    "1.5e999999",
    "1e999999999",
    "-2.5e100000000",
]


@pytest.mark.parametrize(("name", "parser", "at_max", "past_max"), _PARSERS)
@pytest.mark.parametrize("text", _HUGE_EXPONENTS)
def test_scaled_parsers_refuse_context_overflow_exponents(
    name: str, parser: Parser, at_max: str, past_max: str, text: str
) -> None:
    with pytest.raises(ValidationError) as caught:
        parser(text)
    assert caught.value.code == "out_of_range", name
    assert caught.value.exit_status == 2


@pytest.mark.parametrize(("name", "parser", "at_max", "past_max"), _PARSERS)
def test_scaled_parsers_accept_exact_int64_maximum(
    name: str, parser: Parser, at_max: str, past_max: str
) -> None:
    assert parser(at_max) == units.MAX_STORED_INT, name
    assert parser("-" + at_max) == -units.MAX_STORED_INT, name


@pytest.mark.parametrize(("name", "parser", "at_max", "past_max"), _PARSERS)
def test_scaled_parsers_refuse_one_step_past_int64_maximum(
    name: str, parser: Parser, at_max: str, past_max: str
) -> None:
    for text in (past_max, "-" + past_max):
        with pytest.raises(ValidationError) as caught:
            parser(text)
        assert caught.value.code == "out_of_range", (name, text)


@pytest.mark.parametrize(("name", "parser", "at_max", "past_max"), _PARSERS)
@pytest.mark.parametrize(
    "text",
    ["0e999999", "0e100000000", "-0e999999", "0.000e999999"],
)
def test_scaled_parsers_zero_with_huge_exponent_is_zero(
    name: str, parser: Parser, at_max: str, past_max: str, text: str
) -> None:
    # Zero stays zero at any exponent; the overflow guard must not
    # refuse a value that scales to nothing.
    assert parser(text) == 0, name


@pytest.mark.parametrize(("name", "parser", "at_max", "past_max"), _PARSERS)
@pytest.mark.parametrize("text", ["1e-999999", "-1e-999999", "1e-1000000"])
def test_scaled_parsers_tiny_exponents_are_fractional_not_overflow(
    name: str, parser: Parser, at_max: str, past_max: str, text: str
) -> None:
    with pytest.raises(ValidationError) as caught:
        parser(text)
    assert caught.value.code == "fractional_unit", name


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1e2", 10_000),
        ("1E2", 10_000),
        ("+1.5e1", 1_500),
        ("15e-1", 150),
        ("150e-2", 150),
        ("0.01e4", 10_000),
        ("92233720368547758.07e0", units.MAX_STORED_INT),
    ],
)
def test_money_exponent_forms_still_parse_exactly(text: str, expected: int) -> None:
    assert units.parse_money_cents(text) == expected


@pytest.mark.parametrize("denominator", [0, -1, -2, -10_000, -(10**18)])
@pytest.mark.parametrize("numerator", [0, 1, -1, 5, -5, 10**18])
def test_half_up_div_refuses_non_positive_denominator(numerator: int, denominator: int) -> None:
    with pytest.raises(ValidationError) as caught:
        units.half_up_div(numerator, denominator)
    assert caught.value.code == "bad_denominator"
    assert caught.value.exit_status == 2


@pytest.mark.parametrize(
    ("numerator", "denominator", "expected"),
    [
        (0, 1, 0),
        (1, 2, 1),
        (-1, 2, -1),
        (3, 2, 2),
        (-3, 2, -2),
        (5, 4, 1),
        (6, 4, 2),
        (-6, 4, -2),
        (10**18, 3, 333333333333333333),
        (-(10**18), 3, -333333333333333333),
        (units.MAX_STORED_INT, 1, units.MAX_STORED_INT),
        (units.MAX_STORED_INT, units.MAX_STORED_INT, 1),
    ],
)
def test_half_up_div_positive_denominators_unchanged(
    numerator: int, denominator: int, expected: int
) -> None:
    assert units.half_up_div(numerator, denominator) == expected


def test_all_dividers_share_the_denominator_contract() -> None:
    # One contract across the module: no divider leaks a raw
    # ZeroDivisionError or silently flips sign on a bad denominator.
    for divider in (units.half_up_div, units.ceil_div, units.exact_cents):
        for denominator in (0, -3):
            with pytest.raises(ValidationError) as caught:
                divider(10, denominator)
            assert caught.value.code == "bad_denominator"


def test_ratio_and_mean_paths_keep_their_own_guards() -> None:
    # ratio_bp treats a zero denominator as "no ratio" and refuses
    # negative; mean_int of nothing is None. The half_up_div guard
    # must not change either contract.
    assert units.ratio_bp(5, 0) is None
    with pytest.raises(ValidationError) as caught:
        units.ratio_bp(5, -1)
    assert caught.value.code == "negative_ratio"
    assert units.mean_int([]) is None
    assert units.mean_int([1, 2]) == 2
    assert units.mean_int([-1, -2]) == -2


@pytest.mark.parametrize(
    ("parser", "field"),
    [
        (units.parse_money_cents, "amount"),
        (units.parse_energy_wh, "energy_kwh"),
        (units.parse_power_w, "power_kw"),
        (units.parse_price_cents_per_kwh, "price"),
    ],
)
def test_overflow_message_names_the_field(parser: Parser, field: str) -> None:
    with pytest.raises(ValidationError) as caught:
        parser("1e999999")
    assert field in caught.value.message
    assert "1e999999" in caught.value.message
