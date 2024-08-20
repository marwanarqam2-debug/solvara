"""Contract expiry horizon: bands, exposure, successor evidence.

Everything is seeded through the CLI entry point (sites, contracts
and their lifecycle transitions); the report itself is read-only.
``AS_OF`` is 2026-06-15, so band-boundary ends are: expired
2026-06-15, 1d 2026-06-16, 30d 2026-07-15, 31d 2026-07-16, 90d
2026-09-13, 91d 2026-09-14, 180d 2026-12-12, 181d 2026-12-13,
365d 2027-06-15, 366d 2027-06-16.
"""

from __future__ import annotations

import pytest

from solvara.cli_mutating import MUTATING
from tests.conftest import Runner

AS_OF = "2026-06-15"


def horizon(run: Runner, as_of: str = AS_OF, *extra: str) -> tuple[int, dict, str]:  # type: ignore[type-arg]
    status, payload, text = run("contract", "horizon", "--as-of", as_of, *extra)
    report = (
        payload["contract_horizon"]
        if isinstance(payload, dict) and "contract_horizon" in payload
        else {}
    )
    return status, report, text


def item(report: dict, code: str) -> dict:  # type: ignore[type-arg]
    return next(entry for entry in report["contracts"] if entry["code"] == code)


def band(report: dict, name: str) -> dict:  # type: ignore[type-arg]
    return next(entry for entry in report["bands"] if entry["band"] == name)


def add_site(run: Runner, code: str) -> None:
    status, payload, _ = run(
        "site", "add", code, "--name", code, "--kind", "hybrid", "--grid-limit-kw", "500"
    )
    assert status == 0, payload


def contract(
    run: Runner,
    code: str,
    *,
    site: str = "SITE-01",
    kind: str = "ppa",
    counterparty: str = "Grid Buyer Ltd",
    starts: str = "2026-01-01",
    ends: str = "2027-01-01",
    cycle: str = "monthly",
    fee: str = "50",
    status: str = "active",
) -> None:
    """Add one contract and drive it to ``status`` via the lifecycle."""
    created, payload, _ = run(
        "contract",
        "add",
        code,
        "--site",
        site,
        "--counterparty",
        counterparty,
        "--kind",
        kind,
        "--starts-on",
        starts,
        "--ends-on",
        ends,
        "--billing-cycle",
        cycle,
        "--fixed-fee-usd",
        fee,
    )
    assert created == 0, payload
    moves = {
        "draft": [],
        "active": ["active"],
        "suspended": ["active", "suspended"],
        "expired": ["active", "expired"],
        "terminated": ["terminated"],
    }[status]
    for move in moves:
        moved, payload, _ = run("contract", "status", code, move)
        assert moved == 0, (code, move, payload)


def test_empty_fleet_is_compliant(run: Runner) -> None:
    status, report, _ = horizon(run)
    assert status == 0
    assert report["as_of"] == AS_OF
    assert report["within_days"] == 365
    assert report["warn_days"] == 90
    assert report["horizon"] == "2027-06-15"
    assert report["warn_horizon"] == "2026-09-13"
    assert report["site"] is None
    assert report["kind"] is None
    assert report["contracts"] == []
    assert report["expiring"] == []
    assert report["expired_active"] == []
    assert report["expired_suspended"] == []
    assert report["warn_uncovered"] == []
    assert report["sites"] == []
    assert report["counterparties"] == []
    assert report["compliant"] is True
    assert [entry["band"] for entry in report["bands"]] == [
        "expired",
        "1_30",
        "31_90",
        "91_180",
        "181_365",
        "over_365",
    ]
    assert all(entry["count"] == 0 for entry in report["bands"])
    assert [entry["within_days"] for entry in report["cumulative"]] == [30, 90, 180, 365]
    assert [entry["kind"] for entry in report["by_kind"]] == [
        "ppa",
        "offtake",
        "lease",
        "service",
    ]
    assert report["rules"]["window"] == "half-open [starts_on, ends_on)"
    assert report["rules"]["live_statuses"] == ["active", "suspended"]
    rollup = report["rollup"]
    assert rollup["total"] == 0
    assert rollup["live"] == 0
    assert rollup["nearest_expiry"] is None
    assert rollup["compliant"] is True


def test_seeded_site_without_contracts_still_rolls_up(seeded: Runner) -> None:
    add_site(seeded, "SITE-02")
    status, report, _ = horizon(seeded)
    assert status == 0
    assert [row["site"] for row in report["sites"]] == ["SITE-01", "SITE-02"]
    for row in report["sites"]:
        assert row["total"] == 0
        assert row["live"] == 0
        assert row["annualised_live_cents"] == 0
        assert row["nearest_expiry_days"] is None
        assert row["compliant"] is True


