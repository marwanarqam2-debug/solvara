"""Land leases, rent schedules/payments, site permits and compliance."""

from pathlib import Path

from tests.conftest import (
    LEASE_DEFAULTS,
    PERMIT_DEFAULTS,
    Runner,
    active_lease,
    add_lease,
    add_permit,
    add_second_site,
    command_error,
    report_payload,
)
from tests.test_indexation import err, ok


def test_lease_preview_escalation_years_exact(seeded: Runner) -> None:
    lease = add_lease(seeded, **{"--renewal-option": None})
    assert lease["status"] == "draft"
    assert lease["annual_rent_cents"] == 1_200_000
    assert lease["rent_escalation_bp"] == 250
    assert lease["notice_deadline"] == "2028-07-05"
    assert lease["term_days"] == 1096
    assert lease["renewal_option"] is True
    preview = ok(seeded, "lease preview LSE-01")["preview"]
    assert preview["period_count"] == 36
    amounts = [period["amount_cents"] for period in preview["periods"]]
    # Year 1: 12000/12. Year 2: +2.5%. Year 3: 12000*1.025^2/12,
    # which is 105062.5 cents and rounds half-up per period.
    assert amounts[:12] == [100_000] * 12
    assert amounts[12:24] == [102_500] * 12
    assert amounts[24:] == [105_063] * 12
    assert preview["total_cents"] == 3_690_756
    boundary = preview["periods"][12]
    assert boundary["due_on"] == "2027-01-01"
    assert boundary["lease_year"] == 2
    assert boundary["annual_rent_cents"] == 1_230_000
    assert preview["periods"][24]["annual_rent_cents"] == 1_260_750
    # Preview writes nothing.
    shown = ok(seeded, "lease show LSE-01 --as-of 2026-06-01")["lease"]
    assert shown["payments_count"] == 0
    assert shown["current_annual_rent_cents"] == 1_200_000
    later = ok(seeded, "lease show LSE-01 --as-of 2028-06-01")["lease"]
    assert later["current_annual_rent_cents"] == 1_260_750


def test_quarterly_and_truncated_annual_schedules(seeded: Runner) -> None:
    add_lease(
        seeded,
        "LSE-Q",
        **{
            "--parcel": "P-Q",
            "--starts-on": "2026-01-15",
            "--ends-on": "2027-04-15",
            "--annual-rent-usd": "10000",
            "--escalation-percent": "10",
            "--frequency": "quarterly",
        },
    )
    periods = ok(seeded, "lease preview LSE-Q")["preview"]["periods"]
    assert [p["due_on"] for p in periods] == [
        "2026-01-15",
        "2026-04-15",
        "2026-07-15",
        "2026-10-15",
        "2027-01-15",
    ]
    assert [p["amount_cents"] for p in periods] == [250_000] * 4 + [275_000]
    add_lease(
        seeded,
        "LSE-A",
        **{
            "--parcel": "P-A",
            "--ends-on": "2027-07-01",
            "--annual-rent-usd": "36500",
            "--escalation-percent": "0",
            "--frequency": "annual",
        },
    )
    annual = ok(seeded, "lease preview LSE-A")["preview"]
    # Second period is truncated to 181 of 365 days: exactly half-ish
    # pro-rata at 100 USD/day.
    assert [p["amount_cents"] for p in annual["periods"]] == [3_650_000, 1_810_000]
    assert annual["periods"][1]["period_end"] == "2027-07-01"
    assert annual["total_cents"] == 5_460_000


def test_monthly_anchor_and_non_divisible_rent(seeded: Runner) -> None:
    add_lease(
        seeded,
        "LSE-M",
        **{
            "--parcel": "P-M",
            "--starts-on": "2026-01-31",
            "--ends-on": "2026-05-31",
            "--annual-rent-usd": "1000",
            "--escalation-percent": "0",
        },
    )
    periods = ok(seeded, "lease preview LSE-M")["preview"]["periods"]
    assert [p["due_on"] for p in periods] == [
        "2026-01-31",
        "2026-02-28",
        "2026-03-31",
        "2026-04-30",
    ]
    # 100000 cents / 12 = 8333.33, half-up per period.
    assert [p["amount_cents"] for p in periods] == [8333] * 4


