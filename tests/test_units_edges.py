"""Unit arithmetic edges beyond test_units: every parser/formatter pair,
the rounding helpers, escalation/clamp/exact-cents rules, and the
stored-integer range guard. Expected values are exact integers worked
out from the documented scales, never float approximations."""

from __future__ import annotations

import pytest

from solvara.errors import ValidationError
from solvara.units import (
    MAX_STORED_INT,
    ceil_div,
    clamp_int,
    energy_value_cents,
    escalated_cents,
    escalation_bp,
    exact_cents,
    format_bp,
    format_cents,
    format_kg,
    format_kw,
    format_kwh,
    format_milliunits,
    format_price_micro,
    format_tenths,
    format_tonnes,
    half_up_div,
    mass_value_cents,
    mean_int,
    optional_bp,
    parse_energy_wh,
    parse_mass_grams,
    parse_milliunits,
    parse_money_cents,
    parse_optional_money_cents,
    parse_percent_bp,
    parse_power_w,
    parse_price_cents_per_kwh,
    parse_tenths,
    parse_tonnes_grams,
    ratio_bp,
    require_bp,
    require_non_negative,
    require_positive,
    require_threshold_bp,
)


@pytest.mark.parametrize(
    ("text", "cents"),
    [
        ("0", 0),
        ("0.00", 0),
        ("-0.00", 0),
        ("+12.34", 1234),
        (" 12.34 ", 1234),
        ("0007.5", 750),
        ("1e3", 100_000),
        ("1E-2", 1),
        ("999999999.99", 99_999_999_999),
        ("-1234.56", -123_456),
    ],
)
def test_money_parsing_table(text: str, cents: int) -> None:
    assert parse_money_cents(text) == cents


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("", "blank_value"),
        ("   ", "blank_value"),
        ("abc", "not_a_number"),
        ("12.34.56", "not_a_number"),
        ("12,34", "not_a_number"),
        ("NaN", "not_finite"),
        ("Infinity", "not_finite"),
        ("-Infinity", "not_finite"),
        ("1.001", "fractional_unit"),
        ("-0.001", "fractional_unit"),
        ("1e30", "out_of_range"),
        ("-1e30", "out_of_range"),
    ],
)
def test_money_parsing_refusals_carry_codes(text: str, code: str) -> None:
    with pytest.raises(ValidationError) as exc:
        parse_money_cents(text, "tariff")
    assert exc.value.code == code
    assert "tariff" in exc.value.message
    assert exc.value.exit_status == 2


def test_money_parsing_at_int64_boundary() -> None:
    # The largest storable cent amount parses; one cent more refuses
    # as validation, not as a database overflow crash.
    assert parse_money_cents("92233720368547758.07") == MAX_STORED_INT
    assert parse_money_cents("-92233720368547758.07") == -MAX_STORED_INT
    with pytest.raises(ValidationError) as exc:
        parse_money_cents("92233720368547758.08")
    assert exc.value.code == "out_of_range"


@pytest.mark.parametrize(
    ("parser", "text", "expected"),
    [
        (parse_energy_wh, "0.001", 1),
        (parse_energy_wh, "2400", 2_400_000),
        (parse_energy_wh, "-1.5", -1500),
        (parse_power_w, "0.001", 1),
        (parse_power_w, "1000", 1_000_000),
        (parse_percent_bp, "87.5", 8750),
        (parse_percent_bp, "0.01", 1),
        (parse_percent_bp, "100", 10_000),
        (parse_percent_bp, "-2.25", -225),
        (parse_milliunits, "4.500", 4500),
        (parse_milliunits, "0.001", 1),
        (parse_tenths, "43.5", 435),
        (parse_tenths, "-0.1", -1),
        (parse_tenths, "360.0", 3600),
        (parse_mass_grams, "1.250", 1250),
        (parse_mass_grams, "0.001", 1),
        (parse_tonnes_grams, "1.250500", 1_250_500),
        (parse_tonnes_grams, "0.000001", 1),
        (parse_tonnes_grams, "12", 12_000_000),
        (parse_price_cents_per_kwh, "0.00000001", 1),
        (parse_price_cents_per_kwh, "1", 100_000_000),
        (parse_price_cents_per_kwh, "0.12345678", 12_345_678),
    ],
)
def test_scaled_parsers_exact(parser: object, text: str, expected: int) -> None:
    assert parser(text) == expected  # type: ignore[operator]