@pytest.mark.parametrize(
    ("ends", "days", "expected_band"),
    [
        ("2026-06-14", -1, "expired"),
        ("2026-06-15", 0, "expired"),
        ("2026-06-16", 1, "1_30"),
        ("2026-07-15", 30, "1_30"),
        ("2026-07-16", 31, "31_90"),
        ("2026-09-13", 90, "31_90"),
        ("2026-09-14", 91, "91_180"),
        ("2026-12-12", 180, "91_180"),
        ("2026-12-13", 181, "181_365"),
        ("2027-06-15", 365, "181_365"),
        ("2027-06-16", 366, "over_365"),
    ],
)
def test_band_boundaries_are_half_open(
    seeded: Runner, ends: str, days: int, expected_band: str
) -> None:
    contract(seeded, "CON-01", ends=ends)
    # warn-days 0 isolates banding from the uncovered-expiry alert;
    # an expired-but-active contract still fails on its own.
    status, report, _ = horizon(seeded, AS_OF, "--warn-days", "0")
    entry = item(report, "CON-01")
    assert entry["days_to_expiry"] == days
    assert entry["band"] == expected_band
    assert band(report, expected_band)["count"] == 1
    assert sum(entry_["count"] for entry_ in report["bands"]) == 1
    if days <= 0:
        assert status == 1
        assert entry["classification"] == "expired_active"
        assert entry["in_force"] is False
        assert entry["days_overdue"] == -days
        assert "expired_but_active" in entry["flags"]
        assert [row["code"] for row in report["expired_active"]] == ["CON-01"]
        assert report["expiring"] == []
    else:
        assert status == 0
        assert entry["classification"] == "in_force"
        assert entry["in_force"] is True
        assert entry["days_overdue"] == 0
        assert [row["code"] for row in report["expiring"]] == (["CON-01"] if days <= 365 else [])
    for cumulative in report["cumulative"]:
        assert cumulative["count"] == (1 if 0 < days <= cumulative["within_days"] else 0)