def test_schedule_generation_idempotent_and_guards(seeded: Runner) -> None:
    add_lease(seeded)
    assert err(seeded, "lease schedule LSE-01") == "lease_not_active"
    ok(seeded, "lease status LSE-01 active")
    generated = ok(seeded, "lease schedule LSE-01")["schedule"]
    assert generated["created_count"] == 36
    assert generated["existing_count"] == 0
    assert generated["created"][0] == "LSE-01-260101"
    assert generated["payments"][0]["amount_cents"] == 100_000
    again = ok(seeded, "lease schedule LSE-01")["schedule"]
    assert again["created_count"] == 0
    assert again["existing_count"] == 36
    payments = ok(seeded, "lease payments --as-of 2026-01-01 --lease LSE-01")["payments"]
    assert len(payments) == 36
    assert payments[0]["status"] == "scheduled"  # due today is not overdue
    shown = ok(seeded, "lease show LSE-01 --as-of 2026-01-01")["lease"]
    assert shown["outstanding_cents"] == 3_690_756
    assert shown["next_due_on"] == "2026-01-01"


def test_schedule_prefix_and_zero_rent(seeded: Runner) -> None:
    long_code = "LSE-VERY-LONG-CODE-00000001"
    active_lease(seeded, long_code, **{"--parcel": "P-LONG", "--ends-on": "2026-04-01"})
    assert err(seeded, f"lease schedule {long_code}") == "bad_code"
    generated = ok(seeded, f"lease schedule {long_code} --prefix RENT")["schedule"]
    assert generated["created"] == ["RENT-260101", "RENT-260201", "RENT-260301"]
    active_lease(
        seeded,
        "LSE-FREE",
        **{"--parcel": "P-FREE", "--ends-on": "2026-03-01", "--annual-rent-usd": "0"},
    )
    free = ok(seeded, "lease schedule LSE-FREE")["schedule"]
    assert [p["status"] for p in free["payments"]] == ["paid", "paid"]
    assert free["payments"][0]["paid_on"] == "2026-01-01"
    rent = report_payload(
        seeded, "rent_report", "lease rent-report --as-of 2026-06-01 --site SITE-01", expect=1
    )
    assert rent["overdue_count"] == 3


def _scheduled_lease(run: Runner, code: str = "LSE-01", **over: str | None) -> None:
    active_lease(run, code, **over)
    ok(run, f"lease schedule {code}")


def test_partial_payments_overpayment_and_references(seeded: Runner) -> None:
    _scheduled_lease(seeded, **{"--ends-on": "2026-04-01"})
    first = "LSE-01-260101"
    partial = ok(seeded, f"lease pay {first} --amount-usd 400 --on 2026-01-05 --reference TXN-1")[
        "payment"
    ]
    assert partial["stored_status"] == "scheduled"
    assert partial["status"] == "overdue"  # paid late, balance still open
    assert partial["paid_cents"] == 40_000
    assert partial["outstanding_cents"] == 60_000
    assert err(seeded, f"lease pay {first} --amount-usd 600.01 --on 2026-01-06") == "overpayment"
    assert err(seeded, f"lease pay {first} --amount-usd 0 --on 2026-01-06") == (
        "non_positive_value"
    )
    settled = ok(seeded, f"lease pay {first} --amount-usd 600 --on 2026-01-20 --reference TXN-2")[
        "payment"
    ]
    assert settled["status"] == "paid"
    assert settled["paid_on"] == "2026-01-20"
    assert settled["reference"] == "TXN-1; TXN-2"
    assert settled["outstanding_cents"] == 0
    assert err(seeded, f"lease pay {first} --amount-usd 1 --on 2026-01-21") == "payment_closed"
    shown = ok(seeded, f"lease payment {first} --as-of 2026-03-01")["payment"]
    assert shown["status"] == "paid"
    lease = ok(seeded, "lease show LSE-01 --as-of 2026-03-01")["lease"]
    assert lease["paid_total_cents"] == 100_000
    assert lease["outstanding_cents"] == 200_000
    assert lease["next_due_on"] == "2026-02-01"


def test_waive_segregation_and_closed_payments(seeded: Runner) -> None:
    _scheduled_lease(seeded, **{"--ends-on": "2026-03-01"})
    february = "LSE-01-260201"
    ok(seeded, f"lease pay {february} --amount-usd 250 --on 2026-02-03")
    # ops.lead generated the schedule, so ops.lead cannot waive it.
    assert err(seeded, f"lease waive {february} --reason DroughtRelief") == (
        "segregation_of_duties"
    )
    waived = ok(seeded, f"lease waive {february} --reason DroughtRelief", actor="finance.lead")[
        "payment"
    ]
    assert waived["status"] == "waived"
    assert waived["waived_cents"] == 75_000
    assert waived["paid_cents"] == 25_000
    assert waived["waive_reason"] == "DroughtRelief"
    assert (
        err(seeded, f"lease waive {february} --reason Again", actor="finance.lead")
        == "payment_closed"
    )
    lease = ok(seeded, "lease show LSE-01 --as-of 2026-02-10")["lease"]
    assert lease["waived_total_cents"] == 75_000
    assert lease["outstanding_cents"] == 100_000


