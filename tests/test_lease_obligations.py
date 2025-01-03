"""Land/lease obligations report: escalation, renewal windows, arrears.

``lease obligations`` joins the narrower rent and expiry reports up,
so the boundaries pinned here are the joins: arrears are due strictly
before the as-of day (due today is not arrears), a notice-window
lease needs a renewal decision but only breaches once it expires
without a successor lease covering the parcel, escalation compounds
exactly and caps at the lease end, and rent whose schedule was never
generated surfaces as a schedule gap instead of hiding. Rollups by
site and landlord must reconcile with the per-lease rows and totals.
"""

from __future__ import annotations

from datetime import date, timedelta
from fractions import Fraction
from pathlib import Path

import pytest

from solvara import lease_reports
from solvara.errors import ValidationError
from solvara.store import Store
from tests.conftest import Runner, active_lease, add_lease, add_second_site, err, ok


def _lease(run: Runner, code: str = "LSE-01", **over: str | None) -> dict:  # type: ignore[type-arg]
    """An active lease with a parcel unique to its code, flat rent."""
    fields: dict[str, str | None] = {"--parcel": f"P-{code}", "--escalation-percent": "0"}
    fields.update(over)
    return active_lease(run, code, **fields)


def _draft(run: Runner, code: str, **over: str | None) -> dict:  # type: ignore[type-arg]
    fields: dict[str, str | None] = {"--parcel": f"P-{code}", "--escalation-percent": "0"}
    fields.update(over)
    return add_lease(run, code, **fields)


def _report(run: Runner, text: str, expect: int = 0) -> dict:  # type: ignore[type-arg]
    status, payload, _ = run(*text.split())
    assert status == expect, (text, payload)
    return payload["obligations_report"]  # type: ignore[index,return-value]


def _one(report: dict, code: str = "LSE-01") -> dict:  # type: ignore[type-arg]
    rows = [row for row in report["leases"] if row["lease"] == code]
    assert len(rows) == 1, report["leases"]
    return rows[0]


def _pay(run: Runner, code: str, due: str, amount: str) -> None:
    payment = f"{code}-{due[2:].replace('-', '')}"
    ok(run, f"lease pay {payment} --amount-usd {amount} --on {due}")


def test_empty_database_reports_zero_obligations(run: Runner) -> None:
    ok(run, "init")
    report = _report(run, "lease obligations --as-of 2026-03-15")
    assert report["as_of"] == "2026-03-15"
    assert report["site"] is None and report["landlord"] is None
    assert report["within_days"] == 365
    assert report["horizon_on"] == "2027-03-15"
    assert report["lease_count"] == 0
    assert report["live_lease_count"] == 0
    assert report["phase_counts"] == {}
    assert report["status_counts"] == {}
    assert report["area_m2"] == 0
    assert report["base_annual_rent_cents"] == 0
    assert report["current_annual_rent_cents"] == 0
    assert report["arrears_cents"] == 0
    assert report["arrears_lease_count"] == 0
    assert report["arrears_payments"] == 0
    assert report["due_today_cents"] == 0
    assert report["upcoming_cents"] == 0
    assert report["paid_cents"] == 0
    assert report["waived_cents"] == 0
    assert report["expired_without_renewal_count"] == 0
    assert report["notice_due_count"] == 0
    assert report["renewal_needed_count"] == 0
    assert report["renewal_covered_count"] == 0
    assert report["expiring_within_count"] == 0
    assert report["schedule_gap_due_count"] == 0
    assert report["schedule_gap_due_cents"] == 0
    assert report["breach_count"] == 0
    assert report["breach"] is False
    assert report["earliest_notice_deadline"] is None
    assert report["earliest_expiry_on"] is None
    assert report["next_escalation"] is None
    assert report["by_site"] == []
    assert report["by_landlord"] == []
    assert report["leases"] == []


def test_seeded_site_without_leases_is_not_a_breach(seeded: Runner) -> None:
    report = _report(seeded, "lease obligations --as-of 2026-03-15 --site SITE-01")
    assert report["site"] == "SITE-01"
    assert report["lease_count"] == 0
    assert report["breach"] is False


def test_current_lease_without_schedule_surfaces_gap_not_arrears(
    seeded: Runner,
) -> None:
    _lease(seeded)
    report = _report(seeded, "lease obligations --as-of 2026-03-15")
    row = _one(report)
    assert row["site"] == "SITE-01"
    assert row["landlord"] == "AcmeFarms"
    assert row["parcel_ref"] == "P-LSE-01"
    assert row["status"] == "active"
    assert row["phase"] == "current"
    assert row["starts_on"] == "2026-01-01"
    assert row["ends_on"] == "2029-01-01"
    assert row["area_m2"] == 50000
    assert row["payment_frequency"] == "monthly"
    assert row["notice_period_days"] == 180
    # 2029-01-01 minus 180 days.
    assert row["notice_deadline"] == "2028-07-05"
    assert row["days_to_notice_deadline"] == (date(2028, 7, 5) - date(2026, 3, 15)).days
    assert row["days_to_end"] == (date(2029, 1, 1) - date(2026, 3, 15)).days
    assert row["notice_due"] is False
    assert row["notice_deadline_within_horizon"] is False
    assert row["expires_within_horizon"] is False
    assert row["renewal_option"] is False
    assert row["renewal_covered"] is False
    assert row["successor_lease"] is None
    assert row["successor_status"] is None
    assert row["successor_starts_on"] is None
    assert row["successor_gap_days"] is None
    assert row["renewal_needed"] is False
    assert row["expired_without_renewal"] is False
    assert row["base_annual_rent_cents"] == 1_200_000
    assert row["current_annual_rent_cents"] == 1_200_000
    assert row["final_annual_rent_cents"] == 1_200_000
    assert row["rent_escalation_bp"] == 0
    assert row["escalation_years_elapsed"] == 0
    assert row["escalation_uplift_cents"] == 0
    assert row["next_escalation_on"] is None
    assert row["next_annual_rent_cents"] is None
    assert row["next_escalation_increase_cents"] is None
    assert row["days_to_next_escalation"] is None
    # 1,200,000 cents over 50,000 m2 is exactly 24 cents per m2.
    assert row["rent_cents_per_m2_milli"] == 24_000
    # Nothing generated: no arrears can be seen, but the gap names
    # the three monthly periods already due (Jan-Mar at 1000).
    assert row["payments_count"] == 0
    assert row["arrears_cents"] == 0
    assert row["due_today_cents"] == 0
    assert row["upcoming_cents"] == 0
    assert row["expected_period_count"] == 36
    assert row["expected_total_cents"] == 3_600_000
    assert row["generated_period_count"] == 0
    assert row["schedule_gap_count"] == 36
    assert row["schedule_gap_cents"] == 3_600_000
    assert row["schedule_gap_due_count"] == 3
    assert row["schedule_gap_due_cents"] == 300_000
    assert row["breach"] is False
    assert row["breach_reasons"] == []
    assert report["lease_count"] == 1
    assert report["live_lease_count"] == 1
    assert report["phase_counts"] == {"current": 1}
    assert report["status_counts"] == {"active": 1}
    assert report["schedule_gap_due_cents"] == 300_000
    assert report["earliest_notice_deadline"] == "2028-07-05"
    assert report["earliest_expiry_on"] == "2029-01-01"
    assert report["next_escalation"] is None


def test_escalation_compounds_and_next_step_is_priced(seeded: Runner) -> None:
    _lease(
        seeded,
        **{
            "--starts-on": "2024-01-01",
            "--ends-on": "2028-01-01",
            "--escalation-percent": "10",
        },
    )
    report = _report(seeded, "lease obligations --as-of 2026-06-01")
    row = _one(report)
    assert row["escalation_years_elapsed"] == 2
    # 12000 * 1.1^2 = 14520 exactly; uplift is measured from base.
    assert row["current_annual_rent_cents"] == 1_452_000
    assert row["escalation_uplift_cents"] == 252_000
    # Four anniversaries are reached by the 2028-01-01 end.
    assert row["final_annual_rent_cents"] == 1_756_920
    assert row["final_escalation_uplift_cents"] == 556_920
    assert row["next_escalation_on"] == "2027-01-01"
    assert row["days_to_next_escalation"] == (date(2027, 1, 1) - date(2026, 6, 1)).days
    assert row["next_annual_rent_cents"] == 1_597_200
    assert row["next_escalation_increase_cents"] == 145_200
    assert report["current_annual_rent_cents"] == 1_452_000
    assert report["base_annual_rent_cents"] == 1_200_000
    assert report["next_escalation"] == {
        "lease": "LSE-01",
        "on": "2027-01-01",
        "increase_cents": 145_200,
        "next_annual_rent_cents": 1_597_200,
    }