def test_fleet_bands_exposure_and_rollups(seeded: Runner) -> None:
    add_site(seeded, "SITE-02")
    add_site(seeded, "SITE-03")
    contract(seeded, "CON-A", ends="2026-07-15", fee="50")
    contract(
        seeded,
        "CON-B",
        kind="offtake",
        starts="2025-09-13",
        ends="2026-09-13",
        cycle="quarterly",
        fee="300",
    )
    contract(
        seeded,
        "CON-C",
        site="SITE-02",
        kind="lease",
        counterparty="Landlord LLP",
        starts="2025-12-12",
        ends="2026-12-12",
        cycle="annual",
        fee="1200",
    )
    contract(
        seeded,
        "CON-D",
        site="SITE-02",
        kind="service",
        counterparty="Vendor Inc",
        starts="2026-06-01",
        ends="2027-06-16",
        fee="0",
    )
    contract(
        seeded,
        "CON-E",
        kind="lease",
        counterparty="Landlord LLP",
        ends="2026-06-16",
        fee="10",
        status="suspended",
    )
    # Draft successor covers CON-A; a stale draft is pipeline history.
    contract(
        seeded,
        "CON-A2",
        starts="2026-07-15",
        ends="2027-07-15",
        fee="60",
        status="draft",
    )
    contract(
        seeded,
        "CON-F",
        site="SITE-02",
        ends="2026-06-01",
        status="draft",
    )
    status, report, _ = horizon(seeded)
    # CON-B (90d) and CON-E (1d, suspended) are uncovered in warn.
    assert status == 1
    assert report["compliant"] is False
    assert [row["code"] for row in report["warn_uncovered"]] == ["CON-E", "CON-B"]
    assert [row["code"] for row in report["expiring"]] == [
        "CON-E",
        "CON-A",
        "CON-B",
        "CON-C",
    ]
    assert band(report, "expired")["count"] == 0
    first = band(report, "1_30")
    assert first["count"] == 2
    assert first["active"] == 1
    assert first["suspended"] == 1
    assert first["annualised_fixed_fee_cents"] == 72000
    assert first["remaining_fixed_fee_cents"] == 11000
    assert first["uncovered"] == 1
    assert band(report, "31_90")["annualised_fixed_fee_cents"] == 120000
    assert band(report, "91_180")["annualised_fixed_fee_cents"] == 120000
    assert band(report, "181_365")["count"] == 0
    over = band(report, "over_365")
    assert over["count"] == 1
    assert over["unpriced"] == 1
    assert over["annualised_fixed_fee_cents"] == 0
    assert [row["count"] for row in report["cumulative"]] == [2, 3, 4, 4]
    assert [row["annualised_fixed_fee_cents"] for row in report["cumulative"]] == [
        72000,
        192000,
        312000,
        312000,
    ]
    rollup = report["rollup"]
    assert rollup["total"] == 7
    assert rollup["live"] == 5
    assert rollup["in_force"] == 5
    assert rollup["stale_drafts"] == 1
    assert rollup["expiring_within_days"] == 4
    assert rollup["uncovered_within_warn"] == 2
    assert rollup["annualised_live_cents"] == 312000
    assert rollup["annualised_expiring_cents"] == 312000
    assert rollup["unpriced_live"] == 1
    assert rollup["nearest_expiry"] == {
        "code": "CON-E",
        "ends_on": "2026-06-16",
        "days_to_expiry": 1,
    }
    sites = {row["site"]: row for row in report["sites"]}
    assert sites["SITE-01"]["total"] == 4
    assert sites["SITE-01"]["live"] == 3
    assert sites["SITE-01"]["annualised_live_cents"] == 192000
    assert sites["SITE-01"]["uncovered_within_warn"] == 2
    assert sites["SITE-01"]["nearest_expiry_days"] == 1
    assert sites["SITE-01"]["compliant"] is False
    assert sites["SITE-02"]["total"] == 3
    assert sites["SITE-02"]["live"] == 2
    assert sites["SITE-02"]["annualised_live_cents"] == 120000
    assert sites["SITE-02"]["compliant"] is True
    assert sites["SITE-03"]["total"] == 0
    assert sites["SITE-03"]["compliant"] is True
    # Counterparties sort by annualised live exposure, then name.
    assert [row["counterparty"] for row in report["counterparties"]] == [
        "Grid Buyer Ltd",
        "Landlord LLP",
        "Vendor Inc",
    ]
    buyer = report["counterparties"][0]
    assert buyer["total"] == 4  # includes both drafts
    assert buyer["live"] == 2
    assert buyer["annualised_live_cents"] == 180000
    landlord = report["counterparties"][1]
    assert landlord["live"] == 2
    assert landlord["annualised_live_cents"] == 132000
    assert landlord["nearest_expiry_days"] == 1
    kinds = {row["kind"]: row for row in report["by_kind"]}
    assert kinds["ppa"]["count"] == 1  # live only; drafts excluded
    assert kinds["lease"]["count"] == 2
    assert kinds["lease"]["active"] == 1
    assert kinds["lease"]["suspended"] == 1
    assert kinds["service"]["unpriced"] == 1
    covered = item(report, "CON-A")
    assert covered["renewal_covered"] is True
    assert covered["successor"]["code"] == "CON-A2"
    assert covered["successor"]["status"] == "draft"
    assert covered["successor"]["gap_days"] == 0
    assert "successor_draft" in covered["flags"]
    assert "uncovered_renewal" not in covered["flags"]
    stale = item(report, "CON-F")
    assert stale["classification"] == "draft"
    assert stale["band"] is None
    assert stale["successor"] is None
    assert "stale_draft" in stale["flags"]


def test_expired_statuses_and_exit_rule(seeded: Runner) -> None:
    add_site(seeded, "SITE-02")
    contract(seeded, "CON-OLD", ends="2026-05-16")  # 30d overdue, active
    contract(seeded, "CON-NEW", kind="offtake", ends="2026-06-15")  # ends on as-of
    contract(
        seeded,
        "CON-SUS",
        site="SITE-02",
        ends="2026-06-01",
        status="suspended",
    )
    contract(
        seeded,
        "CON-DONE",
        site="SITE-02",
        kind="offtake",
        starts="2025-01-01",
        ends="2026-01-01",
        status="expired",
    )
    contract(
        seeded,
        "CON-TERM",
        kind="lease",
        ends="2026-06-01",
        status="terminated",
    )
    status, report, _ = horizon(seeded)
    assert status == 1
    # Most overdue first; ending on the as-of day already lapsed.
    assert [row["code"] for row in report["expired_active"]] == ["CON-OLD", "CON-NEW"]
    assert [row["days_overdue"] for row in report["expired_active"]] == [30, 0]
    assert [row["code"] for row in report["expired_suspended"]] == ["CON-SUS"]
    assert band(report, "expired")["count"] == 3
    assert band(report, "expired")["active"] == 2
    assert band(report, "expired")["suspended"] == 1
    assert report["rollup"]["expired_active"] == 2
    assert report["rollup"]["expired_suspended"] == 1
    assert report["rollup"]["in_force"] == 0
    assert report["rollup"]["nearest_expiry"] is None
    assert item(report, "CON-DONE")["classification"] == "expired"
    assert item(report, "CON-DONE")["band"] is None
    assert item(report, "CON-DONE")["days_overdue"] == 0
    assert item(report, "CON-TERM")["classification"] == "terminated"
    assert "expired_but_suspended" in item(report, "CON-SUS")["flags"]