def test_overdue_derivation_and_payment_filters(seeded: Runner) -> None:
    _scheduled_lease(seeded, **{"--ends-on": "2026-05-01"})
    ok(seeded, "lease pay LSE-01-260101 --amount-usd 1000 --on 2026-01-01")
    payments = ok(seeded, "lease payments --as-of 2026-03-15 --lease LSE-01")["payments"]
    assert [p["status"] for p in payments] == ["paid", "overdue", "overdue", "scheduled"]
    assert payments[1]["days_overdue"] == 42
    assert payments[2]["days_overdue"] == 14
    overdue = ok(seeded, "lease payments --as-of 2026-03-15 --status overdue")["payments"]
    assert [p["code"] for p in overdue] == ["LSE-01-260201", "LSE-01-260301"]
    scheduled = ok(seeded, "lease payments --as-of 2026-03-15 --status scheduled")["payments"]
    assert [p["code"] for p in scheduled] == ["LSE-01-260401"]
    paid = ok(seeded, "lease payments --as-of 2026-03-15 --status paid")["payments"]
    assert [p["code"] for p in paid] == ["LSE-01-260101"]
    assert err(seeded, "lease payments --as-of 15-03-2026") == "bad_date"


def test_rent_report_totals_by_site(seeded: Runner) -> None:
    _scheduled_lease(seeded, **{"--ends-on": "2026-05-01", "--escalation-percent": "0"})
    add_second_site(seeded)
    _scheduled_lease(
        seeded,
        "LSE-02",
        **{
            "--site": "SITE-02",
            "--parcel": "P-2",
            "--ends-on": "2026-03-01",
            "--annual-rent-usd": "6000",
            "--escalation-percent": "0",
        },
    )
    ok(seeded, "lease pay LSE-02-260101 --amount-usd 500 --on 2026-01-02")
    rent_report = report_payload(
        seeded, "rent_report", "lease rent-report --as-of 2026-02-15", expect=1
    )
    # SITE-01: Jan+Feb overdue (2000), Mar+Apr upcoming (2000).
    # SITE-02: Jan paid, Feb overdue (500), nothing upcoming.
    assert rent_report["due_cents"] == 250_000
    assert rent_report["overdue_cents"] == 250_000
    assert rent_report["upcoming_cents"] == 200_000
    assert rent_report["overdue_count"] == 3
    assert rent_report["by_site"] == [
        {
            "site": "SITE-01",
            "due_cents": 200_000,
            "overdue_cents": 200_000,
            "upcoming_cents": 200_000,
            "overdue_payments": 2,
        },
        {
            "site": "SITE-02",
            "due_cents": 50_000,
            "overdue_cents": 50_000,
            "upcoming_cents": 0,
            "overdue_payments": 1,
        },
    ]
    clean_status, clean, _ = seeded(
        "lease", "rent-report", "--as-of", "2025-12-01", "--site", "SITE-02"
    )
    assert clean_status == 0
    assert (
        clean["rent_report"]["upcoming_cents"] == 50_000
    )  # Jan already paid  # type: ignore[index]
    assert clean["rent_report"]["due_cents"] == 0  # type: ignore[index]


def test_parcel_overlap_only_among_live_leases(seeded: Runner) -> None:
    active_lease(seeded, "LSE-01")
    add_lease(seeded, "LSE-02", **{"--starts-on": "2028-06-01", "--ends-on": "2031-06-01"})
    assert err(seeded, "lease status LSE-02 active") == "lease_overlap"
    # A different parcel at the same site, and the same parcel at a
    # different site, both activate cleanly.
    active_lease(seeded, "LSE-03", **{"--parcel": "P-10"})
    add_second_site(seeded)
    active_lease(seeded, "LSE-04", **{"--site": "SITE-02"})
    # Touching windows do not overlap: LSE-05 starts the day LSE-01 ends.
    active_lease(seeded, "LSE-05", **{"--starts-on": "2029-01-01", "--ends-on": "2032-01-01"})
    # Suspending LSE-01 does not free the parcel; terminating does.
    ok(seeded, "lease status LSE-01 suspended")
    assert err(seeded, "lease status LSE-02 active") == "lease_overlap"
    ok(seeded, "lease status LSE-01 terminated --on 2026-06-01")
    # LSE-05 (2029-2032, same parcel) still blocks LSE-02 until it too ends.
    assert err(seeded, "lease status LSE-02 active") == "lease_overlap"
    ok(seeded, "lease status LSE-05 terminated --on 2029-06-01")
    assert ok(seeded, "lease status LSE-02 active")["lease"]["status"] == "active"