def test_escalation_anniversary_on_end_date_is_not_a_next_step(
    seeded: Runner,
) -> None:
    _lease(
        seeded,
        **{
            "--starts-on": "2024-01-01",
            "--ends-on": "2027-01-01",
            "--escalation-percent": "10",
        },
    )
    row = _one(_report(seeded, "lease obligations --as-of 2026-06-01"))
    assert row["current_annual_rent_cents"] == 1_452_000
    # The 2027 anniversary is the end itself: no period is charged
    # at that rent, so there is no next escalation to price.
    assert row["next_escalation_on"] is None
    assert row["next_annual_rent_cents"] is None
    assert row["final_annual_rent_cents"] == 1_597_200


def test_not_started_lease_prices_base_rent_and_first_escalation(
    seeded: Runner,
) -> None:
    _lease(
        seeded,
        **{
            "--starts-on": "2027-01-01",
            "--ends-on": "2030-01-01",
            "--escalation-percent": "5",
        },
    )
    report = _report(seeded, "lease obligations --as-of 2026-06-01")
    row = _one(report)
    assert row["phase"] == "not_started"
    assert row["escalation_years_elapsed"] == 0
    assert row["current_annual_rent_cents"] == 1_200_000
    assert row["next_escalation_on"] == "2028-01-01"
    assert row["next_annual_rent_cents"] == 1_260_000
    assert row["next_escalation_increase_cents"] == 60_000
    assert row["days_to_end"] > 0
    assert row["notice_due"] is False
    assert row["renewal_needed"] is False
    assert row["schedule_gap_due_count"] == 0
    assert row["schedule_gap_count"] == 36
    assert report["phase_counts"] == {"not_started": 1}
    assert report["breach"] is False


_ANNIVERSARY_CASES = [
    ("2025-12-31", 0, 1_200_000, "2026-01-01"),
    ("2026-01-01", 1, 1_320_000, "2027-01-01"),
    ("2026-01-02", 1, 1_320_000, "2027-01-01"),
    ("2026-12-31", 1, 1_320_000, "2027-01-01"),
    ("2027-01-01", 2, 1_452_000, "2028-01-01"),
    ("2027-06-30", 2, 1_452_000, "2028-01-01"),
    ("2028-01-01", 3, 1_597_200, None),
    ("2028-05-31", 3, 1_597_200, None),
]

_LEAP_CASES = [
    ("2025-02-27", 0, 1_200_000, "2025-02-28"),
    ("2025-02-28", 1, 1_320_000, "2026-02-28"),
    ("2026-02-27", 1, 1_320_000, "2026-02-28"),
    ("2026-02-28", 2, 1_452_000, "2027-02-28"),
    ("2028-02-28", 3, 1_597_200, "2028-02-29"),
    ("2028-02-29", 4, 1_756_920, None),
]


def test_escalation_anniversary_boundaries(seeded: Runner) -> None:
    _lease(
        seeded,
        **{
            "--starts-on": "2025-01-01",
            "--ends-on": "2028-06-01",
            "--escalation-percent": "10",
        },
    )
    for as_of, years, current, next_on in _ANNIVERSARY_CASES:
        row = _one(_report(seeded, f"lease obligations --as-of {as_of}"))
        assert row["escalation_years_elapsed"] == years, as_of
        assert row["current_annual_rent_cents"] == current, as_of
        assert row["next_escalation_on"] == next_on, as_of


def test_leap_day_start_escalates_on_clamped_anniversary(
    seeded: Runner,
) -> None:
    _lease(
        seeded,
        **{
            "--starts-on": "2024-02-29",
            "--ends-on": "2028-06-01",
            "--escalation-percent": "10",
        },
    )
    for as_of, years, current, next_on in _LEAP_CASES:
        row = _one(_report(seeded, f"lease obligations --as-of {as_of}"))
        assert row["escalation_years_elapsed"] == years, as_of
        assert row["current_annual_rent_cents"] == current, as_of
        assert row["next_escalation_on"] == next_on, as_of


def test_arrears_buckets_partial_paid_waived_and_due_today(
    seeded: Runner,
) -> None:
    # 1000/month Jan-May 2026: Jan paid, Feb part-paid, Mar due on
    # the as-of day, Apr-May upcoming.
    _lease(seeded, **{"--ends-on": "2026-06-01"})
    ok(seeded, "lease schedule LSE-01")
    _pay(seeded, "LSE-01", "2026-01-01", "1000")
    _pay(seeded, "LSE-01", "2026-02-01", "250")
    report = _report(seeded, "lease obligations --as-of 2026-03-01", expect=1)
    row = _one(report)
    assert row["payments_count"] == 5
    assert row["open_payments_count"] == 4
    assert row["scheduled_total_cents"] == 500_000
    assert row["paid_cents"] == 125_000
    assert row["waived_cents"] == 0
    assert row["arrears_cents"] == 75_000
    assert row["arrears_payments"] == 1
    assert row["arrears_partial_payments"] == 1
    assert row["oldest_arrears_due_on"] == "2026-02-01"
    assert row["max_days_overdue"] == 28
    assert row["due_today_cents"] == 100_000
    assert row["due_today_payments"] == 1
    assert row["upcoming_cents"] == 200_000
    assert row["upcoming_payments"] == 2
    assert row["earliest_open_due_on"] == "2026-02-01"
    assert row["first_upcoming_due_on"] == "2026-04-01"
    assert row["schedule_gap_count"] == 0
    assert row["breach"] is True
    assert row["breach_reasons"] == ["arrears"]
    assert report["arrears_cents"] == 75_000
    assert report["arrears_lease_count"] == 1
    assert report["arrears_payments"] == 1
    assert report["due_today_cents"] == 100_000
    assert report["upcoming_cents"] == 200_000
    assert report["paid_cents"] == 125_000
    assert report["breach_count"] == 1
    assert report["breach"] is True


def test_rent_due_today_alone_is_not_arrears_or_breach(seeded: Runner) -> None:
    _lease(seeded, **{"--ends-on": "2026-06-01"})
    ok(seeded, "lease schedule LSE-01")
    _pay(seeded, "LSE-01", "2026-01-01", "1000")
    _pay(seeded, "LSE-01", "2026-02-01", "1000")
    report = _report(seeded, "lease obligations --as-of 2026-03-01")
    row = _one(report)
    assert row["arrears_cents"] == 0
    assert row["arrears_payments"] == 0
    assert row["oldest_arrears_due_on"] is None
    assert row["max_days_overdue"] == 0
    assert row["due_today_cents"] == 100_000
    assert row["breach"] is False
    assert report["breach"] is False
    # One day later the same unpaid March rent is arrears.
    later = _report(seeded, "lease obligations --as-of 2026-03-02", expect=1)
    assert _one(later)["arrears_cents"] == 100_000
    assert _one(later)["max_days_overdue"] == 1
    assert _one(later)["due_today_cents"] == 0


def test_paying_arrears_clears_the_breach(seeded: Runner) -> None:
    _lease(seeded, **{"--ends-on": "2026-06-01"})
    ok(seeded, "lease schedule LSE-01")
    before = _report(seeded, "lease obligations --as-of 2026-03-15", expect=1)
    assert _one(before)["arrears_cents"] == 300_000
    assert _one(before)["arrears_payments"] == 3
    assert _one(before)["oldest_arrears_due_on"] == "2026-01-01"
    assert _one(before)["max_days_overdue"] == 73
    for due in ("2026-01-01", "2026-02-01", "2026-03-01"):
        _pay(seeded, "LSE-01", due, "1000")
    after = _report(seeded, "lease obligations --as-of 2026-03-15")
    assert _one(after)["arrears_cents"] == 0
    assert _one(after)["paid_cents"] == 300_000
    assert _one(after)["upcoming_cents"] == 200_000
    assert after["breach"] is False


def test_waived_rent_leaves_arrears_and_counts_as_waived(
    seeded: Runner,
) -> None:
    _lease(seeded, **{"--ends-on": "2026-04-01"})
    ok(seeded, "lease schedule LSE-01")
    ok(
        seeded,
        "lease waive LSE-01-260101 --reason DroughtRelief",
        actor="finance.lead",
    )
    _pay(seeded, "LSE-01", "2026-02-01", "1000")
    report = _report(seeded, "lease obligations --as-of 2026-03-01")
    row = _one(report)
    assert row["waived_cents"] == 100_000
    assert row["paid_cents"] == 100_000
    assert row["arrears_cents"] == 100_000 - 100_000
    assert row["due_today_cents"] == 100_000
    assert row["upcoming_cents"] == 0
    assert row["open_payments_count"] == 1
    assert report["waived_cents"] == 100_000
    assert report["breach"] is False


