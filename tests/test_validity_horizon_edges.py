"""Horizon arithmetic at the edges of the representable calendar.

Report horizons are comparison bounds: ``as_of + within_days`` near
9999-12-31, or with a within-days count larger than the calendar,
used to overflow ``timedelta`` arithmetic and crash the report
instead of classifying everything as inside the horizon.
``validity.horizon_day`` caps the bound at the date range, and the
document review report (the thin report module that builds its
horizon this way) inherits the behaviour end to end.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest

from solvara import document_reports, validity
from solvara.errors import ValidationError
from solvara.store import Store
from tests.conftest import Runner, ok


def test_horizon_day_ordinary_arithmetic() -> None:
    day = date(2026, 3, 11)
    assert validity.horizon_day(day, 0) == day
    assert validity.horizon_day(day, 30) == date(2026, 4, 10)
    assert validity.horizon_day(day, -11) == date(2026, 2, 28)
    assert validity.horizon_day(date(2028, 2, 28), 1) == date(2028, 2, 29)
    assert validity.horizon_day(date(2026, 12, 31), 1) == date(2027, 1, 1)


def test_horizon_day_caps_at_calendar_edges() -> None:
    assert validity.horizon_day(date.max, 1) == date.max
    assert validity.horizon_day(date.max, 90) == date.max
    assert validity.horizon_day(date(9999, 12, 1), 90) == date.max
    assert validity.horizon_day(date(2026, 1, 1), 10**12) == date.max
    assert validity.horizon_day(date.min, -1) == date.min
    assert validity.horizon_day(date(1, 1, 15), -90) == date.min
    assert validity.horizon_day(date(2026, 1, 1), -(10**12)) == date.min
    # Exactly reaching the edge is the edge, one day short is not.
    span = (date.max - date(2026, 1, 1)).days
    assert validity.horizon_day(date(2026, 1, 1), span) == date.max
    assert validity.horizon_day(date(2026, 1, 1), span - 1) == date.max - timedelta(days=1)


def test_expiry_class_at_calendar_edge() -> None:
    as_of = date(9999, 12, 30)
    assert validity.expiry_class(date.max, as_of, 90) == "expiring"
    assert validity.expiry_class(date.max, as_of, 0) == "current"
    assert validity.expiry_class(date.max, as_of, 10**9) == "expiring"
    assert validity.expiry_class(as_of, as_of, 90) == "lapsed"
    assert validity.expiry_class(None, as_of, 90) == "open_ended"
    # Ordinary classification is unchanged.
    assert validity.expiry_class(date(2026, 4, 10), date(2026, 3, 11), 30) == "expiring"
    assert validity.expiry_class(date(2026, 4, 11), date(2026, 3, 11), 30) == "current"
    assert validity.expiry_class(date(2026, 3, 11), date(2026, 3, 11), 30) == "lapsed"


def test_notice_deadline_caps_instead_of_overflowing() -> None:
    assert validity.notice_deadline(date(2029, 1, 1), 180) == date(2028, 7, 5)
    assert validity.notice_deadline(date(2029, 1, 1), 0) == date(2029, 1, 1)
    assert validity.notice_deadline(date.min, 90) == date.min
    assert validity.notice_deadline(date(2026, 1, 1), 10**12) == date.min


def test_window_helpers_still_refuse_bad_input() -> None:
    with pytest.raises(ValidationError) as caught:
        validity.require_window(date(2026, 1, 1), date(2026, 1, 1), "lease")
    assert caught.value.code == "bad_period"
    with pytest.raises(ValidationError) as negative:
        validity.require_within_days(-1)
    assert negative.value.code == "negative_value"
    with pytest.raises(ValidationError) as capped:
        validity.require_within_days(366, max_days=365)
    assert capped.value.code == "days_out_of_range"
    assert validity.require_within_days(365, max_days=365) == 365
    assert validity.in_window(date(2026, 1, 1), None, date(9999, 12, 31)) is True
    assert validity.in_window(date(2026, 1, 1), date(2027, 1, 1), date(2027, 1, 1)) is False
    assert validity.days_until(None, date(2026, 1, 1)) is None
    assert validity.days_until(date(2026, 1, 11), date(2026, 1, 1)) == 10


def test_age_buckets_and_completed_years_boundaries() -> None:
    assert [validity.age_bucket(days) for days in (0, 30, 31, 60, 61, 90, 91)] == [
        "0-30",
        "0-30",
        "31-60",
        "31-60",
        "61-90",
        "61-90",
        "91+",
    ]
    assert validity.completed_years(date(2026, 1, 31), date(2027, 1, 30)) == 0
    assert validity.completed_years(date(2026, 1, 31), date(2027, 1, 31)) == 1
    assert validity.completed_years(date(2028, 2, 29), date(2029, 2, 28)) == 1
    assert validity.completed_years(date(2027, 1, 1), date(2026, 1, 1)) == 0


def _approved_doc(run: Runner, code: str, review: str) -> None:
    ok(
        run,
        f"document add {code} --revision 1 --kind manual"
        f" --title {code}Title --review-due-on {review}",
    )
    ok(
        run,
        f"document approve {code} --revision 1 --effective-on 2025-01-01",
        actor="doc.controller",
    )


def test_review_report_horizon_at_calendar_edge(seeded: Runner, db_path: Path) -> None:
    _approved_doc(seeded, "DOC-FAR", "9999-12-31")
    _approved_doc(seeded, "DOC-NEAR", "9999-12-15")
    with Store(db_path) as store:
        # As-of near the calendar edge with a 90-day horizon: the
        # bound caps at date.max, so both documents are due soon
        # rather than the report crashing on timedelta overflow.
        report = document_reports.review_report(store, as_of="9999-12-01", within_days=90)
        huge = document_reports.review_report(store, as_of="2026-01-01", within_days=10**12)
    assert [row["code"] for row in report["due_soon"]] == ["DOC-NEAR", "DOC-FAR"]
    assert report["overdue_count"] == 0
    assert report["approved_count"] == 2
    # A within-days count larger than the calendar behaves the same.
    assert [row["code"] for row in huge["due_soon"]] == ["DOC-NEAR", "DOC-FAR"]
    assert huge["within_days"] == 10**12


def test_review_report_still_validates_inputs(seeded: Runner, db_path: Path) -> None:
    with Store(db_path) as store:
        with pytest.raises(ValidationError) as negative:
            document_reports.review_report(store, as_of="2026-01-01", within_days=-5)
        with pytest.raises(ValidationError) as bad_day:
            document_reports.review_report(store, as_of="01-01-2026")
    assert negative.value.code == "negative_value"
    assert bad_day.value.code == "bad_date"