@pytest.mark.parametrize(
    ("parser", "text"),
    [
        (parse_energy_wh, "0.0001"),  # fractional watt-hour
        (parse_power_w, "0.0001"),  # fractional watt
        (parse_percent_bp, "0.001"),  # fractional basis point
        (parse_milliunits, "0.0001"),  # fractional milli-unit
        (parse_tenths, "43.55"),  # second decimal on a dB reading
        (parse_mass_grams, "0.0001"),  # fractional gram
        (parse_tonnes_grams, "0.0000001"),  # fractional gram via tonnes
        (parse_price_cents_per_kwh, "0.000000001"),  # fractional micro-cent
    ],
)
def test_scaled_parsers_refuse_fractional_units(parser: object, text: str) -> None:
    with pytest.raises(ValidationError) as exc:
        parser(text)  # type: ignore[operator]
    assert exc.value.code == "fractional_unit"


@pytest.mark.parametrize(
    ("formatter", "value", "expected"),
    [
        (format_cents, 0, "0.00"),
        (format_cents, 5, "0.05"),
        (format_cents, -5, "-0.05"),
        (format_cents, 100, "1.00"),
        (format_cents, -123_456, "-1234.56"),
        (format_kwh, 0, "0.000"),
        (format_kwh, 1, "0.001"),
        (format_kwh, -1500, "-1.500"),
        (format_kwh, 2_400_000, "2400.000"),
        (format_kw, 500_000, "500.000"),
        (format_kw, -1, "-0.001"),
        (format_milliunits, 4500, "4.500"),
        (format_milliunits, -25, "-0.025"),
        (format_tenths, 435, "43.5"),
        (format_tenths, -1, "-0.1"),
        (format_tenths, 0, "0.0"),
        (format_kg, 1250, "1.250"),
        (format_kg, -1, "-0.001"),
        (format_tonnes, 1_500_000, "1.500000"),
        (format_tonnes, 1, "0.000001"),
        (format_tonnes, -12_000_000, "-12.000000"),
    ],
)
def test_formatters_exact(formatter: object, value: int, expected: str) -> None:
    assert formatter(value) == expected  # type: ignore[operator]


@pytest.mark.parametrize(
    ("micro", "expected"),
    [
        (0, "0"),
        (1, "0.00000001"),
        (10_000_000, "0.1"),
        (100_000_000, "1"),
        (12_345_678, "0.12345678"),
        (25_000_000, "0.25"),
        (-5_000_000, "-0.05"),
        (1_000_000_000, "10"),
    ],
)
def test_format_price_micro_trims_trailing_zeros(micro: int, expected: str) -> None:
    assert format_price_micro(micro) == expected
    # And the trimmed form parses back to the same micro-cents.
    assert parse_price_cents_per_kwh(expected) == micro


@pytest.mark.parametrize(
    ("bp", "expected"),
    [
        (None, "n/a"),
        (0, "0.00%"),
        (5, "0.05%"),
        (50, "0.50%"),
        (9999, "99.99%"),
        (10_000, "100.00%"),
        (-123, "-1.23%"),
        (-10_000, "-100.00%"),
        (12_345, "123.45%"),
    ],
)
def test_format_bp_table(bp: int | None, expected: str) -> None:
    assert format_bp(bp) == expected


@pytest.mark.parametrize(
    ("numerator", "denominator", "expected"),
    [
        (5, 2, 3),  # 2.5 rounds half up
        (4, 2, 2),
        (1, 3, 0),
        (2, 3, 1),
        (3, 2, 2),  # 1.5 rounds half up
        (-5, 2, -3),  # half away from zero, not toward +inf
        (-4, 2, -2),
        (-1, 3, 0),
        (-2, 3, -1),
        (0, 7, 0),
        (10**18, 3, 333_333_333_333_333_333),
    ],
)
def test_half_up_div_table(numerator: int, denominator: int, expected: int) -> None:
    assert half_up_div(numerator, denominator) == expected