def test_notice_window_boundary_needs_renewal_but_does_not_breach(
    seeded: Runner,
) -> None:
    # Ends 2026-08-01 with 61 notice days: deadline 2026-06-01.
    _lease(
        seeded,
        **{
            "--starts-on": "2024-06-01",
            "--ends-on": "2026-08-01",
            "--notice-days": "61",
        },
    )
    before = _one(_report(seeded, "lease obligations --as-of 2026-05-31"))
    assert before["notice_deadline"] == "2026-06-01"
    assert before["days_to_notice_deadline"] == 1
    assert before["phase"] == "current"
    assert before["notice_due"] is False
    assert before["renewal_needed"] is False
    on_day = _report(seeded, "lease obligations --as-of 2026-06-01")
    row = _one(on_day)
    assert row["days_to_notice_deadline"] == 0
    assert row["days_to_end"] == 61
    assert row["phase"] == "notice_window"
    assert row["notice_due"] is True
    assert row["renewal_needed"] is True
    assert row["expired_without_renewal"] is False
    assert row["breach"] is False
    assert on_day["notice_due_count"] == 1
    assert on_day["renewal_needed_count"] == 1
    assert on_day["breach"] is False
    # The deadline is no longer an upcoming deadline once reached.
    assert on_day["earliest_notice_deadline"] == "2026-06-01"
    after = _one(_report(seeded, "lease obligations --as-of 2026-06-02"))
    assert after["days_to_notice_deadline"] == -1
    assert after["phase"] == "notice_window"


def test_lapsed_active_lease_breaches_on_its_end_date(seeded: Runner) -> None:
    _lease(seeded, **{"--ends-on": "2026-06-01", "--notice-days": "30"})
    day_before = _one(_report(seeded, "lease obligations --as-of 2026-05-31"))
    assert day_before["phase"] == "notice_window"
    assert day_before["days_to_end"] == 1
    assert day_before["expired_without_renewal"] is False
    report = _report(seeded, "lease obligations --as-of 2026-06-01", expect=1)
    row = _one(report)
    assert row["status"] == "active"
    assert row["phase"] == "lapsed"
    assert row["days_to_end"] == 0
    assert row["notice_due"] is False
    assert row["renewal_needed"] is True
    assert row["expired_without_renewal"] is True
    assert row["expires_within_horizon"] is True
    assert row["breach"] is True
    assert row["breach_reasons"] == ["expired_without_renewal"]
    assert report["expired_without_renewal_count"] == 1
    assert report["phase_counts"] == {"lapsed": 1}
    assert report["earliest_expiry_on"] == "2026-06-01"
    later = _report(seeded, "lease obligations --as-of 2026-09-01", expect=1)
    assert _one(later)["days_to_end"] == -92
    assert _one(later)["expires_within_horizon"] is False
    assert later["earliest_expiry_on"] is None
    assert later["earliest_notice_deadline"] is None


def test_expired_lease_breaches_and_leaves_live_totals(seeded: Runner) -> None:
    _lease(
        seeded,
        **{
            "--starts-on": "2024-01-01",
            "--ends-on": "2026-01-01",
            "--escalation-percent": "10",
        },
    )
    ok(seeded, "lease schedule LSE-01")
    ok(seeded, "lease status LSE-01 expired --on 2026-01-01")
    report = _report(seeded, "lease obligations --as-of 2026-06-01", expect=1)
    row = _one(report)
    assert row["status"] == "expired"
    assert row["phase"] == "expired"
    # Current rent caps at the end: two anniversaries by 2026-01-01.
    assert row["escalation_years_elapsed"] == 2
    assert row["current_annual_rent_cents"] == 1_452_000
    assert row["final_annual_rent_cents"] == 1_452_000
    assert row["next_escalation_on"] is None
    # Every generated period is unpaid and past due.
    assert row["arrears_payments"] == 24
    assert row["arrears_cents"] == 12 * 100_000 + 12 * 110_000
    assert row["breach_reasons"] == ["expired_without_renewal", "arrears"]
    # Live totals exclude the expired lease; arrears still count.
    assert report["lease_count"] == 1
    assert report["live_lease_count"] == 0
    assert report["area_m2"] == 0
    assert report["base_annual_rent_cents"] == 0
    assert report["current_annual_rent_cents"] == 0
    assert report["arrears_cents"] == row["arrears_cents"]
    assert report["status_counts"] == {"expired": 1}
    site = report["by_site"][0]
    assert site["lease_count"] == 1
    assert site["live_lease_count"] == 0
    assert site["current_annual_rent_cents"] == 0
    assert site["arrears_cents"] == row["arrears_cents"]
    assert site["breach_count"] == 1


def test_renewal_successor_covers_expired_lease(seeded: Runner) -> None:
    _lease(
        seeded,
        **{"--ends-on": "2026-06-01", "--notice-days": "30"},
    )
    # The renewal option must be on the lease to exercise it; this
    # lease was created without one, so renewing is refused and the
    # successor below is drafted by hand on the same parcel.
    assert (
        err(
            seeded,
            "lease renew LSE-01 LSE-02 --starts-on 2026-06-01" " --ends-on 2029-06-01",
        )
        == "no_renewal_option"
    )
    _draft(
        seeded,
        "LSE-02",
        **{
            "--parcel": "P-LSE-01",
            "--starts-on": "2026-06-01",
            "--ends-on": "2029-06-01",
        },
    )
    report = _report(seeded, "lease obligations --as-of 2026-06-15")
    row = _one(report)
    assert row["phase"] == "lapsed"
    assert row["renewal_covered"] is True
    assert row["successor_lease"] == "LSE-02"
    assert row["successor_status"] == "draft"
    assert row["successor_starts_on"] == "2026-06-01"
    assert row["successor_gap_days"] == 0
    assert row["renewal_needed"] is False
    assert row["expired_without_renewal"] is False
    assert row["breach"] is False
    # The draft successor is cover, not itself an obligation row.
    assert report["lease_count"] == 1
    assert report["renewal_covered_count"] == 1
    assert report["breach"] is False


def test_exercised_renewal_option_covers_and_prices_successor(
    seeded: Runner,
) -> None:
    active_lease(
        seeded,
        "LSE-01",
        **{
            "--parcel": "P-LSE-01",
            "--escalation-percent": "10",
            "--starts-on": "2024-01-01",
            "--ends-on": "2026-01-01",
            "--notice-days": "90",
            "--renewal-option": None,
        },
    )
    ok(
        seeded,
        "lease renew LSE-01 LSE-02 --starts-on 2026-01-01" " --ends-on 2028-01-01",
    )
    report = _report(seeded, "lease obligations --as-of 2026-02-01")
    row = _one(report)
    assert row["renewal_option"] is True
    assert row["renewal_covered"] is True
    assert row["successor_lease"] == "LSE-02"
    assert row["successor_gap_days"] == 0
    assert row["expired_without_renewal"] is False
    assert report["breach"] is False
    # Activating the successor makes it an obligation of its own,
    # priced at the escalated rent the old lease reached.
    ok(seeded, "lease status LSE-02 active")
    both = _report(seeded, "lease obligations --as-of 2026-02-01")
    assert both["lease_count"] == 2
    successor = _one(both, "LSE-02")
    assert successor["phase"] == "current"
    assert successor["base_annual_rent_cents"] == 1_452_000
    assert successor["successor_lease"] is None
    assert _one(both, "LSE-01")["successor_status"] == "active"


def test_successor_gap_days_are_reported(seeded: Runner) -> None:
    gaps = [0, 1, 7, 30, 90, 365, 730]
    for index, gap_days in enumerate(gaps):
        code = f"LSE-G{index}"
        _lease(seeded, code, **{"--ends-on": "2026-06-01"})
        start = date(2026, 6, 1) + timedelta(days=gap_days)
        _draft(
            seeded,
            f"{code}-S",
            **{
                "--parcel": f"P-{code}",
                "--starts-on": start.isoformat(),
                "--ends-on": (start + timedelta(days=365)).isoformat(),
            },
        )
    report = _report(seeded, "lease obligations --as-of 2026-06-01")
    for index, gap_days in enumerate(gaps):
        row = _one(report, f"LSE-G{index}")
        assert row["renewal_covered"] is True, gap_days
        assert row["successor_gap_days"] == gap_days
        assert row["expired_without_renewal"] is False
    assert report["renewal_covered_count"] == len(gaps)
    assert report["breach"] is False


def test_draft_starting_before_end_is_not_renewal_cover(
    seeded: Runner,
) -> None:
    offsets = [-365, -30, -1]
    for index, start_offset in enumerate(offsets):
        code = f"LSE-B{index}"
        _lease(seeded, code, **{"--ends-on": "2026-06-01"})
        start = date(2026, 6, 1) + timedelta(days=start_offset)
        _draft(
            seeded,
            f"{code}-S",
            **{
                "--parcel": f"P-{code}",
                "--starts-on": start.isoformat(),
                "--ends-on": "2029-06-01",
            },
        )
    report = _report(seeded, "lease obligations --as-of 2026-06-01", expect=1)
    for index in range(len(offsets)):
        row = _one(report, f"LSE-B{index}")
        assert row["renewal_covered"] is False
        assert row["successor_lease"] is None
        assert row["expired_without_renewal"] is True
    assert report["expired_without_renewal_count"] == len(offsets)