def test_lease_lifecycle_guards(seeded: Runner) -> None:
    add_lease(seeded, **{"--ends-on": "2026-04-01"})
    assert err(seeded, "lease status LSE-01 suspended") == "bad_transition"
    assert err(seeded, "lease status LSE-01 draft") == "already_in_status"
    ok(seeded, "lease status LSE-01 active")
    ok(seeded, "lease schedule LSE-01")
    assert err(seeded, "lease status LSE-01 expired --on 2026-03-01") == "not_ended"
    assert err(seeded, "lease status LSE-01 expired") == "not_ended"
    assert err(seeded, "lease status LSE-01 terminated") == "date_required"
    # Unpaid rent due by the termination date blocks termination.
    assert err(seeded, "lease status LSE-01 terminated --on 2026-02-15") == "unpaid_rent"
    ok(seeded, "lease pay LSE-01-260101 --amount-usd 1000 --on 2026-01-03")
    ok(seeded, "lease pay LSE-01-260201 --amount-usd 1000 --on 2026-02-03")
    terminated = ok(seeded, "lease status LSE-01 terminated --on 2026-02-15")["lease"]
    assert terminated["status"] == "terminated"
    # March rent, due after termination, was waived by the termination.
    march = ok(seeded, "lease payment LSE-01-260301 --as-of 2026-03-02")["payment"]
    assert march["status"] == "waived"
    assert march["waive_reason"] == "lease terminated"
    assert march["waived_cents"] == 100_000
    assert err(seeded, "lease status LSE-01 active") == "bad_transition"
    assert err(seeded, "lease schedule LSE-01") == "lease_not_active"


def test_lease_expiry_and_suspend_resume(seeded: Runner) -> None:
    _scheduled_lease(seeded, **{"--ends-on": "2026-03-01", "--parcel": "P-EXP"})
    ok(seeded, "lease status LSE-01 suspended")
    # Rent still generates and is payable while suspended.
    assert ok(seeded, "lease schedule LSE-01")["schedule"]["existing_count"] == 2
    ok(seeded, "lease status LSE-01 active")
    expired = ok(seeded, "lease status LSE-01 expired --on 2026-03-01")["lease"]
    assert expired["status"] == "expired"
    # Outstanding rent remains payable after expiry.
    paid = ok(seeded, "lease pay LSE-01-260101 --amount-usd 1000 --on 2026-03-05")["payment"]
    assert paid["status"] == "paid"


def test_lease_validation_errors(seeded: Runner) -> None:
    cases = [
        ({"--ends-on": "2026-01-01"}, "bad_period"),
        ({"--area-m2": "0"}, "non_positive_value"),
        ({"--annual-rent-usd": "-5"}, "negative_value"),
        ({"--escalation-percent": "101"}, "escalation_out_of_range"),
        ({"--escalation-percent": "-1"}, "escalation_out_of_range"),
        ({"--notice-days": "4000"}, "notice_out_of_range"),
        ({"--site": "SITE-99"}, "site_not_found"),
        ({"--landlord": " "}, "blank_value"),
        ({"--starts-on": "2026-13-01"}, "bad_date"),
        ({"--annual-rent-usd": "10.001"}, "fractional_unit"),
    ]
    for index, (over, code) in enumerate(cases):
        status, error = command_error(
            seeded, ("lease", "add"), LEASE_DEFAULTS, f"LSE-B{index}", **over
        )
        assert status == (1 if code == "site_not_found" else 2), over
        assert error == code, over  # type: ignore[index]
    add_lease(seeded)
    status, error = command_error(seeded, ("lease", "add"), LEASE_DEFAULTS, "LSE-01")
    assert status == 1
    assert error == "duplicate_code"  # type: ignore[index]
    assert err(seeded, "lease show LSE-99 --as-of 2026-01-01") == "land_lease_not_found"
    assert err(seeded, "lease payment LSE-99-260101 --as-of 2026-01-01") == (
        "lease_payment_not_found"
    )
    ok(seeded, "site add SITE-OLD --name OldField --kind solar --grid-limit-kw 10")
    ok(seeded, "site status SITE-OLD decommissioned")
    status, error = command_error(
        seeded, ("lease", "add"), LEASE_DEFAULTS, "LSE-OLD", **{"--site": "SITE-OLD"}
    )
    assert status == 1
    assert error == "site_closed"  # type: ignore[index]