def test_expired_suspended_alone_does_not_fail(seeded: Runner) -> None:
    contract(seeded, "CON-SUS", ends="2026-06-01", status="suspended")
    contract(seeded, "CON-DRAFT", kind="offtake", ends="2026-06-01", status="draft")
    status, report, _ = horizon(seeded)
    assert status == 0
    assert report["compliant"] is True
    assert report["rollup"]["expired_suspended"] == 1
    assert report["rollup"]["stale_drafts"] == 1


def test_covered_successor_passes_and_gap_fails(seeded: Runner) -> None:
    contract(seeded, "CON-01", ends="2026-07-15")
    contract(seeded, "CON-02", starts="2026-07-15", ends="2027-07-15", status="draft")
    status, report, _ = horizon(seeded)
    assert status == 0
    assert report["warn_uncovered"] == []
    assert item(report, "CON-01")["renewal_covered"] is True


def test_gap_successor_is_evidence_not_cover(seeded: Runner) -> None:
    contract(seeded, "CON-01", ends="2026-07-15")
    contract(seeded, "CON-02", starts="2026-08-01", ends="2027-08-01", status="draft")
    status, report, _ = horizon(seeded)
    assert status == 1
    entry = item(report, "CON-01")
    assert entry["successor"]["code"] == "CON-02"
    assert entry["successor"]["gap_days"] == 17
    assert entry["successor"]["covered"] is False
    assert entry["renewal_covered"] is False
    assert "renewal_gap" in entry["flags"]
    assert "uncovered_renewal" in entry["flags"]
    assert [row["code"] for row in report["warn_uncovered"]] == ["CON-01"]


def test_warn_boundary_and_within_days_are_independent(seeded: Runner) -> None:
    contract(seeded, "CON-90", ends="2026-09-13")
    contract(seeded, "CON-91", kind="offtake", ends="2026-09-14")
    status, report, _ = horizon(seeded, AS_OF, "--within-days", "10")
    # Expiring list is bounded by within-days; the warn alert is not.
    assert status == 1
    assert report["expiring"] == []
    assert [row["code"] for row in report["warn_uncovered"]] == ["CON-90"]
    assert "expiring_within_warn" not in item(report, "CON-91")["flags"]
    status, report, _ = horizon(seeded, AS_OF, "--warn-days", "91")
    assert status == 1
    assert [row["code"] for row in report["warn_uncovered"]] == ["CON-90", "CON-91"]
    status, report, _ = horizon(seeded, AS_OF, "--warn-days", "89")
    assert status == 0
    assert report["warn_uncovered"] == []
    assert report["warn_horizon"] == "2026-09-12"


def test_within_days_bounds_expiring_list(seeded: Runner) -> None:
    contract(seeded, "CON-01", ends="2026-07-15")
    for within, expected in (("0", []), ("29", []), ("30", ["CON-01"]), ("31", ["CON-01"])):
        status, report, _ = horizon(seeded, AS_OF, "--within-days", within, "--warn-days", "0")
        assert status == 0
        assert [row["code"] for row in report["expiring"]] == expected
        assert report["rollup"]["expiring_within_days"] == len(expected)


def test_successor_must_match_site_kind_and_outlive(seeded: Runner) -> None:
    add_site(seeded, "SITE-02")
    contract(seeded, "CON-01", ends="2026-07-15")
    # Wrong kind, wrong site, terminated, and ending no later: none count.
    contract(
        seeded,
        "CON-KIND",
        kind="offtake",
        starts="2026-07-15",
        ends="2027-07-15",
        status="draft",
    )
    contract(
        seeded,
        "CON-SITE",
        site="SITE-02",
        starts="2026-07-15",
        ends="2027-07-15",
        status="draft",
    )
    contract(
        seeded,
        "CON-TERM",
        starts="2026-07-15",
        ends="2027-07-15",
        status="terminated",
    )
    contract(seeded, "CON-SHORT", starts="2026-02-01", ends="2026-07-15", status="draft")
    status, report, _ = horizon(seeded)
    assert status == 1
    assert item(report, "CON-01")["successor"] is None
    assert item(report, "CON-01")["renewal_covered"] is False


def test_earliest_successor_wins_and_counterparty_is_named(seeded: Runner) -> None:
    contract(seeded, "CON-01", ends="2026-07-15")
    contract(
        seeded,
        "CON-LATE",
        starts="2026-07-20",
        ends="2027-07-20",
        counterparty="Other Buyer",
        status="draft",
    )
    contract(
        seeded,
        "CON-EARLY",
        starts="2026-07-01",
        ends="2027-07-01",
        counterparty="Other Buyer",
        status="draft",
    )
    status, report, _ = horizon(seeded)
    assert status == 0
    successor = item(report, "CON-01")["successor"]
    assert successor["code"] == "CON-EARLY"
    assert successor["same_counterparty"] is False
    assert successor["counterparty"] == "Other Buyer"
    assert successor["covered"] is True
    assert successor["gap_days"] == 0