def test_terminated_successor_covers_nothing(seeded: Runner) -> None:
    _lease(seeded, **{"--ends-on": "2026-06-01"})
    _draft(
        seeded,
        "LSE-02",
        **{
            "--parcel": "P-LSE-01",
            "--starts-on": "2026-06-01",
            "--ends-on": "2029-06-01",
        },
    )
    ok(seeded, "lease status LSE-02 terminated --on 2026-05-01")
    report = _report(seeded, "lease obligations --as-of 2026-06-01", expect=1)
    assert _one(report)["renewal_covered"] is False
    assert _one(report)["expired_without_renewal"] is True
    assert report["lease_count"] == 1


def test_successor_must_match_site_and_parcel(seeded: Runner) -> None:
    _lease(seeded, **{"--ends-on": "2026-06-01"})
    add_second_site(seeded)
    # Same parcel reference at another site is a different parcel.
    _draft(
        seeded,
        "LSE-02",
        **{
            "--site": "SITE-02",
            "--parcel": "P-LSE-01",
            "--starts-on": "2026-06-01",
            "--ends-on": "2029-06-01",
        },
    )
    # A different parcel at the same site is not this lease's cover.
    _draft(
        seeded,
        "LSE-03",
        **{
            "--parcel": "P-OTHER",
            "--starts-on": "2026-06-01",
            "--ends-on": "2029-06-01",
        },
    )
    report = _report(seeded, "lease obligations --as-of 2026-06-01", expect=1)
    assert _one(report)["renewal_covered"] is False
    assert report["lease_count"] == 1


def test_earliest_successor_wins(seeded: Runner) -> None:
    _lease(seeded, **{"--ends-on": "2026-06-01"})
    _draft(
        seeded,
        "LSE-09",
        **{
            "--parcel": "P-LSE-01",
            "--starts-on": "2026-09-01",
            "--ends-on": "2029-09-01",
        },
    )
    _draft(
        seeded,
        "LSE-02",
        **{
            "--parcel": "P-LSE-01",
            "--starts-on": "2026-07-01",
            "--ends-on": "2029-07-01",
        },
    )
    row = _one(_report(seeded, "lease obligations --as-of 2026-06-01"))
    assert row["successor_lease"] == "LSE-02"
    assert row["successor_gap_days"] == 30


def test_renewal_chain_covers_each_link(seeded: Runner) -> None:
    _lease(
        seeded,
        "LSE-A",
        **{"--starts-on": "2023-01-01", "--ends-on": "2025-01-01"},
    )
    _lease(
        seeded,
        "LSE-B",
        **{
            "--parcel": "P-LSE-A",
            "--starts-on": "2025-01-01",
            "--ends-on": "2026-06-01",
            "--notice-days": "30",
        },
    )
    _draft(
        seeded,
        "LSE-C",
        **{
            "--parcel": "P-LSE-A",
            "--starts-on": "2026-06-01",
            "--ends-on": "2028-06-01",
        },
    )
    report = _report(seeded, "lease obligations --as-of 2026-05-15")
    assert report["lease_count"] == 2
    first = _one(report, "LSE-A")
    second = _one(report, "LSE-B")
    assert first["phase"] == "lapsed"
    assert first["successor_lease"] == "LSE-B"
    assert first["successor_status"] == "active"
    assert first["expired_without_renewal"] is False
    assert second["phase"] == "notice_window"
    assert second["successor_lease"] == "LSE-C"
    assert second["renewal_needed"] is False
    assert report["renewal_covered_count"] == 2
    assert report["notice_due_count"] == 1
    assert report["breach"] is False
    # Once B lapses its draft successor still covers it; A stays
    # covered by B even though B itself has now ended.
    later = _report(seeded, "lease obligations --as-of 2026-06-02")
    assert _one(later, "LSE-A")["expired_without_renewal"] is False
    assert _one(later, "LSE-B")["phase"] == "lapsed"
    assert _one(later, "LSE-B")["expired_without_renewal"] is False
    assert later["breach"] is False


def test_suspended_lease_still_obliges(seeded: Runner) -> None:
    _lease(seeded, **{"--ends-on": "2026-06-01", "--notice-days": "30"})
    ok(seeded, "lease schedule LSE-01")
    ok(seeded, "lease status LSE-01 suspended")
    report = _report(seeded, "lease obligations --as-of 2026-05-15", expect=1)
    row = _one(report)
    assert row["status"] == "suspended"
    assert row["phase"] == "notice_window"
    assert row["notice_due"] is True
    assert row["arrears_payments"] == 5
    assert row["arrears_cents"] == 500_000
    assert report["live_lease_count"] == 1
    assert report["status_counts"] == {"suspended": 1}
    assert report["current_annual_rent_cents"] == 1_200_000


def test_draft_and_terminated_leases_are_not_obligations(
    seeded: Runner,
) -> None:
    _draft(seeded, "LSE-DRAFT", **{"--ends-on": "2026-06-01"})
    _draft(seeded, "LSE-TERM", **{"--ends-on": "2026-06-01"})
    ok(seeded, "lease status LSE-TERM terminated --on 2026-02-01")
    report = _report(seeded, "lease obligations --as-of 2026-07-01")
    assert report["lease_count"] == 0
    assert report["leases"] == []
    assert report["breach"] is False


def test_terminated_active_lease_leaves_the_report(seeded: Runner) -> None:
    _lease(seeded, **{"--ends-on": "2027-01-01"})
    ok(seeded, "lease schedule LSE-01")
    _pay(seeded, "LSE-01", "2026-01-01", "1000")
    _pay(seeded, "LSE-01", "2026-02-01", "1000")
    # Termination waives rent due after the termination date.
    ok(seeded, "lease status LSE-01 terminated --on 2026-02-15")
    report = _report(seeded, "lease obligations --as-of 2026-06-01")
    assert report["lease_count"] == 0
    assert report["arrears_cents"] == 0
    assert report["breach"] is False


def _portfolio(run: Runner) -> None:
    """Two sites, three landlords, mixed phases at 2026-06-01."""
    add_second_site(run)
    _lease(
        run,
        "LSE-A",
        **{
            "--landlord": "AcmeFarms",
            "--annual-rent-usd": "12000",
            "--ends-on": "2029-01-01",
        },
    )
    _lease(
        run,
        "LSE-B",
        **{
            "--landlord": "AcmeFarms",
            "--annual-rent-usd": "6000",
            "--starts-on": "2025-01-01",
            "--ends-on": "2026-07-01",
            "--notice-days": "60",
        },
    )
    _lease(
        run,
        "LSE-C",
        **{
            "--site": "SITE-02",
            "--landlord": "BetaEstates",
            "--annual-rent-usd": "24000",
            "--ends-on": "2028-01-01",
            "--area-m2": "80000",
        },
    )
    _lease(
        run,
        "LSE-D",
        **{
            "--site": "SITE-02",
            "--landlord": "GammaTrust",
            "--annual-rent-usd": "3000",
            "--starts-on": "2024-01-01",
            "--ends-on": "2026-01-01",
        },
    )
    for code in ("LSE-A", "LSE-B", "LSE-C", "LSE-D"):
        ok(run, f"lease schedule {code}")
    # A and C are paid through May; B owes Apr-May; D owes all.
    for month in range(1, 6):
        _pay(run, "LSE-A", f"2026-{month:02d}-01", "1000")
        _pay(run, "LSE-C", f"2026-{month:02d}-01", "2000")
    for month in range(1, 13):
        _pay(run, "LSE-B", f"2025-{month:02d}-01", "500")
    for month in range(1, 4):
        _pay(run, "LSE-B", f"2026-{month:02d}-01", "500")


