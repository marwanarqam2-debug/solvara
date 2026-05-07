"""Stored derived due dates are exact or a clean validation error.

Complaint SLA dues, contract payment dues, CSPT/solcast calibration
expiries and purchase expected dates were derived with raw
``timedelta`` arithmetic: a base day near 9999-12-31 raised
``OverflowError`` mid-create instead of refusing the record. They
now share ``timeutil.shifted_day``, which never caps a stored
obligation the way a report horizon caps -- it raises
``out_of_range``. The guarantee-of-origin register's private
``add_months`` copy is gone, so its expiry overflow is the same
clean error instead of a ``ValueError`` from ``date()``.
"""

from __future__ import annotations

from datetime import date

import pytest

from solvara import go_issuances, purchases, timeutil
from solvara.errors import ValidationError
from solvara.timeutil import shifted_day


@pytest.mark.parametrize(
    ("day", "days", "expected"),
    [
        (date(2026, 1, 1), 30, date(2026, 1, 31)),
        (date(2026, 1, 31), -31, date(2025, 12, 31)),
        (date.max, 0, date.max),
        (date.min, 0, date.min),
        (date(9999, 12, 1), 30, date.max),
        (date(1, 1, 31), -30, date.min),
    ],
)
def test_shifted_day_exact_table(day: date, days: int, expected: date) -> None:
    assert shifted_day(day, days) == expected


@pytest.mark.parametrize(
    ("day", "days"),
    [
        (date.max, 1),
        (date.min, -1),
        (date(9999, 12, 1), 31),
        (date(1, 1, 31), -31),
        (date(2026, 1, 1), 10**12),
        (date(2026, 1, 1), -(10**12)),
    ],
)
def test_shifted_day_out_of_range_is_validation_not_overflow(day: date, days: int) -> None:
    with pytest.raises(ValidationError) as caught:
        shifted_day(day, days, "due_on")
    assert caught.value.code == "out_of_range"
    assert "due_on" in str(caught.value)


def test_purchase_expected_on_uses_shared_shift() -> None:
    row = {"ordered_on": "9999-12-01", "supplier_lead_days": 30}
    assert purchases.expected_on(row, []) == date.max  # type: ignore[arg-type]
    row = {"ordered_on": "9999-12-01", "supplier_lead_days": 31}
    with pytest.raises(ValidationError) as caught:
        purchases.expected_on(row, [])  # type: ignore[arg-type]
    assert caught.value.code == "out_of_range"
    assert "expected_on" in str(caught.value)


def test_purchase_expected_on_longest_line_lead_wins() -> None:
    row = {"ordered_on": "2026-01-01", "supplier_lead_days": 5}
    lines = [{"lead_time_days": 10}, {"lead_time_days": 40}]
    assert purchases.expected_on(row, lines) == date(2026, 2, 10)  # type: ignore[arg-type]


def test_go_issuances_shares_add_months() -> None:
    assert go_issuances.add_months is timeutil.add_months
    assert go_issuances.add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    with pytest.raises(ValidationError) as caught:
        go_issuances.add_months(date(9999, 12, 31), 12)
    assert caught.value.code == "out_of_range"