def test_active_successor_starting_at_end_covers(seeded: Runner) -> None:
    contract(seeded, "CON-01", ends="2026-07-15")
    contract(seeded, "CON-02", starts="2026-07-15", ends="2027-07-15")
    status, report, _ = horizon(seeded)
    assert status == 0
    entry = item(report, "CON-01")
    assert entry["successor"]["status"] == "active"
    assert "successor_draft" not in entry["flags"]
    # The successor itself is not yet started at the as-of day.
    assert item(report, "CON-02")["classification"] == "not_yet_started"


def test_earlier_starting_longer_contract_is_not_a_successor(seeded: Runner) -> None:
    contract(seeded, "CON-01", starts="2026-03-01", ends="2026-07-15")
    contract(seeded, "CON-OLD", starts="2025-01-01", ends="2027-01-01", status="draft")
    status, report, _ = horizon(seeded)
    assert status == 1
    assert item(report, "CON-01")["successor"] is None


def test_expired_active_fails_even_with_covering_successor(seeded: Runner) -> None:
    contract(seeded, "CON-01", ends="2026-06-01")
    contract(seeded, "CON-02", starts="2026-06-01", ends="2027-06-01")
    status, report, _ = horizon(seeded)
    assert status == 1
    assert item(report, "CON-01")["renewal_covered"] is True
    assert [row["code"] for row in report["expired_active"]] == ["CON-01"]


def test_value_annualisation_and_remaining_windows(seeded: Runner) -> None:
    add_site(seeded, "SITE-02")
    # Anchored monthly windows from Jan 31 clamp to Feb 28, then
    # Mar 31; at Jun 15 three windows still run to Aug 31.
    contract(seeded, "CON-M", starts="2026-01-31", ends="2026-08-31", fee="50.25")
    contract(
        seeded,
        "CON-Q",
        kind="offtake",
        starts="2026-01-01",
        ends="2027-01-01",
        cycle="quarterly",
        fee="100.10",
    )
    contract(
        seeded,
        "CON-Y",
        site="SITE-02",
        kind="lease",
        starts="2025-07-01",
        ends="2026-07-01",
        cycle="annual",
        fee="1200",
    )
    contract(seeded, "CON-Z", site="SITE-02", kind="service", ends="2027-01-01", fee="0")
    status, report, _ = horizon(seeded, AS_OF, "--warn-days", "0")
    assert status == 0
    monthly = item(report, "CON-M")
    assert monthly["fixed_fee_cents"] == 5025
    assert monthly["annualised_fixed_fee_cents"] == 60300
    assert monthly["annualised_fixed_fee_usd"] == "603.00"
    assert monthly["remaining_periods"] == 3
    assert monthly["remaining_fixed_fee_cents"] == 15075
    quarterly = item(report, "CON-Q")
    assert quarterly["annualised_fixed_fee_cents"] == 40040
    assert quarterly["remaining_periods"] == 3
    assert quarterly["remaining_fixed_fee_cents"] == 30030
    annual = item(report, "CON-Y")
    assert annual["annualised_fixed_fee_cents"] == 120000
    assert annual["remaining_periods"] == 1
    assert annual["remaining_fixed_fee_cents"] == 120000
    zero = item(report, "CON-Z")
    assert zero["annualised_fixed_fee_cents"] == 0
    assert "zero_fixed_fee" in zero["flags"]
    assert report["rollup"]["unpriced_live"] == 1
    assert report["rollup"]["annualised_live_cents"] == 220340
    assert report["rollup"]["remaining_live_cents"] == 165105


def test_term_progress_is_clamped_basis_points(seeded: Runner) -> None:
    contract(seeded, "CON-01", starts="2026-01-01", ends="2027-01-01")
    contract(seeded, "CON-02", kind="offtake", starts="2026-07-01", ends="2027-07-01")
    contract(seeded, "CON-03", kind="lease", starts="2025-01-01", ends="2026-01-01")
    _, report, _ = horizon(seeded, AS_OF, "--warn-days", "0")
    # 165 of 365 days elapsed, half-up basis points.
    assert item(report, "CON-01")["term_days"] == 365
    assert item(report, "CON-01")["term_progress_bp"] == 4521
    assert item(report, "CON-02")["term_progress_bp"] == 0
    assert item(report, "CON-03")["term_progress_bp"] == 10000