def test_site_and_landlord_rollups_reconcile(seeded: Runner) -> None:
    _portfolio(seeded)
    report = _report(seeded, "lease obligations --as-of 2026-06-01", expect=1)
    assert report["lease_count"] == 4
    assert report["live_lease_count"] == 4
    # D lapsed 2026-01-01 uncovered; B is in its notice window
    # (deadline 2026-05-02) with Apr+May arrears; A/C are current
    # with June rent due on the day.
    assert report["phase_counts"] == {
        "current": 2,
        "lapsed": 1,
        "notice_window": 1,
    }
    assert report["arrears_cents"] == 100_000 + 24 * 25_000
    assert report["due_today_cents"] == 100_000 + 50_000 + 200_000
    assert report["expired_without_renewal_count"] == 1
    assert report["notice_due_count"] == 1
    assert report["renewal_needed_count"] == 2
    assert report["breach_count"] == 2
    by_site = {row["site"]: row for row in report["by_site"]}
    assert sorted(by_site) == ["SITE-01", "SITE-02"]
    assert by_site["SITE-01"]["lease_count"] == 2
    assert by_site["SITE-01"]["landlord_count"] == 1
    assert by_site["SITE-01"]["current_annual_rent_cents"] == 1_800_000
    assert by_site["SITE-01"]["arrears_cents"] == 100_000
    assert by_site["SITE-01"]["notice_due_count"] == 1
    assert by_site["SITE-02"]["lease_count"] == 2
    assert by_site["SITE-02"]["landlord_count"] == 2
    assert by_site["SITE-02"]["area_m2"] == 130_000
    assert by_site["SITE-02"]["current_annual_rent_cents"] == 2_700_000
    assert by_site["SITE-02"]["expired_without_renewal_count"] == 1
    by_landlord = {row["landlord"]: row for row in report["by_landlord"]}
    assert sorted(by_landlord) == ["AcmeFarms", "BetaEstates", "GammaTrust"]
    assert by_landlord["AcmeFarms"]["lease_count"] == 2
    assert by_landlord["AcmeFarms"]["site_count"] == 1
    assert by_landlord["AcmeFarms"]["arrears_lease_count"] == 1
    assert by_landlord["BetaEstates"]["arrears_cents"] == 0
    assert by_landlord["BetaEstates"]["paid_cents"] == 1_000_000
    assert by_landlord["GammaTrust"]["breach_count"] == 1
    assert by_landlord["GammaTrust"]["expiring_within_count"] == 0
    # Every rollup field sums back to the report totals it mirrors.
    for field in (
        "lease_count",
        "live_lease_count",
        "area_m2",
        "current_annual_rent_cents",
        "arrears_cents",
        "due_today_cents",
        "upcoming_cents",
        "paid_cents",
        "waived_cents",
        "expired_without_renewal_count",
        "notice_due_count",
        "renewal_needed_count",
        "breach_count",
    ):
        assert sum(row[field] for row in report["by_site"]) == report[field], field
        assert sum(row[field] for row in report["by_landlord"]) == report[field], field


def test_site_filter_scopes_rows_and_rollups(seeded: Runner) -> None:
    _portfolio(seeded)
    report = _report(seeded, "lease obligations --as-of 2026-06-01 --site SITE-02", expect=1)
    assert report["site"] == "SITE-02"
    assert [row["lease"] for row in report["leases"]] == ["LSE-D", "LSE-C"]
    assert [row["site"] for row in report["by_site"]] == ["SITE-02"]
    assert sorted(row["landlord"] for row in report["by_landlord"]) == [
        "BetaEstates",
        "GammaTrust",
    ]
    assert report["arrears_cents"] == 600_000
    clean = _report(seeded, "lease obligations --as-of 2026-06-01 --landlord BetaEstates")
    assert [row["lease"] for row in clean["leases"]] == ["LSE-C"]
    assert clean["landlord"] == "BetaEstates"
    assert clean["breach"] is False
    both = _report(
        seeded,
        "lease obligations --as-of 2026-06-01 --site SITE-01" " --landlord AcmeFarms",
        expect=1,
    )
    assert sorted(row["lease"] for row in both["leases"]) == ["LSE-A", "LSE-B"]
    mismatch = _report(
        seeded,
        "lease obligations --as-of 2026-06-01 --site SITE-02" " --landlord AcmeFarms",
    )
    assert mismatch["lease_count"] == 0
    assert mismatch["breach"] is False


def test_unknown_site_or_landlord_filter_is_empty_not_error(
    seeded: Runner,
) -> None:
    _lease(seeded)
    for text in (
        "lease obligations --as-of 2026-06-01 --site SITE-99",
        "lease obligations --as-of 2026-06-01 --landlord Nobody",
        "lease obligations --as-of 2026-06-01 --landlord acmefarms",
    ):
        report = _report(seeded, text)
        assert report["lease_count"] == 0, text
        assert report["by_site"] == []
        assert report["by_landlord"] == []
        assert report["breach"] is False


def test_landlord_filter_still_sees_successor_under_other_landlord(
    seeded: Runner,
) -> None:
    _lease(seeded, **{"--ends-on": "2026-06-01"})
    _draft(
        seeded,
        "LSE-02",
        **{
            "--parcel": "P-LSE-01",
            "--landlord": "NewOwner",
            "--starts-on": "2026-06-01",
            "--ends-on": "2029-06-01",
        },
    )
    report = _report(seeded, "lease obligations --as-of 2026-06-01 --landlord AcmeFarms")
    row = _one(report)
    assert row["renewal_covered"] is True
    assert row["successor_lease"] == "LSE-02"
    assert report["breach"] is False


def test_leases_sort_worst_first_then_by_end(seeded: Runner) -> None:
    # Current, clean.
    _lease(seeded, "LSE-CLEAN", **{"--ends-on": "2030-01-01"})
    # Notice window, no arrears, no successor: renewal needed.
    _lease(
        seeded,
        "LSE-NOTICE",
        **{"--ends-on": "2026-08-01", "--notice-days": "90"},
    )
    # Arrears but years left to run.
    _lease(seeded, "LSE-OWES", **{"--ends-on": "2029-01-01"})
    ok(seeded, "lease schedule LSE-OWES")
    # Expired without renewal outranks arrears.
    _lease(
        seeded,
        "LSE-GONE",
        **{"--starts-on": "2024-01-01", "--ends-on": "2026-01-01"},
    )
    # A second expired lease ending earlier sorts before LSE-GONE.
    _lease(
        seeded,
        "LSE-GONE-EARLIER",
        **{"--starts-on": "2023-01-01", "--ends-on": "2025-01-01"},
    )
    report = _report(seeded, "lease obligations --as-of 2026-06-01", expect=1)
    assert [row["lease"] for row in report["leases"]] == [
        "LSE-GONE-EARLIER",
        "LSE-GONE",
        "LSE-OWES",
        "LSE-NOTICE",
        "LSE-CLEAN",
    ]
    assert report["breach_count"] == 3
    assert report["renewal_needed_count"] == 3


def test_sort_ties_break_by_lease_code(seeded: Runner) -> None:
    for code in ("LSE-Z", "LSE-M", "LSE-A"):
        _lease(seeded, code, **{"--ends-on": "2029-01-01"})
    report = _report(seeded, "lease obligations --as-of 2026-06-01")
    assert [row["lease"] for row in report["leases"]] == [
        "LSE-A",
        "LSE-M",
        "LSE-Z",
    ]


def test_horizon_boundaries_include_the_horizon_day(seeded: Runner) -> None:
    # Ends 2026-08-01, notice deadline 2026-07-02 (30 days, itself
    # 31 days after the as-of day).
    _lease(seeded, **{"--ends-on": "2026-08-01", "--notice-days": "30"})
    cases = [
        (0, False, False, "2026-06-01"),
        (30, False, False, "2026-07-01"),
        (31, False, True, "2026-07-02"),
        (60, False, True, "2026-07-31"),
        (61, True, True, "2026-08-01"),
        (365, True, True, "2027-06-01"),
    ]
    for within_days, expires, deadline_within, horizon in cases:
        report = _report(
            seeded,
            f"lease obligations --as-of 2026-06-01 --within-days {within_days}",
        )
        row = _one(report)
        assert report["within_days"] == within_days
        assert report["horizon_on"] == horizon
        assert row["notice_deadline"] == "2026-07-02"
        assert row["expires_within_horizon"] is expires, within_days
        assert row["notice_deadline_within_horizon"] is deadline_within
        assert report["expiring_within_count"] == int(expires)


def test_horizon_on_leap_year_arithmetic(seeded: Runner) -> None:
    _lease(seeded)
    report = _report(seeded, "lease obligations --as-of 2027-06-01 --within-days 365")
    # The span includes 2028-02-29, so +365 lands on 2028-05-31.
    assert report["horizon_on"] == "2028-05-31"
    exact = _report(seeded, "lease obligations --as-of 2028-02-29 --within-days 1")
    assert exact["horizon_on"] == "2028-03-01"


def test_validation_errors_exit_two(seeded: Runner) -> None:
    _lease(seeded)
    cases = [
        ("lease obligations --as-of 2026-13-01", "bad_date"),
        ("lease obligations --as-of 01-06-2026", "bad_date"),
        ("lease obligations --as-of 2026/06/01", "bad_date"),
        ("lease obligations --as-of 2026-06-01 --within-days -1", "negative_value"),
        ("lease obligations --as-of 2026-06-01 --site bad_site!", "bad_code"),
    ]
    for text, code in cases:
        status, payload, _ = seeded(*text.split())
        assert status == 2, (text, payload)
        assert payload["error"] == code, text  # type: ignore[index]


def test_missing_as_of_is_an_argument_error(seeded: Runner) -> None:
    with pytest.raises(SystemExit):
        seeded("lease", "obligations")


def test_direct_report_validation(db_path: Path, seeded: Runner) -> None:
    _lease(seeded)
    with Store(db_path) as store:
        with pytest.raises(ValidationError) as bad_day:
            lease_reports.obligations_report(store, as_of="June 1 2026")
        with pytest.raises(ValidationError) as negative:
            lease_reports.obligations_report(store, as_of="2026-06-01", within_days=-5)
        with pytest.raises(ValidationError) as bad_site:
            lease_reports.obligations_report(store, as_of="2026-06-01", site_code="bad site")
    assert bad_day.value.code == "bad_date"
    assert negative.value.code == "negative_value"
    assert bad_site.value.code == "bad_code"


