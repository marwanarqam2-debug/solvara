"""Lease report depth: rent buckets and notice-deadline horizons.

``lease_reports`` is where derived rent state becomes money totals,
so the boundaries matter: rent due today is due but not overdue, a
partial payment reports only its outstanding remainder, paid and
waived periods vanish from every bucket, and the expiry horizon
includes a deadline landing exactly on its last day. Suspended
leases still report; draft leases never do.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from solvara import lease_reports
from solvara.errors import ValidationError
from solvara.store import Store
from tests.conftest import Runner, active_lease, add_lease, add_second_site, ok


def _scheduled(run: Runner, code: str = "LSE-01", **over: str | None) -> None:
    active_lease(run, code, **over)
    ok(run, f"lease schedule {code}")


def _rent_seed(run: Runner) -> None:
    # SITE-01: 1000/month Jan-May 2026. January paid in full, February
    # part-paid (750 outstanding), March due on the as-of day.
    _scheduled(
        run,
        **{"--ends-on": "2026-06-01", "--escalation-percent": "0"},
    )
    ok(run, "lease pay LSE-01-260101 --amount-usd 1000 --on 2026-01-01")
    ok(run, "lease pay LSE-01-260201 --amount-usd 250 --on 2026-02-03")
    # SITE-02: 500/month Jan-Mar. January waived by a second person,
    # February untouched, March due on the as-of day.
    add_second_site(run)
    _scheduled(
        run,
        "LSE-02",
        **{
            "--site": "SITE-02",
            "--parcel": "P-2",
            "--ends-on": "2026-04-01",
            "--annual-rent-usd": "6000",
            "--escalation-percent": "0",
        },
    )
    ok(run, "lease waive LSE-02-260101 --reason DroughtRelief", actor="finance.lead")


def test_rent_report_due_today_partial_and_waived(seeded: Runner, db_path: Path) -> None:
    _rent_seed(seeded)
    with Store(db_path) as store:
        report = lease_reports.rent_report(store, as_of="2026-03-01")
    # Due: Feb remainder 750 + Mar 1000 (SITE-01), Feb 500 + Mar 500
    # (SITE-02). March rent is due today, so it is not overdue yet.
    assert report["due_cents"] == 275_000
    assert report["overdue_cents"] == 125_000
    assert report["upcoming_cents"] == 200_000  # April + May at SITE-01
    assert report["overdue_count"] == 2
    assert [row["code"] for row in report["overdue"]] == [
        "LSE-01-260201",
        "LSE-02-260201",
    ]
    assert report["overdue"][0]["outstanding_cents"] == 75_000
    assert report["overdue"][0]["paid_cents"] == 25_000
    assert report["by_site"] == [
        {
            "site": "SITE-01",
            "due_cents": 175_000,
            "overdue_cents": 75_000,
            "upcoming_cents": 200_000,
            "overdue_payments": 1,
        },
        {
            "site": "SITE-02",
            "due_cents": 100_000,
            "overdue_cents": 50_000,
            "upcoming_cents": 0,
            "overdue_payments": 1,
        },
    ]
    assert report["site"] is None and report["as_of"] == "2026-03-01"


def test_rent_report_site_filter_and_before_first_due(seeded: Runner, db_path: Path) -> None:
    _rent_seed(seeded)
    with Store(db_path) as store:
        south = lease_reports.rent_report(store, as_of="2026-03-01", site_code="SITE-02")
        before = lease_reports.rent_report(store, as_of="2025-12-31")
        with pytest.raises(ValidationError) as bad_day:
            lease_reports.rent_report(store, as_of="01-03-2026")
    assert south["site"] == "SITE-02"
    assert south["due_cents"] == 100_000 and south["upcoming_cents"] == 0
    assert [row["site"] for row in south["by_site"]] == ["SITE-02"]
    # Before anything falls due every open balance is upcoming; the
    # paid January and waived January are already closed and excluded
    # even though their due dates are still in the future.
    assert before["due_cents"] == 0 and before["overdue_count"] == 0
    assert before["upcoming_cents"] == 475_000
    assert bad_day.value.code == "bad_date"


def test_rent_report_empty_when_nothing_scheduled(run: Runner, db_path: Path) -> None:
    ok(run, "init")
    with Store(db_path) as store:
        report = lease_reports.rent_report(store, as_of="2026-03-01")
    assert report["due_cents"] == report["overdue_cents"] == 0
    assert report["upcoming_cents"] == 0 and report["by_site"] == []
    assert report["overdue"] == [] and report["overdue_count"] == 0


def _expiry_seed(run: Runner) -> None:
    # As-of 2026-06-01 with a 180-day horizon ends 2026-11-28.
    cases = [
        # code, parcel, ends, notice days
        ("LSE-A", "P-A", "2026-11-28", "0"),  # deadline on the horizon day
        ("LSE-B", "P-B", "2026-11-29", "0"),  # one day beyond the horizon
        ("LSE-C", "P-C", "2026-08-01", "61"),  # deadline exactly as-of
        ("LSE-D", "P-D", "2026-06-01", "30"),  # ends on as-of: lapsed
        ("LSE-E", "P-E", "2026-07-01", "30"),  # suspended, deadline as-of
    ]
    for code, parcel, ends, notice in cases:
        over: dict[str, str | None] = {
            "--parcel": parcel,
            "--ends-on": ends,
            "--notice-days": notice,
            "--escalation-percent": "0",
        }
        if code == "LSE-C":
            # Two whole anniversaries by as-of at 10% compound: the
            # report prices the current year, not the starting rent.
            over.update(
                {
                    "--starts-on": "2024-06-01",
                    "--annual-rent-usd": "10000",
                    "--escalation-percent": "10",
                }
            )
        active_lease(run, code, **over)
    ok(run, "lease status LSE-E suspended")
    # A draft lease inside the horizon is not a live obligation yet.
    add_lease(
        run,
        "LSE-DRAFT",
        **{"--parcel": "P-F", "--ends-on": "2026-07-15", "--notice-days": "30"},
    )


def test_expiry_report_horizon_notice_and_lapsed_boundaries(seeded: Runner, db_path: Path) -> None:
    _expiry_seed(seeded)
    with Store(db_path) as store:
        report = lease_reports.expiry_report(store, as_of="2026-06-01", within_days=180)
        wider = lease_reports.expiry_report(store, as_of="2026-06-01", within_days=181)
    # Ordered by end date; LSE-B and the draft stay out at 180 days.
    assert [row["lease"] for row in report["leases"]] == [
        "LSE-D",
        "LSE-E",
        "LSE-C",
        "LSE-A",
    ]
    assert report["count"] == 4
    assert report["notice_due_count"] == 2  # LSE-E and LSE-C
    assert report["lapsed_count"] == 1  # LSE-D only
    by_code = {row["lease"]: row for row in report["leases"]}
    assert by_code["LSE-D"]["lapsed"] is True
    assert by_code["LSE-D"]["notice_due"] is False  # end reached, not notice
    assert by_code["LSE-D"]["days_to_end"] == 0
    assert by_code["LSE-E"]["status"] == "suspended"
    assert by_code["LSE-E"]["notice_deadline"] == "2026-06-01"
    assert by_code["LSE-E"]["notice_due"] is True
    assert by_code["LSE-C"]["notice_deadline"] == "2026-06-01"
    assert by_code["LSE-C"]["days_to_end"] == 61
    assert by_code["LSE-C"]["current_annual_rent_cents"] == 1_210_000
    assert by_code["LSE-A"]["notice_deadline"] == "2026-11-28"
    assert by_code["LSE-A"]["notice_due"] is False
    assert by_code["LSE-A"]["renewal_option"] is False
    # One more horizon day admits exactly LSE-B.
    assert [row["lease"] for row in wider["leases"]][-1] == "LSE-B"
    assert wider["count"] == 5


def test_expiry_report_validation_and_empty(run: Runner, db_path: Path) -> None:
    ok(run, "init")
    with Store(db_path) as store:
        empty = lease_reports.expiry_report(store, as_of="2026-06-01")
        with pytest.raises(ValidationError) as negative:
            lease_reports.expiry_report(store, as_of="2026-06-01", within_days=-1)
    assert empty["count"] == 0 and empty["leases"] == []
    assert empty["within_days"] == 180  # documented default horizon
    assert negative.value.code == "negative_value"
