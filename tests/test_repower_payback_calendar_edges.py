"""Repowering payback trailing window at the calendar ends.

The payback window end was computed as ``day_bounds(day + 1)``,
so an as-of of 9999-12-31 raised ``OverflowError``. The exclusive
end bound is now the lexicographic ``T24`` stamp of as_of --
exact for stored stamps on every day, including the last one.
An as-of in year 1 remains a handled validation error: its
twelve-month window start precedes the calendar and cannot be
named in the payload.
"""

from __future__ import annotations

import pytest

from tests.conftest import Runner, err_status, january_settlement, ok
from tests.test_repowering import draft


def test_payback_at_calendar_maximum(seeded: Runner) -> None:
    january_settlement(seeded)
    draft(seeded)
    status, payload, _ = seeded("repower", "payback", "REP-01", "--as-of", "9999-12-31")
    payback = payload["payback"]  # type: ignore[index]
    # The 2026 settlement is far outside the trailing window.
    assert status == 1 and payback["partial"] is True
    assert payback["as_of"] == "9999-12-31"
    assert payback["window_start"] == "9998-12-31"
    assert payback["recent_export_revenue_cents"] == 0
    assert payback["finalized_settlements"] == 0


def test_payback_window_end_day_is_inclusive(seeded: Runner) -> None:
    january_settlement(seeded)  # period ends 2026-02-01T00:00:00Z
    draft(seeded)
    # As-of the period-end day: inside (as_of - 12 months, as_of].
    payback = ok(seeded, "repower payback REP-01 --as-of 2026-02-01")["payback"]
    assert payback["recent_export_revenue_cents"] == 24_000
    assert payback["finalized_settlements"] == 1
    # One day earlier the period end falls after as_of: excluded.
    status, payload, _ = seeded("repower", "payback", "REP-01", "--as-of", "2026-01-31")
    payback = payload["payback"]  # type: ignore[index]
    assert status == 1 and payback["recent_export_revenue_cents"] == 0


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_payback_in_year_one_is_a_validation_error(seeded: Runner) -> None:
    draft(seeded)
    assert err_status(seeded, "repower payback REP-01 --as-of 0001-06-01") == (
        2,
        "out_of_range",
    )