def test_payment_frequencies_price_expected_schedule(seeded: Runner) -> None:
    cases = [
        ("monthly", 12, 100_000),
        ("quarterly", 4, 300_000),
        ("annual", 1, 1_200_000),
    ]
    for frequency, _periods, _each in cases:
        _lease(
            seeded,
            f"LSE-{frequency.upper()}",
            **{"--ends-on": "2027-01-01", "--frequency": frequency},
        )
    report = _report(seeded, "lease obligations --as-of 2026-01-01")
    for frequency, periods, each_cents in cases:
        row = _one(report, f"LSE-{frequency.upper()}")
        assert row["payment_frequency"] == frequency
        assert row["expected_period_count"] == periods
        assert row["expected_total_cents"] == periods * each_cents
        assert row["schedule_gap_count"] == periods
        # The first period is due on the as-of day itself.
        assert row["schedule_gap_due_count"] == 1
        assert row["schedule_gap_due_cents"] == each_cents


def test_truncated_final_period_is_pro_rated_in_gap(seeded: Runner) -> None:
    # Monthly from 2026-01-01 to 2026-03-16: Jan and Feb in full,
    # then 15 of March's 31 days at 1000/month.
    _lease(seeded, **{"--ends-on": "2026-03-16"})
    row = _one(_report(seeded, "lease obligations --as-of 2026-03-16", expect=1))
    assert row["expected_period_count"] == 3
    truncated = (100_000 * 15 * 2 + 31) // (31 * 2)
    assert row["expected_total_cents"] == 200_000 + truncated
    assert row["schedule_gap_due_count"] == 3
    assert row["schedule_gap_due_cents"] == row["expected_total_cents"]


def test_generated_schedule_closes_the_gap(seeded: Runner) -> None:
    _lease(seeded, **{"--ends-on": "2027-01-01"})
    before = _one(_report(seeded, "lease obligations --as-of 2026-06-01"))
    assert before["schedule_gap_count"] == 12
    assert before["schedule_gap_due_count"] == 6
    ok(seeded, "lease schedule LSE-01")
    after = _one(_report(seeded, "lease obligations --as-of 2026-06-01", expect=1))
    assert after["schedule_gap_count"] == 0
    assert after["generated_period_count"] == 12
    # The money the gap was hiding is now visible as arrears/due.
    assert after["arrears_cents"] == 500_000
    assert after["due_today_cents"] == 100_000
    assert after["upcoming_cents"] == 600_000


def test_partially_generated_schedule_gaps_one_period(seeded: Runner, db_path: Path) -> None:
    _lease(seeded, **{"--ends-on": "2027-01-01"})
    ok(seeded, "lease schedule LSE-01")
    # Simulate a period whose payment row was never created by
    # removing it directly; the report must name exactly that gap.
    with Store(db_path) as store, store.transaction():
        store.execute("DELETE FROM lease_payments WHERE code = ?", ("LSE-01-260301",))
    row = _one(_report(seeded, "lease obligations --as-of 2026-06-01", expect=1))
    assert row["payments_count"] == 11
    assert row["generated_period_count"] == 11
    assert row["schedule_gap_count"] == 1
    assert row["schedule_gap_cents"] == 100_000
    assert row["schedule_gap_due_count"] == 1
    assert row["schedule_gap_due_cents"] == 100_000
    # Arrears see Jan, Feb, Apr, May; March is the gap, June is due.
    assert row["arrears_cents"] == 400_000
    assert row["due_today_cents"] == 100_000


def test_zero_rent_lease_never_breaches(seeded: Runner) -> None:
    _lease(
        seeded,
        **{"--annual-rent-usd": "0", "--ends-on": "2026-06-01"},
    )
    ok(seeded, "lease schedule LSE-01")
    _draft(
        seeded,
        "LSE-02",
        **{
            "--parcel": "P-LSE-01",
            "--starts-on": "2026-06-01",
            "--ends-on": "2029-06-01",
        },
    )
    report = _report(seeded, "lease obligations --as-of 2026-06-01")
    row = _one(report)
    assert row["base_annual_rent_cents"] == 0
    assert row["current_annual_rent_cents"] == 0
    assert row["rent_cents_per_m2_milli"] == 0
    assert row["expected_total_cents"] == 0
    assert row["arrears_cents"] == 0
    assert row["open_payments_count"] == 0
    assert report["breach"] is False


def test_rent_per_square_metre_rounds_half_up(seeded: Runner) -> None:
    cases = [
        ("12000", "50000", 24_000),
        ("10000", "30000", 33_333),
        ("10000", "16000", 62_500),
        ("1", "3", 33_333),
        ("1", "6", 16_667),
        ("3", "2000", 150),
        ("0", "50000", 0),
    ]
    for index, (rent_usd, area, _expected) in enumerate(cases):
        _lease(
            seeded,
            f"LSE-M{index}",
            **{"--annual-rent-usd": rent_usd, "--area-m2": area},
        )
    report = _report(seeded, "lease obligations --as-of 2026-06-01")
    for index, (_rent, _area, expected_milli) in enumerate(cases):
        row = _one(report, f"LSE-M{index}")
        assert row["rent_cents_per_m2_milli"] == expected_milli


def test_zero_notice_period_deadline_is_the_end(seeded: Runner) -> None:
    _lease(seeded, **{"--ends-on": "2026-06-01", "--notice-days": "0"})
    before = _one(_report(seeded, "lease obligations --as-of 2026-05-31"))
    assert before["notice_deadline"] == "2026-06-01"
    assert before["phase"] == "current"
    assert before["notice_due"] is False
    assert before["renewal_needed"] is False
    on_end = _report(seeded, "lease obligations --as-of 2026-06-01", expect=1)
    assert _one(on_end)["phase"] == "lapsed"
    assert _one(on_end)["notice_due"] is False
    assert on_end["notice_due_count"] == 0


def test_notice_period_longer_than_term_opens_window_at_start(
    seeded: Runner,
) -> None:
    _lease(
        seeded,
        **{
            "--starts-on": "2026-01-01",
            "--ends-on": "2026-07-01",
            "--notice-days": "365",
        },
    )
    before_start = _one(_report(seeded, "lease obligations --as-of 2025-12-31"))
    assert before_start["notice_deadline"] == "2025-07-01"
    assert before_start["phase"] == "not_started"
    assert before_start["notice_due"] is False
    at_start = _one(_report(seeded, "lease obligations --as-of 2026-01-01"))
    assert at_start["phase"] == "notice_window"
    assert at_start["notice_due"] is True
    assert at_start["renewal_needed"] is True
    assert at_start["days_to_notice_deadline"] == -184


def test_earliest_deadline_and_expiry_skip_covered_and_past(
    seeded: Runner,
) -> None:
    # Covered lease with the soonest deadline/expiry.
    _lease(
        seeded,
        "LSE-COVERED",
        **{"--ends-on": "2026-09-01", "--notice-days": "30"},
    )
    _draft(
        seeded,
        "LSE-NEXT",
        **{
            "--parcel": "P-LSE-COVERED",
            "--starts-on": "2026-09-01",
            "--ends-on": "2029-09-01",
        },
    )
    # Uncovered lease expiring later.
    _lease(
        seeded,
        "LSE-OPEN",
        **{"--ends-on": "2027-03-01", "--notice-days": "90"},
    )
    # Already lapsed lease: its dates are in the past.
    _lease(
        seeded,
        "LSE-PAST",
        **{"--starts-on": "2024-01-01", "--ends-on": "2026-01-01"},
    )
    report = _report(seeded, "lease obligations --as-of 2026-06-01", expect=1)
    assert report["earliest_notice_deadline"] == "2026-12-01"
    assert report["earliest_expiry_on"] == "2026-09-01"
    assert report["renewal_covered_count"] == 1


def test_next_escalation_picks_earliest_then_code(seeded: Runner) -> None:
    _lease(
        seeded,
        "LSE-Z",
        **{
            "--starts-on": "2025-09-01",
            "--ends-on": "2029-09-01",
            "--escalation-percent": "10",
        },
    )
    _lease(
        seeded,
        "LSE-A",
        **{
            "--starts-on": "2025-09-01",
            "--ends-on": "2029-09-01",
            "--escalation-percent": "5",
            "--annual-rent-usd": "6000",
        },
    )
    _lease(
        seeded,
        "LSE-LATER",
        **{
            "--starts-on": "2025-12-01",
            "--ends-on": "2029-12-01",
            "--escalation-percent": "10",
        },
    )
    # Flat leases never supply the next escalation.
    _lease(seeded, "LSE-FLAT", **{"--ends-on": "2029-01-01"})
    report = _report(seeded, "lease obligations --as-of 2026-06-01")
    assert report["next_escalation"] == {
        "lease": "LSE-A",
        "on": "2026-09-01",
        "increase_cents": 30_000,
        "next_annual_rent_cents": 630_000,
    }