@pytest.mark.parametrize(
    ("numerator", "denominator", "expected"),
    [(5, 2, 3), (4, 2, 2), (-5, 2, -2), (-4, 2, -2), (0, 3, 0), (1, 366, 1)],
)
def test_ceil_div_table(numerator: int, denominator: int, expected: int) -> None:
    assert ceil_div(numerator, denominator) == expected


@pytest.mark.parametrize("denominator", [0, -1, -366])
def test_ceil_div_refuses_non_positive_denominator(denominator: int) -> None:
    with pytest.raises(ValidationError) as exc:
        ceil_div(10, denominator)
    assert exc.value.code == "bad_denominator"


@pytest.mark.parametrize(
    ("numerator", "denominator", "expected"),
    [
        (0, 5, 0),
        (5, 5, 10_000),
        (1, 8, 1250),
        (1, 6, 1667),
        (5, 6, 8333),
        (-1, 4, -2500),
        (3, 2, 15_000),  # over-100% ratios are representable
        (7, 0, None),
        (0, 0, None),
    ],
)
def test_ratio_bp_table(numerator: int, denominator: int, expected: int | None) -> None:
    assert ratio_bp(numerator, denominator) == expected


def test_ratio_bp_refuses_negative_denominator() -> None:
    with pytest.raises(ValidationError) as exc:
        ratio_bp(1, -2)
    assert exc.value.code == "negative_ratio"


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ([], None),
        ([5], 5),
        ([1, 2], 2),  # 1.5 half up
        ([-1, -2], -2),  # -1.5 half away from zero
        ([10, 20, 30], 20),
        ([1, 1, 2], 1),
        ([2, 2, 3], 2),
    ],
)
def test_mean_int_table(values: list[int], expected: int | None) -> None:
    assert mean_int(values) == expected


@pytest.mark.parametrize(
    ("value", "floor", "cap", "expected"),
    [
        (50, 0, 100, (50, False, False)),
        (0, 0, 100, (0, False, False)),
        (100, 0, 100, (100, False, False)),
        (-1, 0, 100, (0, True, False)),
        (101, 0, 100, (100, False, True)),
        (-50, -10, -1, (-10, True, False)),
        (5, 5, 5, (5, False, False)),
    ],
)
def test_clamp_int_reports_binding_bound(
    value: int, floor: int, cap: int, expected: tuple[int, bool, bool]
) -> None:
    assert clamp_int(value, floor, cap) == expected


def test_require_bp_bounds_and_positive_variant() -> None:
    assert require_bp(0, "share") == 0
    assert require_bp(10_000, "share") == 10_000
    assert require_bp(1, "share", positive=True) == 1
    for bad in (-1, 10_001):
        with pytest.raises(ValidationError) as exc:
            require_bp(bad, "share")
        assert exc.value.code == "percent_out_of_range"
    with pytest.raises(ValidationError):
        require_bp(0, "share", positive=True)
    with pytest.raises(ValidationError) as exc:
        require_bp(10_001, "share", code="share_too_big", message="share too big")
    assert exc.value.code == "share_too_big"
    assert exc.value.message == "share too big"


def test_optional_bp_and_threshold_and_sign_guards() -> None:
    assert optional_bp(None, "share") is None
    assert optional_bp(2500, "share") == 2500
    with pytest.raises(ValidationError) as exc:
        optional_bp(-1, "share", code="bad_share")
    assert exc.value.code == "bad_share"
    assert require_threshold_bp(1) == 1
    assert require_threshold_bp(10_000) == 10_000
    for bad in (0, -5, 10_001):
        with pytest.raises(ValidationError) as exc:
            require_threshold_bp(bad)
        assert exc.value.code == "bad_threshold"
    assert require_non_negative(0, "count") == 0
    with pytest.raises(ValidationError) as exc:
        require_non_negative(-1, "count")
    assert exc.value.code == "negative_value"
    assert require_positive(1, "count") == 1
    for bad in (0, -1):
        with pytest.raises(ValidationError) as exc:
            require_positive(bad, "count")
        assert exc.value.code == "non_positive_value"