def test_lease_list_filters_and_expiry_report(seeded: Runner) -> None:
    active_lease(seeded, "LSE-01", **{"--ends-on": "2027-01-01", "--notice-days": "90"})
    active_lease(
        seeded,
        "LSE-02",
        **{"--parcel": "P-2", "--landlord": "BetaEstates", "--ends-on": "2030-01-01"},
    )
    add_lease(seeded, "LSE-03", **{"--parcel": "P-3"})
    listed = ok(seeded, "lease list --as-of 2026-06-01 --status active")["leases"]
    assert [lease["code"] for lease in listed] == ["LSE-01", "LSE-02"]
    by_landlord = ok(seeded, "lease list --as-of 2026-06-01 --landlord BetaEstates")["leases"]
    assert [lease["code"] for lease in by_landlord] == ["LSE-02"]
    # Notice deadline for LSE-01 is 2026-10-03; inside a 180-day
    # horizon from June, but not yet due.
    expiry_report = report_payload(
        seeded, "expiry_report", "lease expiry-report --as-of 2026-06-01 --within-days 180"
    )
    assert [item["lease"] for item in expiry_report["leases"]] == ["LSE-01"]
    assert expiry_report["leases"][0]["notice_deadline"] == "2026-10-03"
    assert expiry_report["leases"][0]["notice_due"] is False
    # Past the deadline the answer turns negative.
    expiry_report = report_payload(
        seeded, "expiry_report", "lease expiry-report --as-of 2026-11-01", expect=1
    )
    assert expiry_report["notice_due_count"] == 1
    assert expiry_report["leases"][0]["days_to_end"] == 61
    shown = ok(seeded, "lease show LSE-01 --as-of 2026-11-01")["lease"]
    assert shown["notice_due"] is True
    # A lease still active past its end is lapsed.
    expiry_report = report_payload(
        seeded, "expiry_report", "lease expiry-report --as-of 2027-02-01", expect=1
    )
    assert expiry_report["lapsed_count"] == 1
    assert expiry_report["leases"][0]["lapsed"] is True
    assert err(seeded, "lease expiry-report --as-of 2026-01-01 --within-days=-1") == (
        "negative_value"
    )


def test_site_permit_application_to_grant(seeded: Runner) -> None:
    permit = add_permit(seeded)
    assert permit["status"] == "applied"
    assert permit["in_force"] is False
    assert err(seeded, "sitepermit status SP-01 granted") == "issued_required"
    granted = ok(
        seeded,
        "sitepermit status SP-01 granted --issued-on 2026-02-01"
        " --expires-on 2031-02-01 --conditions NoiseLimitsApply",
    )["site_permit"]
    assert granted["status"] == "granted"
    assert granted["in_force"] is True
    assert granted["conditions"] == "NoiseLimitsApply"
    shown = ok(seeded, "sitepermit show SP-01 --as-of 2026-06-01")["site_permit"]
    assert shown["days_to_expiry"] == 1706
    assert shown["expiry"] == "current"
    assert err(seeded, "sitepermit status SP-01 applied") == "bad_transition"
    assert err(seeded, "sitepermit status SP-01 granted") == "already_in_status"
    assert err(seeded, "sitepermit status SP-01 expired --on 2030-01-01") == "not_ended"
    expired = ok(seeded, "sitepermit status SP-01 expired --on 2031-02-01")["site_permit"]
    assert expired["status"] == "expired"
    assert err(seeded, "sitepermit status SP-01 revoked") == "bad_transition"