def test_text_rendering_names_breach_and_rollups(seeded: Runner) -> None:
    _portfolio(seeded)
    status, payload, text = seeded("lease", "obligations", "--as-of", "2026-06-01", as_json=False)
    assert status == 1
    assert payload is None
    assert "lease obligations as of 2026-06-01: 4 leases (4 live)" in text
    assert "arrears 700000 cents on 2 leases" in text
    assert "1 expired without renewal" in text
    assert "1 in their notice window" in text
    assert "LSE-D" in text and "lapsed" in text
    assert "LSE-B" in text and "notice_window" in text
    assert "by site SITE-01: 2 leases" in text
    assert "by site SITE-02: 2 leases" in text
    assert "by landlord AcmeFarms: 2 leases" in text
    assert "by landlord GammaTrust: 1 leases" in text


def test_text_rendering_empty_report(seeded: Runner) -> None:
    status, _, text = seeded("lease", "obligations", "--as-of", "2026-06-01", as_json=False)
    assert status == 0
    assert "0 leases (0 live)" in text
    assert "(none)" in text


def test_report_is_read_only(seeded: Runner) -> None:
    _lease(seeded, **{"--ends-on": "2026-06-01"})
    first = _report(seeded, "lease obligations --as-of 2026-06-01", expect=1)
    second = _report(seeded, "lease obligations --as-of 2026-06-01", expect=1)
    assert first == second
    # Reporting generated no schedule and renewed nothing.
    assert _one(second)["payments_count"] == 0
    assert _one(second)["schedule_gap_count"] == 5
    status, payload, _ = seeded("lease", "payments", "--as-of", "2026-06-01")
    assert status == 0
    assert payload["payments"] == []  # type: ignore[index]
    status, payload, _ = seeded("lease", "list", "--as-of", "2026-06-01")
    assert status == 0
    assert len(payload["leases"]) == 1  # type: ignore[index,arg-type]


def test_report_agrees_with_rent_and_expiry_reports(seeded: Runner) -> None:
    _portfolio(seeded)
    obligations = _report(seeded, "lease obligations --as-of 2026-06-01", expect=1)
    rent_status, rent_payload, _ = seeded("lease", "rent-report", "--as-of", "2026-06-01")
    assert rent_status == 1
    rent = rent_payload["rent_report"]  # type: ignore[index]
    # The rent report's overdue money is the obligations arrears;
    # its due bucket adds rent due on the day itself.
    assert rent["overdue_cents"] == obligations["arrears_cents"]
    assert rent["due_cents"] == (obligations["arrears_cents"] + obligations["due_today_cents"])
    assert rent["upcoming_cents"] == obligations["upcoming_cents"]
    expiry_status, expiry_payload, _ = seeded(
        "lease",
        "expiry-report",
        "--as-of",
        "2026-06-01",
        "--within-days",
        "365",
    )
    assert expiry_status == 1
    expiry = expiry_payload["expiry_report"]  # type: ignore[index]
    assert expiry["notice_due_count"] == obligations["notice_due_count"]
    assert expiry["lapsed_count"] == obligations["expired_without_renewal_count"]


# Generated escalation cases: (rent USD, percent, whole years elapsed
# at the as-of day). Expected rent is recomputed with exact fractions
# and half-up rounding, independently of the implementation.
_ESCALATION_CASES = [
    ("12000", "0", 0),
    ("12000", "0", 5),
    ("12000", "2.5", 1),
    ("12000", "2.5", 2),
    ("12000", "2.5", 3),
    ("12000", "2.5", 10),
    ("10000", "10", 1),
    ("10000", "10", 2),
    ("10000", "10", 3),
    ("10000", "10", 7),
    ("9999", "3.33", 1),
    ("9999", "3.33", 4),
    ("1", "10", 1),
    ("1", "10", 3),
    ("7", "7.77", 2),
    ("12345.67", "1.25", 6),
    ("500", "100", 1),
    ("500", "100", 3),
    ("80000", "0.01", 9),
    ("33333", "6.66", 5),
    ("2500.50", "4.75", 8),
    ("100000", "15", 4),
    ("42", "42", 2),
    ("1000", "0.5", 12),
]


def test_generated_escalation_matches_exact_fraction(seeded: Runner) -> None:
    for index, (rent, percent, years) in enumerate(_ESCALATION_CASES):
        _lease(
            seeded,
            f"LSE-E{index:02d}",
            **{
                "--starts-on": f"{2026 - years}-01-01",
                "--ends-on": "2040-01-01",
                "--annual-rent-usd": rent,
                "--escalation-percent": percent,
            },
        )
    report = _report(seeded, "lease obligations --as-of 2026-01-01")
    assert report["lease_count"] == len(_ESCALATION_CASES)
    for index, (rent, percent, years) in enumerate(_ESCALATION_CASES):
        row = _one(report, f"LSE-E{index:02d}")
        base_cents = int(Fraction(rent) * 100)
        bp = int(Fraction(percent) * 100)
        exact = Fraction(base_cents * (10_000 + bp) ** years, 10_000**years)
        expected = int(exact + Fraction(1, 2))
        assert row["base_annual_rent_cents"] == base_cents, index
        assert row["rent_escalation_bp"] == bp, index
        assert row["escalation_years_elapsed"] == years, index
        assert row["current_annual_rent_cents"] == expected, index
        assert row["escalation_uplift_cents"] == expected - base_cents
        if bp:
            assert row["next_escalation_on"] == "2027-01-01", index
            next_exact = Fraction(
                base_cents * (10_000 + bp) ** (years + 1),
                10_000 ** (years + 1),
            )
            assert row["next_annual_rent_cents"] == int(next_exact + Fraction(1, 2)), index
        else:
            assert row["next_escalation_on"] is None, index


# Generated arrears cases: monthly rent USD, whole months paid in
# full from January, and a part payment (USD) against the next
# month. As-of is 2026-07-01, so Jan-Jun are past due and July rent
# is due on the day.
_ARREARS_CASES = [
    ("1000", 6, "0"),
    ("1000", 5, "0"),
    ("1000", 5, "999.99"),
    ("1000", 0, "0"),
    ("1000", 0, "0.01"),
    ("500", 3, "250"),
    ("2500", 2, "1250.50"),
    ("123.45", 4, "23.45"),
    ("10000", 1, "9999"),
    ("750", 6, "0"),
    ("333.33", 3, "111.11"),
    ("2000", 4, "1999.99"),
]


def test_generated_arrears_arithmetic(seeded: Runner) -> None:
    for index, (rent, paid_months, part) in enumerate(_ARREARS_CASES):
        code = f"LSE-A{index:02d}"
        annual_cents = int(Fraction(rent) * 100) * 12
        annual = f"{annual_cents // 100}.{annual_cents % 100:02d}"
        _lease(
            seeded,
            code,
            **{"--annual-rent-usd": annual, "--ends-on": "2027-01-01"},
        )
        ok(seeded, f"lease schedule {code}")
        for month in range(1, paid_months + 1):
            _pay(seeded, code, f"2026-{month:02d}-01", rent)
        if Fraction(part) > 0:
            _pay(seeded, code, f"2026-{paid_months + 1:02d}-01", part)
    report = _report(seeded, "lease obligations --as-of 2026-07-01", expect=1)
    assert report["lease_count"] == len(_ARREARS_CASES)
    for index, (rent, paid_months, part) in enumerate(_ARREARS_CASES):
        row = _one(report, f"LSE-A{index:02d}")
        monthly_cents = int(Fraction(rent) * 100)
        part_cents = int(Fraction(part) * 100)
        arrears = (6 - paid_months) * monthly_cents - part_cents
        assert row["arrears_cents"] == arrears, index
        assert row["arrears_payments"] == (6 - paid_months if arrears else 0), index
        assert row["arrears_partial_payments"] == int(part_cents > 0 and arrears > 0), index
        assert row["due_today_cents"] == monthly_cents, index
        assert row["upcoming_cents"] == 5 * monthly_cents, index
        assert row["paid_cents"] == (paid_months * monthly_cents + part_cents), index
        assert row["breach"] is (arrears > 0), index
        if arrears > 0:
            assert row["oldest_arrears_due_on"] == (f"2026-{paid_months + 1:02d}-01"), index
            assert (
                row["max_days_overdue"] == (date(2026, 7, 1) - date(2026, paid_months + 1, 1)).days
            ), index
        else:
            assert row["oldest_arrears_due_on"] is None, index
            assert row["max_days_overdue"] == 0, index


# Generated phase cases around one lease: starts 2026-01-01, notice
# deadline 2026-10-03 (90 days before the 2027-01-01 end).
_PHASE_CASES = [
    ("2025-12-31", "not_started", False, False),
    ("2026-01-01", "current", False, False),
    ("2026-10-02", "current", False, False),
    ("2026-10-03", "notice_window", True, True),
    ("2026-12-31", "notice_window", True, True),
    ("2027-01-01", "lapsed", False, True),
    ("2027-06-01", "lapsed", False, True),
]