@pytest.mark.parametrize(
    ("current", "base", "cap", "floor", "expected"),
    [
        (1000, 1000, None, None, (0, 0, False, False)),
        (1100, 1000, None, None, (1000, 1000, False, False)),
        (1100, 1000, 500, None, (1000, 500, True, False)),
        (1100, 1000, 1000, None, (1000, 1000, False, False)),
        (900, 1000, None, -500, (-1000, -500, False, True)),
        (900, 1000, None, -1000, (-1000, -1000, False, False)),
        (900, 1000, 500, -500, (-1000, -500, False, True)),
        (2000, 1000, 250, -250, (10_000, 250, True, False)),
    ],
)
def test_escalation_bp_cap_and_floor(
    current: int,
    base: int,
    cap: int | None,
    floor: int | None,
    expected: tuple[int, int, bool, bool],
) -> None:
    assert escalation_bp(current, base, cap, floor) == expected


def test_escalation_bp_refuses_zero_base() -> None:
    with pytest.raises(ValidationError) as exc:
        escalation_bp(100, 0, None, None)
    assert exc.value.code == "non_positive_value"


@pytest.mark.parametrize(
    ("base_cents", "applied_bp", "expected"),
    [
        (10_000, 0, 10_000),
        (10_000, 500, 10_500),
        (10_000, -500, 9500),
        (333, 1000, 366),  # 366.3 rounds down
        (335, 1000, 369),  # 368.5 rounds half up
        (10_000, -10_000, 0),
    ],
)
def test_escalated_cents_table(base_cents: int, applied_bp: int, expected: int) -> None:
    assert escalated_cents(base_cents, applied_bp) == expected


def test_exact_cents_refuses_fractional_results() -> None:
    assert exact_cents(100, 4) == 25
    assert exact_cents(-100, 4) == -25
    assert exact_cents(0, 7) == 0
    with pytest.raises(ValidationError) as exc:
        exact_cents(101, 4, "settlement")
    assert exc.value.code == "fractional_cents"
    assert "settlement" in exc.value.message
    for bad in (0, -4):
        with pytest.raises(ValidationError) as exc:
            exact_cents(100, bad)
        assert exc.value.code == "bad_denominator"


def test_optional_money_blank_means_absent() -> None:
    assert parse_optional_money_cents(None) is None
    assert parse_optional_money_cents("") is None
    assert parse_optional_money_cents("0") == 0  # zero is supplied, not absent
    assert parse_optional_money_cents("12.34") == 1234
    with pytest.raises(ValidationError) as exc:
        parse_optional_money_cents("  ")
    assert exc.value.code == "blank_value"


@pytest.mark.parametrize(
    ("grams", "cents_per_tonne", "expected"),
    [
        (1_000_000, 5000, 5000),
        (500_000, 3, 2),  # 1.5 cents half up
        (499_999, 3, 1),
        (1, 1, 0),
        (0, 5000, 0),
        (-500_000, 3, -2),
    ],
)
def test_mass_value_cents_table(grams: int, cents_per_tonne: int, expected: int) -> None:
    assert mass_value_cents(grams, cents_per_tonne) == expected


def test_energy_value_negative_and_zero_price() -> None:
    price = parse_price_cents_per_kwh("0.10")
    assert energy_value_cents(0, price) == 0
    assert energy_value_cents(1000, 0) == 0
    assert energy_value_cents(-50, price) == -1  # -0.5 cents, half away from zero
    assert energy_value_cents(-49, price) == 0
    assert energy_value_cents(2_400_000, price) == 24_000


def test_clamp_int_inverted_band_refused() -> None:
    with pytest.raises(ValidationError) as caught:
        clamp_int(5, 10, 0)
    assert caught.value.code == "bad_clamp_band"
    # A degenerate single-point band is still a band.
    assert clamp_int(5, 7, 7) == (7, True, False)
    assert clamp_int(9, 7, 7) == (7, False, True)


def test_escalation_bp_inverted_band_refused() -> None:
    with pytest.raises(ValidationError) as caught:
        escalation_bp(110_000, 100_000, -500, 500)
    assert caught.value.code == "bad_escalation_band"
    # Cap equal to floor pins the movement exactly.
    assert escalation_bp(110_000, 100_000, 500, 500) == (1000, 500, True, False)