def test_not_yet_started_is_pipeline_not_expiring(seeded: Runner) -> None:
    contract(seeded, "CON-FUTURE", starts="2026-07-01", ends="2026-07-20")
    contract(
        seeded,
        "CON-FUTURE-SUS",
        kind="offtake",
        starts="2026-07-01",
        ends="2026-07-20",
        status="suspended",
    )
    status, report, _ = horizon(seeded)
    assert status == 0
    assert report["expiring"] == []
    assert report["warn_uncovered"] == []
    assert all(entry["count"] == 0 for entry in report["bands"])
    assert report["rollup"]["not_yet_started"] == 2
    assert report["rollup"]["live"] == 2
    assert report["rollup"]["in_force"] == 0
    entry = item(report, "CON-FUTURE")
    assert entry["classification"] == "not_yet_started"
    assert entry["band"] is None
    assert entry["days_to_expiry"] == 35
    assert entry["remaining_periods"] == 1
    assert "not_yet_started" in entry["flags"]
    assert "expiring_within_warn" not in entry["flags"]


def test_site_and_kind_filters_scope_the_report(seeded: Runner) -> None:
    add_site(seeded, "SITE-02")
    contract(seeded, "CON-01", ends="2026-07-15")
    contract(seeded, "CON-02", starts="2026-07-15", ends="2027-07-15", status="draft")
    contract(seeded, "CON-03", site="SITE-02", ends="2026-07-15")
    contract(seeded, "CON-04", kind="lease", ends="2026-07-15")
    status, report, _ = horizon(seeded, AS_OF, "--site", "SITE-01")
    assert status == 1  # CON-04 lease is uncovered; CON-01 is covered
    assert report["site"] == "SITE-01"
    assert [row["site"] for row in report["sites"]] == ["SITE-01"]
    assert {row["code"] for row in report["contracts"]} == {"CON-01", "CON-02", "CON-04"}
    assert item(report, "CON-01")["renewal_covered"] is True
    status, report, _ = horizon(seeded, AS_OF, "--kind", "ppa")
    assert status == 1  # CON-03 at SITE-02 is uncovered
    assert report["kind"] == "ppa"
    assert {row["code"] for row in report["contracts"]} == {"CON-01", "CON-02", "CON-03"}
    assert item(report, "CON-01")["successor"]["code"] == "CON-02"
    assert [row["kind"] for row in report["by_kind"]] == [
        "ppa",
        "offtake",
        "lease",
        "service",
    ]
    status, report, _ = horizon(seeded, AS_OF, "--site", "SITE-02", "--kind", "lease")
    assert status == 0
    assert report["contracts"] == []
    assert report["sites"][0]["site"] == "SITE-02"
    assert report["sites"][0]["total"] == 0


def test_unknown_site_is_an_error_not_an_empty_report(seeded: Runner) -> None:
    status, payload, _ = seeded("contract", "horizon", "--as-of", AS_OF, "--site", "NOPE-01")
    assert status == 1
    assert payload["error"] == "site_not_found"  # type: ignore[index]


@pytest.mark.parametrize(
    ("extra", "code"),
    [
        (("--within-days", "-1"), "negative_value"),
        (("--warn-days", "-5"), "negative_value"),
    ],
)
def test_negative_windows_are_refused(seeded: Runner, extra: tuple[str, ...], code: str) -> None:
    status, payload, _ = seeded("contract", "horizon", "--as-of", AS_OF, *extra)
    assert status == 2
    assert payload["error"] == code  # type: ignore[index]


def test_bad_as_of_is_refused(seeded: Runner) -> None:
    status, payload, _ = seeded("contract", "horizon", "--as-of", "15-06-2026")
    assert status == 2
    assert payload["error"] == "bad_date"  # type: ignore[index]


def test_missing_as_of_and_bad_kind_are_argparse_errors(seeded: Runner) -> None:
    with pytest.raises(SystemExit):
        seeded("contract", "horizon")
    with pytest.raises(SystemExit):
        seeded("contract", "horizon", "--as-of", AS_OF, "--kind", "bogus")
    with pytest.raises(SystemExit):
        seeded("contract", "horizon", "--as-of", AS_OF, "--within-days", "soon")


def test_huge_windows_cap_at_the_calendar_end(seeded: Runner) -> None:
    contract(seeded, "CON-01", starts="9999-01-01", ends="9999-12-31")
    status, report, _ = horizon(
        seeded, "9999-12-30", "--within-days", "999999", "--warn-days", "999999"
    )
    assert status == 1  # expiring tomorrow, uncovered
    assert report["horizon"] == "9999-12-31"
    assert report["warn_horizon"] == "9999-12-31"
    assert item(report, "CON-01")["days_to_expiry"] == 1
    status, report, _ = horizon(seeded, "9999-12-31", "--warn-days", "0")
    assert status == 1
    assert item(report, "CON-01")["classification"] == "expired_active"