def test_site_permit_refusal_revocation_and_duplicates(seeded: Runner) -> None:
    add_permit(seeded, "SP-01", **{"--kind": "planning", "--reference": "PL-1"})
    status, error = command_error(
        seeded,
        ("sitepermit", "add"),
        PERMIT_DEFAULTS,
        "SP-02",
        **{"--kind": "planning", "--reference": "PL-1"},
    )
    assert status == 1
    assert error == "duplicate_permit_reference"  # type: ignore[index]
    refused = ok(seeded, "sitepermit status SP-01 refused")["site_permit"]
    assert refused["status"] == "refused"
    # Once refused, the reference can be recorded again on a new application.
    add_permit(seeded, "SP-02", **{"--kind": "planning", "--reference": "PL-1"})
    granted = add_permit(
        seeded,
        "SP-03",
        **{"--kind": "environmental", "--reference": "ENV-1", "--issued-on": "2026-01-01"},
    )
    assert granted["status"] == "granted"
    assert granted["expires_on"] is None
    assert granted["days_to_expiry"] is None
    assert granted["expiry"] == "open_ended"
    assert err(seeded, "sitepermit status SP-03 expired --on 2030-01-01") == "not_ended"
    revoked = ok(seeded, "sitepermit status SP-03 revoked")["site_permit"]
    assert revoked["status"] == "revoked"
    listed = ok(seeded, "sitepermit list --as-of 2026-06-01 --kind planning")["site_permits"]
    assert [p["code"] for p in listed] == ["SP-01", "SP-02"]
    by_status = ok(seeded, "sitepermit list --as-of 2026-06-01 --status revoked")["site_permits"]
    assert [p["code"] for p in by_status] == ["SP-03"]
    assert err(seeded, "sitepermit show SP-99 --as-of 2026-01-01") == "site_permit_not_found"


def test_site_permit_validation(seeded: Runner) -> None:
    cases = [
        ({"--expires-on": "2030-01-01"}, "issued_required"),
        ({"--issued-on": "2026-01-01", "--expires-on": "2026-01-01"}, "bad_period"),
        ({"--authority": " "}, "blank_value"),
        ({"--site": "SITE-99"}, "site_not_found"),
    ]
    for index, (over, code) in enumerate(cases):
        status, error = command_error(
            seeded, ("sitepermit", "add"), PERMIT_DEFAULTS, f"SP-B{index}", **over
        )
        assert error == code, over  # type: ignore[index]
        assert status in (1, 2)


def test_operating_permit_compliance_report(seeded: Runner) -> None:
    # SITE-01 is operating with no permits at all.
    compliance = report_payload(
        seeded, "compliance", "sitepermit compliance --as-of 2026-06-01", expect=1
    )
    assert compliance["operating_sites"] == 1
    assert compliance["compliant_sites"] == 0
    assert compliance["violations"] == [
        {
            "site": "SITE-01",
            "reason": "no_operating_permit",
            "permit": None,
            "expires_on": None,
            "recorded_permits": [],
        }
    ]
    # An applied-for permit does not make the site compliant.
    add_permit(seeded, "SP-01")
    applied_only = report_payload(
        seeded, "compliance", "sitepermit compliance --as-of 2026-06-01", expect=1
    )
    assert applied_only["violations"][0]["recorded_permits"] == ["SP-01"]
    ok(
        seeded,
        "sitepermit status SP-01 granted --issued-on 2026-01-01 --expires-on 2027-01-01",
    )
    compliant = report_payload(seeded, "compliance", "sitepermit compliance --as-of 2026-06-01")
    assert compliant["compliant_sites"] == 1
    # After expiry the same permit is a lapsed violation.
    lapsed = report_payload(
        seeded, "compliance", "sitepermit compliance --as-of 2027-06-01", expect=1
    )
    violation = lapsed["violations"][0]
    assert violation["reason"] == "operating_permit_lapsed"
    assert violation["permit"] == "SP-01"
    assert violation["expires_on"] == "2027-01-01"
    # A planned site is not checked.
    add_second_site(seeded)
    checked = report_payload(seeded, "compliance", "sitepermit compliance --as-of 2026-06-01")
    assert checked["operating_sites"] == 1


def test_site_permit_expiring_report(seeded: Runner) -> None:
    add_permit(
        seeded,
        "SP-SOON",
        **{"--reference": "OP-SOON", "--issued-on": "2025-01-01", "--expires-on": "2026-08-01"},
    )
    add_permit(
        seeded,
        "SP-LATE",
        **{
            "--kind": "building",
            "--reference": "BLD-1",
            "--issued-on": "2025-01-01",
            "--expires-on": "2026-05-01",
        },
    )
    add_permit(
        seeded,
        "SP-FAR",
        **{
            "--kind": "planning",
            "--reference": "PL-9",
            "--issued-on": "2025-01-01",
            "--expires-on": "2030-01-01",
        },
    )
    expiring = report_payload(
        seeded, "expiring", "sitepermit expiring --as-of 2026-06-01 --within-days 90", expect=1
    )
    assert expiring["lapsed_count"] == 1
    assert [p["code"] for p in expiring["permits"]] == ["SP-LATE", "SP-SOON"]
    assert expiring["permits"][0]["expiry"] == "lapsed"
    assert expiring["permits"][1]["expiry"] == "expiring"
    assert expiring["permits"][1]["days_to_expiry"] == 61
    quiet = report_payload(
        seeded, "expiring", "sitepermit expiring --as-of 2026-01-01 --within-days 30"
    )
    assert quiet["count"] == 0


