"""Seeded property and fuzz tests over parsers and CLI input.

Deterministic seeds keep failures reproducible. The contract under
test: parsers either return an exact value or raise the typed
ValidationError — never a traceback, never a silent rounding — and
round-trips through the formatters are identities.
"""

from __future__ import annotations

import random
import string
from datetime import date, timedelta

import pytest

from solvara.errors import ValidationError
from solvara.timeutil import add_months, format_instant, parse_day, parse_instant
from solvara.units import (
    energy_value_cents,
    format_bp,
    format_cents,
    format_kwh,
    half_up_div,
    parse_energy_wh,
    parse_money_cents,
    parse_percent_bp,
    parse_power_w,
    parse_price_cents_per_kwh,
    ratio_bp,
)
from solvara.validate import require_code
from tests.conftest import Runner

PARSERS = (
    parse_money_cents,
    parse_energy_wh,
    parse_power_w,
    parse_price_cents_per_kwh,
    parse_percent_bp,
)


def test_numeric_round_trips() -> None:
    rng = random.Random(20261223)
    for _ in range(500):
        cents = rng.randint(-(10**12), 10**12)
        assert parse_money_cents(format_cents(cents)) == cents
        wh = rng.randint(-(10**12), 10**12)
        assert parse_energy_wh(format_kwh(wh)) == wh
        assert parse_power_w(format_kwh(wh)) == wh
        bp = rng.randint(-100_000, 100_000)
        assert parse_percent_bp(format_bp(bp).removesuffix("%")) == bp


def test_half_up_div_matches_fraction_rounding() -> None:
    rng = random.Random(7)
    for _ in range(1000):
        numerator = rng.randint(-(10**9), 10**9)
        denominator = rng.randint(1, 10**6)
        result = half_up_div(numerator, denominator)
        # Result is the nearest integer, ties away from zero.
        assert abs(result * denominator - numerator) * 2 <= denominator
        if numerator >= 0:
            assert result >= 0
        else:
            assert result <= 0
        assert half_up_div(-numerator, denominator) == -result


def test_ratio_and_energy_value_properties() -> None:
    rng = random.Random(11)
    for _ in range(500):
        part = rng.randint(0, 10**9)
        whole = rng.randint(1, 10**9)
        bp = ratio_bp(part, whole)
        assert bp is not None
        assert abs(bp * whole - part * 10_000) * 2 <= whole
        wh = rng.randint(-(10**9), 10**9)
        price = rng.randint(0, 10**9)
        cents = energy_value_cents(wh, price)
        assert abs(cents * 1_000_000_000 - wh * price) * 2 <= 1_000_000_000
    assert ratio_bp(5, 0) is None
    with pytest.raises(ValidationError):
        ratio_bp(5, -1)


def test_parser_fuzz_only_typed_errors() -> None:
    rng = random.Random(99)
    alphabet = string.printable
    for _ in range(3000):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 24)))
        for parser in PARSERS:
            try:
                value = parser(text)
            except ValidationError:
                continue
            assert isinstance(value, int)
            assert abs(value) <= 9_223_372_036_854_775_807
        for parser in (parse_instant, parse_day, require_code):
            try:
                parser(text)  # type: ignore[operator]
            except ValidationError:
                continue


def test_parser_extreme_inputs() -> None:
    for text in ("1e100000", "1e1000", "-1e1000", "99999999999999999999999", "NaN", "inf"):
        for parser in PARSERS:
            with pytest.raises(ValidationError):
                parser(text)
    for text in ("9999-12-31T23:59:59-23:59", "0001-01-01T00:00:00+23:59"):
        with pytest.raises(ValidationError) as caught:
            parse_instant(text)
        assert caught.value.code == "out_of_range"
    with pytest.raises(ValidationError):
        add_months(date(9999, 12, 31), 1)
    with pytest.raises(ValidationError):
        add_months(date(1, 1, 31), -1)


def test_add_months_anchoring_property() -> None:
    rng = random.Random(3)
    for _ in range(500):
        day = date(rng.randint(100, 9800), rng.randint(1, 12), rng.randint(1, 28))
        months = rng.randint(-240, 240)
        moved = add_months(day, months)
        assert (moved.year * 12 + moved.month) - (day.year * 12 + day.month) == months
        assert moved.day == day.day
        assert add_months(moved, -months) == day
    # Month-end anchoring: no drift across a short month.
    assert add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert add_months(date(2026, 1, 31), 2) == date(2026, 3, 31)
    assert add_months(date(2024, 1, 31), 1) == date(2024, 2, 29)


def test_instant_round_trip() -> None:
    rng = random.Random(5)
    base = date(2000, 1, 1)
    for _ in range(200):
        day = base + timedelta(days=rng.randint(0, 20_000))
        text = f"{day.isoformat()}T{rng.randint(0, 23):02d}:{rng.randint(0, 59):02d}:00Z"
        assert format_instant(parse_instant(text)) == text


def test_cli_fuzz_never_tracebacks(seeded: Runner) -> None:
    rng = random.Random(42)
    templates = [
        ("site", "add", "{v}", "--name", "{v}", "--kind", "{v}", "--grid-limit-kw", "{v}"),
        (
            "asset",
            "add",
            "{v}",
            "--site",
            "SITE-01",
            "--kind",
            "{v}",
            "--name",
            "x",
            "--rated-kw",
            "{v}",
        ),
        (
            "battery",
            "plan",
            "{v}",
            "--asset",
            "BAT-01",
            "--direction",
            "{v}",
            "--starts-at",
            "{v}",
            "--ends-at",
            "{v}",
            "--power-kw",
            "{v}",
            "--initial-soc-percent",
            "{v}",
        ),
        (
            "contract",
            "add",
            "{v}",
            "--site",
            "SITE-01",
            "--counterparty",
            "x",
            "--kind",
            "{v}",
            "--starts-on",
            "{v}",
            "--ends-on",
            "{v}",
        ),
        (
            "forecast",
            "add",
            "{v}",
            "--site",
            "SITE-01",
            "--source",
            "m",
            "--issued-at",
            "{v}",
            "--valid-from",
            "{v}",
            "--valid-to",
            "{v}",
            "--expected-kwh",
            "{v}",
            "--expected-peak-kw",
            "{v}",
            "--confidence-percent",
            "{v}",
        ),
    ]
    alphabet = string.ascii_letters + string.digits + "-.:+eE/ "
    for template in templates:
        for _ in range(40):
            value = "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 20))).strip()
            argv = tuple(value if arg == "{v}" else arg for arg in template)
            try:
                status, payload, text = seeded(*argv)
            except SystemExit as exc:  # argparse rejects choices/flags
                assert exc.code == 2, argv
                continue
            assert status in (0, 1, 2), (argv, text)
            assert "Traceback" not in text
            if status != 0 and isinstance(payload, dict):
                assert "error" in payload