def test_counterparty_ties_sort_by_name(seeded: Runner) -> None:
    add_site(seeded, "SITE-02")
    contract(seeded, "CON-01", counterparty="Zeta Buyer", ends="2027-06-16")
    contract(
        seeded,
        "CON-02",
        site="SITE-02",
        counterparty="Alpha Buyer",
        ends="2027-06-16",
    )
    _, report, _ = horizon(seeded, AS_OF, "--warn-days", "0")
    assert [row["counterparty"] for row in report["counterparties"]] == [
        "Alpha Buyer",
        "Zeta Buyer",
    ]


def test_contracts_sort_by_end_then_code(seeded: Runner) -> None:
    add_site(seeded, "SITE-02")
    contract(seeded, "CON-B", ends="2027-01-01")
    contract(seeded, "CON-A", site="SITE-02", ends="2027-01-01")
    contract(seeded, "CON-C", kind="offtake", ends="2026-12-01")
    _, report, _ = horizon(seeded, AS_OF, "--warn-days", "0")
    assert [row["code"] for row in report["contracts"]] == ["CON-C", "CON-A", "CON-B"]


def test_text_output_names_the_findings(seeded: Runner) -> None:
    contract(seeded, "CON-OLD", ends="2026-06-01")
    contract(seeded, "CON-SOON", kind="offtake", ends="2026-07-15")
    contract(seeded, "CON-FAR", kind="lease", ends="2026-12-12")
    status, _, text = seeded("contract", "horizon", "--as-of", AS_OF, as_json=False)
    assert status == 1
    assert "fleet contract horizon as of 2026-06-15: 3 contracts" in text
    assert "1 expired but active" in text
    assert "expired active CON-OLD (ppa) at SITE-01" in text
    assert "14d overdue" in text
    assert "uncovered CON-SOON (offtake) at SITE-01" in text
    assert "no covering successor" in text
    assert "expiring CON-FAR (lease) at SITE-01" in text
    assert "[91_180]" in text
    assert "annualised cents" in text
    assert "counterparty" in text


def test_report_is_read_only_and_not_mutating(seeded: Runner) -> None:
    contract(seeded, "CON-01", ends="2026-07-15")
    assert ("contract", "horizon") not in MUTATING
    first_status, first, _ = horizon(seeded)
    second_status, second, _ = horizon(seeded)
    assert first_status == second_status == 1
    assert first == second
    status, payload, _ = seeded("contract", "show", "CON-01")
    assert status == 0
    assert payload["contract"]["status"] == "active"  # type: ignore[index]
    status, payload, _ = seeded("billing", "list")
    assert status == 0
    assert payload["billing_periods"] == []  # type: ignore[index]


def test_suspended_successor_covers(seeded: Runner) -> None:
    contract(seeded, "CON-01", ends="2026-07-15")
    contract(
        seeded,
        "CON-02",
        starts="2026-07-15",
        ends="2027-07-15",
        status="suspended",
    )
    status, report, _ = horizon(seeded)
    assert status == 0
    assert item(report, "CON-01")["successor"]["status"] == "suspended"
    assert item(report, "CON-01")["renewal_covered"] is True


def test_draft_in_its_window_is_not_live_cover(seeded: Runner) -> None:
    contract(seeded, "CON-DRAFT", ends="2026-07-15", status="draft")
    status, report, _ = horizon(seeded)
    assert status == 0
    entry = item(report, "CON-DRAFT")
    assert entry["classification"] == "draft"
    assert entry["band"] is None
    assert entry["in_force"] is False
    assert entry["successor"] is None
    assert report["expiring"] == []
    assert report["rollup"]["live"] == 0
    assert report["rollup"]["annualised_live_cents"] == 0
    # The draft still appears in site/counterparty totals, not live.
    assert report["sites"][0]["total"] == 1
    assert report["sites"][0]["live"] == 0
    assert report["counterparties"][0]["annualised_live_cents"] == 0


def test_counterparty_aggregates_across_sites(seeded: Runner) -> None:
    add_site(seeded, "SITE-02")
    contract(seeded, "CON-01", ends="2026-12-12", fee="50")
    contract(seeded, "CON-02", site="SITE-02", ends="2026-09-13", fee="25")
    contract(
        seeded,
        "CON-03",
        site="SITE-02",
        kind="offtake",
        counterparty="Other Buyer",
        ends="2027-06-16",
        fee="10",
    )
    _, report, _ = horizon(seeded, AS_OF, "--warn-days", "0")
    buyer = report["counterparties"][0]
    assert buyer["counterparty"] == "Grid Buyer Ltd"
    assert buyer["total"] == 2
    assert buyer["live"] == 2
    assert buyer["in_force"] == 2
    assert buyer["expiring_within_days"] == 2
    assert buyer["annualised_live_cents"] == 90000
    assert buyer["nearest_expiry_days"] == 90
    assert buyer["compliant"] is True
    sites = {row["site"]: row for row in report["sites"]}
    assert sites["SITE-02"]["total"] == 2
    assert sites["SITE-02"]["annualised_live_cents"] == 42000