def test_lease_and_permit_text_output(seeded: Runner) -> None:
    _scheduled_lease(seeded, **{"--ends-on": "2026-03-01"})
    status, _, text = seeded("lease", "list", "--as-of", "2026-01-15", as_json=False)
    assert status == 0
    assert "LSE-01" in text and "AcmeFarms" in text
    status, _, text = seeded("lease", "rent-report", "--as-of", "2026-02-15", as_json=False)
    assert status == 1
    assert "overdue_cents: 200000" in text
    add_permit(seeded, "SP-01", **{"--issued-on": "2026-01-01"})
    status, _, text = seeded("sitepermit", "compliance", "--as-of", "2026-06-01", as_json=False)
    assert status == 0
    assert "violation_count: 0" in text


def test_lease_current_rent_before_and_between_anniversaries(seeded: Runner) -> None:
    add_lease(
        seeded,
        **{"--starts-on": "2026-06-01", "--ends-on": "2029-06-01", "--escalation-percent": "10"},
    )
    before = ok(seeded, "lease show LSE-01 --as-of 2026-01-01")["lease"]
    assert before["current_annual_rent_cents"] == 1_200_000
    between = ok(seeded, "lease show LSE-01 --as-of 2027-01-01")["lease"]
    assert between["current_annual_rent_cents"] == 1_200_000  # anniversary not reached
    after = ok(seeded, "lease show LSE-01 --as-of 2027-06-01")["lease"]
    assert after["current_annual_rent_cents"] == 1_320_000


def test_termination_waives_future_rent_with_audit(seeded: Runner) -> None:
    _scheduled_lease(seeded, **{"--ends-on": "2026-05-01"})
    ok(seeded, "lease pay LSE-01-260101 --amount-usd 1000 --on 2026-01-02")
    ok(seeded, "lease status LSE-01 terminated --on 2026-01-15")
    payments = ok(seeded, "lease payments --as-of 2026-06-01 --lease LSE-01")["payments"]
    assert [p["status"] for p in payments] == ["paid", "waived", "waived", "waived"]
    audit = ok(seeded, "audit --entity land_lease --code LSE-01")["audit"]
    waived = [e for e in audit if e["action"] == "lease.future_rent_waived"]
    assert len(waived) == 1
    assert "3 payments" in waived[0]["detail"]


def test_lease_renewal_option_successor(seeded: Runner) -> None:
    active_lease(
        seeded,
        **{"--ends-on": "2028-01-01", "--renewal-option": None},
    )
    assert (
        err(seeded, "lease renew LSE-01 LSE-02 --starts-on 2027-06-01 --ends-on 2030-06-01")
        == "renewal_before_expiry"
    )
    successor = ok(seeded, "lease renew LSE-01 LSE-02 --starts-on 2028-01-01 --ends-on 2031-01-01")[
        "lease"
    ]
    assert successor["status"] == "draft"
    assert successor["parcel_ref"] == "P-9"
    assert successor["landlord"] == "AcmeFarms"
    # Default rent is the escalated rent reached at expiry:
    # two anniversaries at 2.5% on 12000 USD.
    assert successor["annual_rent_cents"] == 1_260_750
    assert successor["note"] == "renewal of LSE-01"
    assert successor["renewal_option"] is True
    # Activation is refused while the old lease is still live on the
    # parcel only if windows overlap; touching windows activate.
    assert ok(seeded, "lease status LSE-02 active")["lease"]["status"] == "active"
    audit = ok(seeded, "audit --entity land_lease --code LSE-02")["audit"]
    assert audit[0]["action"] == "lease.renew"


