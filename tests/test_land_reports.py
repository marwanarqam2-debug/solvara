"""Land report tests, split from test_land by focus."""

from __future__ import annotations

from tests.conftest import Runner, err, ok, report_payload
from tests.test_land import (
    add_fund,
    add_grant,
    add_habitat,
    add_parcel,
    add_survey,
    approved_grant,
    verified_survey,
)


def test_net_gain_summary_per_site(seeded: Runner) -> None:
    from tests.conftest import add_second_site

    add_second_site(seeded)
    add_parcel(seeded)
    add_habitat(seeded)
    ok(seeded, "habitat status HAB-01 managed --current-units 112.5")
    add_parcel(seeded, "PAR-02", **{"--site": "SITE-02", "--use": "grazing"})
    add_habitat(
        seeded,
        "HAB-02",
        **{"--parcel": "PAR-02", "--baseline-units": "200", "--target-units": "220"},
    )
    ok(seeded, "habitat status HAB-02 managed --current-units 210")
    # SITE-02 gains 5%, below the 10% floor: exit 1 overall.
    report = report_payload(seeded, "net_gain_summary", "habitat net-gain", expect=1)
    assert report["below_required"] is True and report["below_required_count"] == 1
    assert report["baseline_units_milli"] == 300_000
    assert report["current_units_milli"] == 322_500
    assert report["net_gain_bp"] == 750
    sites = {row["site"]: row for row in report["sites"]}
    assert sites["SITE-01"]["meets_required"] is True
    assert sites["SITE-01"]["net_gain_bp"] == 1_250
    assert sites["SITE-02"]["meets_required"] is False
    assert sites["SITE-02"]["shortfall_units_milli"] == 10_000
    # A 5% requirement passes both; a single-site view passes SITE-01.
    relaxed = report_payload(
        seeded, "net_gain_summary", "habitat net-gain --required-gain-percent 5"
    )
    assert relaxed["below_required"] is False
    one = report_payload(seeded, "net_gain_summary", "habitat net-gain --site SITE-01")
    assert one["site_count"] == 1 and one["net_gain_bp"] == 1_250
    assert err(seeded, "habitat net-gain --required-gain-percent -1") == "bad_threshold"
    assert err(seeded, "habitat net-gain --site SITE-99") == "site_not_found"
    # A failed habitat stays in the baseline denominator.
    ok(seeded, "habitat status HAB-02 failed --current-units 180")
    after = report_payload(seeded, "net_gain_summary", "habitat net-gain --site SITE-02", expect=1)
    assert after["sites"][0]["baseline_units_milli"] == 200_000
    assert after["sites"][0]["failed_count"] == 1
    assert after["net_gain_bp"] == -1_000


def test_survey_recency_report(seeded: Runner) -> None:
    add_parcel(seeded)  # acquired 2025-01-15, never surveyed
    add_parcel(seeded, "PAR-02", **{"--acquired-on": "2026-11-01", "--use": "grazing"})
    add_parcel(seeded, "PAR-03", **{"--use": "access"})
    verified_survey(seeded, "SUR-03", **{"--parcel": "PAR-03"})
    add_parcel(seeded, "PAR-04", **{"--use": "other"})
    add_survey(seeded, "SUR-04", **{"--parcel": "PAR-04"})  # draft only
    add_parcel(seeded, "PAR-05", **{"--use": "array"})
    ok(seeded, "parcel status PAR-05 returned")
    report = report_payload(
        seeded, "survey_recency", "survey recency --as-of 2026-12-01 --months 12", expect=1
    )
    assert report["parcel_count"] == 4  # returned parcel excluded
    assert report["stale_count"] == 2
    assert report["never_surveyed_count"] == 3
    rows = {row["parcel"]: row for row in report["parcels"]}
    assert rows["PAR-01"]["stale"] is True and rows["PAR-01"]["due_on"] == "2026-01-15"
    assert rows["PAR-02"]["stale"] is False  # acquired inside the interval
    assert rows["PAR-03"]["stale"] is False and rows["PAR-03"]["due_on"] == "2027-06-01"
    assert rows["PAR-04"]["stale"] is True  # a draft is not evidence
    assert rows["PAR-03"]["months_since_evidence"] == 6
    fresh = report_payload(
        seeded, "survey_recency", "survey recency --as-of 2026-01-15 --months 12"
    )
    assert fresh["stale_count"] == 0
    assert err(seeded, "survey recency --as-of 2026-12-01 --months 0") == "non_positive_value"


def test_fund_utilisation_report(seeded: Runner) -> None:
    add_fund(seeded)
    approved_grant(seeded)
    ok(seeded, "community grant-status GR-01 paid --on 2026-03-20", actor="finance")
    add_grant(
        seeded,
        "GR-02",
        **{"--beneficiary": "Playground", "--amount": "1000", "--application-on": "2026-05-01"},
    )
    add_grant(
        seeded,
        "GR-03",
        **{"--beneficiary": "Library", "--amount": "500", "--application-on": "2027-01-15"},
    )
    report = report_payload(seeded, "fund_utilisation", "community utilisation --year 2026")
    assert report["fund_count"] == 1
    assert report["committed_cents"] == 600_000 and report["paid_cents"] == 600_000
    assert report["remaining_cents"] == 400_000
    fund = report["funds"][0]
    assert fund["utilisation_bp"] == 6_000 and fund["pending_cents"] == 100_000
    assert fund["grant_count"] == 2
    assert fund["beneficiaries"] == ["Playground", "VillageHall"]
    next_year = report_payload(
        seeded, "fund_utilisation", "community utilisation --year 2027 --fund FUND-01"
    )
    assert next_year["funds"][0]["pending_cents"] == 50_000
    assert next_year["funds"][0]["remaining_cents"] == 1_000_000
    add_fund(seeded, "FUND-02", **{"--annual-amount": "5000"})
    only = report_payload(
        seeded, "fund_utilisation", "community utilisation --year 2026 --fund FUND-02"
    )
    assert [row["fund"] for row in only["funds"]] == ["FUND-02"]
    assert err(seeded, "community utilisation --year 1800") == "bad_year"
    assert err(seeded, "community utilisation --year 2026 --fund FUND-99") == (
        "community_fund_not_found"
    )


def test_land_reports_empty(seeded: Runner) -> None:
    gain = report_payload(seeded, "net_gain_summary", "habitat net-gain --site SITE-01", expect=1)
    assert gain["site_count"] == 1 and gain["net_gain_bp"] is None
    assert gain["below_required"] is True
    register = report_payload(seeded, "parcel_register", "parcel register")
    assert register["parcel_count"] == 0 and register["by_use"] == []
    recency = report_payload(seeded, "survey_recency", "survey recency --as-of 2026-12-01")
    assert recency["parcel_count"] == 0 and recency["stale_found"] is False
    utilisation = report_payload(seeded, "fund_utilisation", "community utilisation --year 2026")
    assert utilisation["fund_count"] == 0 and utilisation["committed_cents"] == 0
    ledger = report_payload(seeded, "works_ledger", "landwork ledger")
    assert ledger["count"] == 0 and ledger["entries"] == []
    grazing = report_payload(seeded, "grazing_summary", "grazing summary")
    assert grazing["active_count"] == 0 and grazing["sites"] == []
    for text in (
        "parcel list",
        "habitat list",
        "survey list",
        "landwork list",
        "community fund-list",
        "community grant-list",
        "grazing list",
    ):
        assert ok(seeded, text)["count"] == 0, text
