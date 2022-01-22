import pytest

from solvara.errors import ValidationError
from solvara.units import (
    energy_value_cents,
    format_bp,
    format_cents,
    format_kwh,
    parse_energy_wh,
    parse_money_cents,
    parse_power_w,
    parse_price_cents_per_kwh,
    ratio_bp,
)


def test_money_parsing_is_exact() -> None:
    assert parse_money_cents("12.34") == 1234
    assert parse_money_cents("-0.05") == -5
    assert parse_money_cents("7") == 700
    with pytest.raises(ValidationError) as exc:
        parse_money_cents("1.234")
    assert exc.value.code == "fractional_unit"
    assert exc.value.exit_status == 2


@pytest.mark.parametrize("bad", ["", "abc", "NaN", "Infinity", "1,000.00"])
def test_money_parsing_refuses_garbage(bad: str) -> None:
    with pytest.raises(ValidationError):
        parse_money_cents(bad)


def test_energy_and_power_parsing() -> None:
    assert parse_energy_wh("1.250") == 1250
    assert parse_power_w("499.5") == 499500
    with pytest.raises(ValidationError):
        parse_energy_wh("0.0001")


def test_formatting() -> None:
    assert format_cents(1234) == "12.34"
    assert format_cents(-5) == "-0.05"
    assert format_kwh(1250) == "1.250"
    assert format_bp(4321) == "43.21%"
    assert format_bp(None) == "n/a"


def test_ratio_bp_half_up_and_zero_denominator() -> None:
    assert ratio_bp(1, 3) == 3333
    assert ratio_bp(2, 3) == 6667
    assert ratio_bp(5, 0) is None


def test_energy_value_rounds_half_up_once() -> None:
    price = parse_price_cents_per_kwh("0.10")  # 10 cents per kWh
    assert price == 10_000_000
    assert energy_value_cents(1000, price) == 10
    assert energy_value_cents(1500, price) == 15
    assert energy_value_cents(50, price) == 1  # 0.5 cents rounds up
    assert energy_value_cents(49, price) == 0