def test_lease_renewal_guards(seeded: Runner) -> None:
    active_lease(seeded, "LSE-NOOPT", **{"--parcel": "P-NO"})
    assert (
        err(seeded, "lease renew LSE-NOOPT LSE-X --starts-on 2029-01-01 --ends-on 2032-01-01")
        == "no_renewal_option"
    )
    add_lease(seeded, "LSE-DRAFT", **{"--parcel": "P-DR", "--renewal-option": None})
    assert (
        err(seeded, "lease renew LSE-DRAFT LSE-X --starts-on 2029-01-01 --ends-on 2032-01-01")
        == "lease_not_renewable"
    )
    active_lease(seeded, "LSE-01", **{"--renewal-option": None})
    renewed = ok(
        seeded,
        "lease renew LSE-01 LSE-02 --starts-on 2029-01-01 --ends-on 2032-01-01"
        " --annual-rent-usd 15000",
    )["lease"]
    assert renewed["annual_rent_cents"] == 1_500_000
    assert (
        err(seeded, "lease renew LSE-01 LSE-02 --starts-on 2029-01-01 --ends-on 2032-01-01")
        == "duplicate_code"
    )
    assert (
        err(
            seeded,
            "lease renew LSE-01 LSE-03 --starts-on 2032-01-01 --ends-on 2029-01-01",
        )
        == "bad_period"
    )


def test_bulk_import_leases_permits_policies(seeded: Runner, tmp_path: Path) -> None:
    leases_csv = tmp_path / "leases.csv"
    leases_csv.write_text(
        "code,site,landlord,parcel,area_m2,starts_on,ends_on,annual_rent_usd,"
        "escalation_percent,frequency,notice_days,renewal_option\n"
        "LSE-B1,SITE-01,AcmeFarms,P-B1,40000,2026-01-01,2031-01-01,9000,2,quarterly,120,yes\n"
        "LSE-B2,SITE-99,GhostFarms,P-B2,1000,2026-01-01,2027-01-01,1000,,,,\n"
        "LSE-B3,SITE-01,BetaEstates,P-B3,notanumber,2026-01-01,2027-01-01,1000,,,,\n"
    )
    status, payload, _ = seeded("bulk-import", "leases", str(leases_csv))
    assert status == 1  # partial: two of three rows failed
    result = payload["bulk_import"]  # type: ignore[index]
    assert result["imported"] == 1
    assert result["failed"] == 2
    assert [f["line"] for f in result["failures"]] == [3, 4]
    assert result["failures"][0]["error"] == "site_not_found"
    assert result["failures"][1]["error"] == "not_a_number"
    imported = ok(seeded, "lease show LSE-B1 --as-of 2026-06-01")["lease"]
    assert imported["payment_frequency"] == "quarterly"
    assert imported["rent_escalation_bp"] == 200
    assert imported["notice_period_days"] == 120
    assert imported["renewal_option"] is True

    permits_csv = tmp_path / "permits.csv"
    permits_csv.write_text(
        "code,site,kind,authority,reference,issued_on,expires_on,conditions\n"
        "SP-B1,SITE-01,operating,EnergyRegulator,OP-B1,2026-01-01,2031-01-01,NoiseLimits\n"
        "SP-B2,SITE-01,planning,Council,PL-B2,,,\n"
    )
    status, payload, _ = seeded("bulk-import", "sitepermits", str(permits_csv))
    assert status == 0
    assert payload["bulk_import"]["imported"] == 2  # type: ignore[index]
    granted = ok(seeded, "sitepermit show SP-B1 --as-of 2026-06-01")["site_permit"]
    assert granted["status"] == "granted"
    applied = ok(seeded, "sitepermit show SP-B2 --as-of 2026-06-01")["site_permit"]
    assert applied["status"] == "applied"

    policies_csv = tmp_path / "policies.csv"
    policies_csv.write_text(
        "code,site,asset,insurer,kind,starts_on,ends_on,premium_usd,"
        "deductible_usd,cover_limit_usd\n"
        "POL-B1,SITE-01,,ShieldMutual,property,2026-01-01,2027-01-01,4000,500,50000\n"
        "POL-B2,,PV-01,ShieldMutual,cyber,2026-01-01,2027-01-01,900,,20000\n"
        "POL-B3,,,ShieldMutual,liability,2026-01-01,2027-01-01,900,,20000\n"
    )
    status, payload, _ = seeded("bulk-import", "policies", str(policies_csv))
    assert status == 1
    result = payload["bulk_import"]  # type: ignore[index]
    assert result["imported"] == 2
    assert result["failures"][0]["error"] == "cover_scope_required"
    site_policy = ok(seeded, "policy show POL-B1 --as-of 2026-06-01")["policy"]
    assert site_policy["deductible_cents"] == 50_000
    asset_policy = ok(seeded, "policy show POL-B2 --as-of 2026-06-01")["policy"]
    assert asset_policy["asset"] == "PV-01"
    assert asset_policy["deductible_cents"] == 0