def test_generated_phase_boundaries(seeded: Runner) -> None:
    _lease(seeded, **{"--ends-on": "2027-01-01", "--notice-days": "90"})
    for as_of, phase, notice_due, renewal_needed in _PHASE_CASES:
        breach = phase == "lapsed"
        report = _report(
            seeded,
            f"lease obligations --as-of {as_of}",
            expect=1 if breach else 0,
        )
        row = _one(report)
        assert row["notice_deadline"] == "2026-10-03", as_of
        assert row["phase"] == phase, as_of
        assert row["notice_due"] is notice_due, as_of
        assert row["renewal_needed"] is renewal_needed, as_of
        assert row["expired_without_renewal"] is breach, as_of
        assert row["breach"] is breach, as_of
        assert report["phase_counts"] == {phase: 1}, as_of


def test_batched_queries_do_not_grow_with_lease_count(seeded: Runner, db_path: Path) -> None:
    for index in range(12):
        code = f"LSE-{index:02d}"
        _lease(seeded, code, **{"--ends-on": "2029-01-01"})
        ok(seeded, f"lease schedule {code}")

    class CountingStore(Store):
        def __init__(self, path: Path) -> None:
            super().__init__(path)
            self.fetch_alls = 0

        def fetch_all(self, sql: str, params: object = ()) -> list:  # type: ignore[override,type-arg]
            self.fetch_alls += 1
            return super().fetch_all(sql, params)  # type: ignore[arg-type]

    with CountingStore(db_path) as store:
        report = lease_reports.obligations_report(store, as_of="2026-06-01")
    assert report["lease_count"] == 12
    # One query for every lease, one for every payment.
    assert store.fetch_alls == 2


def test_generated_portfolio_invariants(seeded: Runner) -> None:
    """Forty leases across sites/landlords reconcile everywhere."""
    add_second_site(seeded)
    landlords = ["AcmeFarms", "BetaEstates", "GammaTrust", "DeltaHoldings"]
    expected_current = 0
    expected_arrears = 0
    for index in range(40):
        code = f"LSE-{index:02d}"
        site = "SITE-01" if index % 2 == 0 else "SITE-02"
        rent = 6000 + 300 * index  # annual USD, monthly divides by 12
        ends_year = 2027 + (index % 4)
        _lease(
            seeded,
            code,
            **{
                "--site": site,
                "--landlord": landlords[index % 4],
                "--annual-rent-usd": str(rent),
                "--starts-on": "2026-01-01",
                "--ends-on": f"{ends_year}-01-01",
                "--notice-days": str(30 * (index % 6)),
                "--area-m2": str(10_000 + 1000 * index),
            },
        )
        ok(seeded, f"lease schedule {code}")
        expected_current += rent * 100
        # Pay every third lease through May 2026; the rest owe
        # Jan-May 2026 (5 months) at the as-of day, when June 2026
        # rent is due today for everyone.
        if index % 3 == 0:
            for month in range(1, 6):
                _pay(seeded, code, f"2026-{month:02d}-01", str(rent // 12))
        else:
            expected_arrears += 5 * rent * 100 // 12
    report = _report(seeded, "lease obligations --as-of 2026-06-01", expect=1)
    assert report["lease_count"] == 40
    assert report["live_lease_count"] == 40
    assert report["current_annual_rent_cents"] == expected_current
    assert report["arrears_cents"] == expected_arrears
    assert report["arrears_lease_count"] == 26
    assert report["breach_count"] == 26
    assert report["expired_without_renewal_count"] == 0
    assert len(report["by_site"]) == 2
    assert len(report["by_landlord"]) == 4
    for bucket in report["by_site"]:
        assert bucket["lease_count"] == 20
        assert bucket["landlord_count"] == 2
    for bucket in report["by_landlord"]:
        assert bucket["lease_count"] == 10
        assert bucket["site_count"] == 1
    # Per-lease rows sum to every headline money total.
    for field in (
        "arrears_cents",
        "due_today_cents",
        "upcoming_cents",
        "paid_cents",
        "waived_cents",
        "schedule_gap_due_cents",
    ):
        assert sum(row[field] for row in report["leases"]) == report[field]
    # Rollups sum to the same totals from both directions.
    for field in ("arrears_cents", "current_annual_rent_cents", "area_m2"):
        assert sum(row[field] for row in report["by_site"]) == report[field]
        assert sum(row[field] for row in report["by_landlord"]) == report[field]
    # Severity order is monotone: arrears leases first.
    ranks = [
        0
        if row["expired_without_renewal"]
        else 1
        if row["arrears_cents"] > 0
        else 2
        if row["renewal_needed"]
        else 3
        for row in report["leases"]
    ]
    assert ranks == sorted(ranks)
    # Site filter halves the portfolio exactly.
    half = _report(seeded, "lease obligations --as-of 2026-06-01 --site SITE-01", expect=1)
    assert half["lease_count"] == 20
    assert all(row["site"] == "SITE-01" for row in half["leases"])
    assert half["current_annual_rent_cents"] == sum(
        (6000 + 300 * index) * 100 for index in range(0, 40, 2)
    )


def test_generated_successor_coverage_matrix(seeded: Runner) -> None:
    """Cover depends on parcel, timing and successor status together."""
    cases = [
        # code, successor parcel, start, successor status, covered
        ("LSE-A", "P-LSE-A", "2026-06-01", "draft", True),
        ("LSE-B", "P-LSE-B", "2026-06-02", "draft", True),
        ("LSE-C", "P-LSE-C", "2026-05-31", "draft", False),
        ("LSE-D", "P-ELSEWHERE", "2026-06-01", "draft", False),
        ("LSE-E", "P-LSE-E", "2026-06-01", "terminated", False),
        ("LSE-F", "P-LSE-F", "2026-06-01", "active", True),
    ]
    for code, parcel, start, status, _covered in cases:
        _lease(seeded, code, **{"--ends-on": "2026-06-01"})
        successor = f"{code}-S"
        _draft(
            seeded,
            successor,
            **{
                "--parcel": parcel,
                "--starts-on": start,
                "--ends-on": "2029-06-01",
            },
        )
        if status != "draft":
            ok(
                seeded,
                f"lease status {successor} {status}"
                + (" --on 2026-05-01" if status == "terminated" else ""),
            )
    report = _report(seeded, "lease obligations --as-of 2026-06-01", expect=1)
    for code, _parcel, _start, _status, covered in cases:
        row = _one(report, code)
        assert row["renewal_covered"] is covered, code
        assert row["expired_without_renewal"] is (not covered), code
    assert report["renewal_covered_count"] == 3
    assert report["expired_without_renewal_count"] == 3


def test_covered_expiry_with_arrears_breaches_for_arrears_only(
    seeded: Runner,
) -> None:
    _lease(seeded, **{"--ends-on": "2026-06-01"})
    ok(seeded, "lease schedule LSE-01")
    _draft(
        seeded,
        "LSE-02",
        **{
            "--parcel": "P-LSE-01",
            "--starts-on": "2026-06-01",
            "--ends-on": "2029-06-01",
        },
    )
    report = _report(seeded, "lease obligations --as-of 2026-06-01", expect=1)
    row = _one(report)
    assert row["renewal_covered"] is True
    assert row["expired_without_renewal"] is False
    assert row["arrears_cents"] == 500_000
    assert row["breach"] is True
    assert row["breach_reasons"] == ["arrears"]
    assert report["expired_without_renewal_count"] == 0
    assert report["breach_count"] == 1


def test_same_landlord_across_sites_rolls_up_once(seeded: Runner) -> None:
    add_second_site(seeded)
    _lease(
        seeded,
        "LSE-A",
        **{"--landlord": "AcmeFarms", "--annual-rent-usd": "12000"},
    )
    _lease(
        seeded,
        "LSE-B",
        **{
            "--site": "SITE-02",
            "--landlord": "AcmeFarms",
            "--annual-rent-usd": "6000",
            "--area-m2": "25000",
        },
    )
    _lease(
        seeded,
        "LSE-C",
        **{
            "--site": "SITE-02",
            "--landlord": "BetaEstates",
            "--annual-rent-usd": "3000",
            "--area-m2": "10000",
        },
    )
    report = _report(seeded, "lease obligations --as-of 2026-06-01")
    by_landlord = {row["landlord"]: row for row in report["by_landlord"]}
    assert by_landlord["AcmeFarms"]["lease_count"] == 2
    assert by_landlord["AcmeFarms"]["site_count"] == 2
    assert by_landlord["AcmeFarms"]["area_m2"] == 75_000
    assert by_landlord["AcmeFarms"]["current_annual_rent_cents"] == 1_800_000
    by_site = {row["site"]: row for row in report["by_site"]}
    assert by_site["SITE-02"]["landlord_count"] == 2
    assert by_site["SITE-02"]["current_annual_rent_cents"] == 900_000
    assert report["current_annual_rent_cents"] == 2_100_000
    assert report["area_m2"] == 85_000