def test_draft_fee_does_not_inflate_counterparty_order(seeded: Runner) -> None:
    add_site(seeded, "SITE-02")
    contract(seeded, "CON-01", counterparty="Small Buyer", ends="2027-06-16", fee="10")
    contract(
        seeded,
        "CON-02",
        site="SITE-02",
        counterparty="Draft Buyer",
        ends="2027-06-16",
        fee="9999",
        status="draft",
    )
    _, report, _ = horizon(seeded, AS_OF, "--warn-days", "0")
    assert [row["counterparty"] for row in report["counterparties"]] == [
        "Small Buyer",
        "Draft Buyer",
    ]
    assert report["counterparties"][1]["annualised_live_cents"] == 0
    assert report["counterparties"][1]["total"] == 1


def test_expiring_ties_sort_by_code(seeded: Runner) -> None:
    add_site(seeded, "SITE-02")
    contract(seeded, "CON-B", ends="2026-12-12")
    contract(seeded, "CON-A", site="SITE-02", ends="2026-12-12")
    _, report, _ = horizon(seeded, AS_OF, "--warn-days", "0")
    assert [row["code"] for row in report["expiring"]] == ["CON-A", "CON-B"]
    assert report["rollup"]["nearest_expiry"]["code"] == "CON-A"


def test_generated_billing_periods_do_not_change_exposure(seeded: Runner) -> None:
    contract(seeded, "CON-01", ends="2026-12-12", fee="50")
    _, before, _ = horizon(seeded, AS_OF, "--warn-days", "0")
    status, payload, _ = seeded("billing", "generate", "CON-01")
    assert status == 0, payload
    _, after, _ = horizon(seeded, AS_OF, "--warn-days", "0")
    assert before == after
    assert item(after, "CON-01")["remaining_fixed_fee_cents"] == 35000


def test_site_filter_scopes_counterparty_rollup(seeded: Runner) -> None:
    add_site(seeded, "SITE-02")
    contract(seeded, "CON-01", ends="2027-06-16", fee="50")
    contract(seeded, "CON-02", site="SITE-02", ends="2027-06-16", fee="25")
    _, report, _ = horizon(seeded, AS_OF, "--site", "SITE-02", "--warn-days", "0")
    assert len(report["counterparties"]) == 1
    assert report["counterparties"][0]["total"] == 1
    assert report["counterparties"][0]["annualised_live_cents"] == 30000
    assert report["rollup"]["total"] == 1


def test_expired_active_names_gap_successor(seeded: Runner) -> None:
    contract(seeded, "CON-01", ends="2026-06-01")
    contract(seeded, "CON-02", starts="2026-07-01", ends="2027-07-01", status="draft")
    status, report, _ = horizon(seeded)
    assert status == 1
    expired = report["expired_active"][0]
    assert expired["successor"]["code"] == "CON-02"
    assert expired["successor"]["gap_days"] == 30
    assert expired["renewal_covered"] is False
    assert "renewal_gap" in expired["flags"]


def test_chain_of_successors_each_judged_on_its_own(seeded: Runner) -> None:
    # CON-01 is covered by CON-02, but CON-02 itself runs out inside
    # the warn window of a later as-of with no successor of its own.
    contract(seeded, "CON-01", starts="2025-07-15", ends="2026-07-15")
    contract(seeded, "CON-02", starts="2026-07-15", ends="2026-09-01")
    status, report, _ = horizon(seeded, "2026-08-01")
    assert status == 1
    assert item(report, "CON-01")["classification"] == "expired_active"
    assert item(report, "CON-02")["classification"] == "in_force"
    assert [row["code"] for row in report["warn_uncovered"]] == ["CON-02"]


def test_rules_document_the_value_and_renewal_basis(seeded: Runner) -> None:
    _, report, _ = horizon(seeded)
    rules = report["rules"]
    assert rules["bands"] == ["expired", "1_30", "31_90", "91_180", "181_365", "over_365"]
    assert rules["billing_cycles"] == {"monthly": 1, "quarterly": 3, "annual": 12}
    assert "base fixed fee only" in rules["value_basis"]
    assert "same" in rules["renewal_evidence"]
    assert "warn_days" in rules["fails_on"]
