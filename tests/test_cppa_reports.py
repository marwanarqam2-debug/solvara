"""Corporate PPA report depth: uncovered, below-target and silent flags.

``cppa_reports`` turns buyer/contract presenters into portfolio
concerns. The distinctions that matter: an active buyer with no
contract is uncovered but not below target (it has no CFE figure at
all), a draft buyer is neither, verified hours below the CFE target
flip below-target without uncovering, and an active contract with no
verified hours is silent until its first hour verifies.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from solvara import cppa_reports
from solvara.errors import NotFoundError, ValidationError
from solvara.store import Store
from tests.conftest import Runner, ok
from tests.test_cppa import BUYER, CONTRACT, active_contract, verified_hours


def _buyer(run: Runner, code: str, *, activate: bool) -> None:
    ok(run, BUYER.format(code=code))
    if activate:
        ok(run, f"cppabuyer status {code} active")


def test_portfolio_empty_and_draft_buyer_is_no_concern(run: Runner, db_path: Path) -> None:
    ok(run, "init")
    with Store(db_path) as store:
        empty = cppa_reports.portfolio_report(store, as_of="2027-01-01")
    assert empty["buyer_count"] == 0
    assert empty["active_count"] == 0
    assert empty["below_target_count"] == 0
    assert empty["uncovered_count"] == 0
    assert empty["recs_retired"] == 0
    assert empty["has_portfolio_concern"] is False
    assert empty["buyers"] == []

    _buyer(run, "BUY-01", activate=False)
    with Store(db_path) as store:
        report = cppa_reports.portfolio_report(store, as_of="2027-01-01")
    assert report["buyer_count"] == 1
    assert report["active_count"] == 0
    row = report["buyers"][0]
    assert row["status"] == "draft"
    assert row["cfe_bp"] is None
    assert row["below_target"] is False
    assert row["uncovered"] is False
    assert report["has_portfolio_concern"] is False


def test_active_buyer_without_contract_is_uncovered_not_below(run: Runner, db_path: Path) -> None:
    _buyer(run, "BUY-01", activate=True)
    _buyer(run, "BUY-02", activate=False)
    with Store(db_path) as store:
        report = cppa_reports.portfolio_report(store, as_of="2027-01-01")
    assert report["active_count"] == 1
    assert report["uncovered_count"] == 1
    assert report["below_target_count"] == 0
    assert report["has_portfolio_concern"] is True
    by_code = {row["buyer"]: row for row in report["buyers"]}
    assert by_code["BUY-01"]["uncovered"] is True
    assert by_code["BUY-01"]["below_target"] is False
    assert by_code["BUY-01"]["active_contracts"] == 0
    assert by_code["BUY-01"]["annual_cover_bp"] == 0
    assert by_code["BUY-02"]["uncovered"] is False


def test_verified_hours_below_target_flip_only_below_flag(run: Runner, db_path: Path) -> None:
    active_contract(run)
    with Store(db_path) as store:
        before = cppa_reports.portfolio_report(store, as_of="2027-01-01")
    # Contract active but no verified hours: covered, CFE still null.
    assert before["uncovered_count"] == 0
    assert before["below_target_count"] == 0
    assert before["buyers"][0]["cfe_bp"] is None
    assert before["has_portfolio_concern"] is False

    verified_hours(run)  # matched 2500 of 3000 kWh load = 8333 bp
    with Store(db_path) as store:
        after = cppa_reports.portfolio_report(store, as_of="2027-01-03")
    row = after["buyers"][0]
    assert row["cfe_bp"] == 8333
    assert row["target_cfe_bp"] == 9000
    assert row["cfe_gap_bp"] == 667
    assert row["below_target"] is True
    assert row["uncovered"] is False
    assert after["below_target_count"] == 1
    assert after["has_portfolio_concern"] is True


def test_contract_report_silent_until_hours_verify(run: Runner, db_path: Path) -> None:
    active_contract(run)
    with Store(db_path) as store:
        silent = cppa_reports.contract_report(store, as_of="2027-01-01")
    assert silent["contract_count"] == 1
    assert silent["active_count"] == 1
    assert silent["virtual_count"] == 1
    assert silent["physical_count"] == 0
    assert silent["contracts"][0]["silent"] is True
    assert silent["contracts"][0]["draft_pending"] is False
    assert silent["has_contract_concern"] is True

    verified_hours(run)
    with Store(db_path) as store:
        heard = cppa_reports.contract_report(
            store, buyer_code="BUY-01", as_of="2027-01-03"
        )
    row = heard["contracts"][0]
    assert row["silent"] is False
    assert row["verified_hours"] == 2
    assert row["verified_matched_wh"] == 2_500_000
    assert row["verified_evidence"] == 1
    assert row["cfe_bp"] == 8333
    assert heard["verified_matched_wh"] == 2_500_000
    assert heard["draft_settlement_count"] == 0
    assert heard["confirmed_settlement_cents"] == 0
    assert heard["has_contract_concern"] is False


def test_contract_report_draft_contract_is_not_silent(run: Runner, db_path: Path) -> None:
    _buyer(run, "BUY-01", activate=True)
    ok(run, CONTRACT.format(code="PPA-01", kind="physical", region="ERCOT"))
    with Store(db_path) as store:
        report = cppa_reports.contract_report(store, as_of="2027-01-01")
    assert report["active_count"] == 0
    assert report["physical_count"] == 1
    assert report["virtual_count"] == 0
    assert report["contracts"][0]["status"] == "draft"
    assert report["contracts"][0]["silent"] is False
    assert report["has_contract_concern"] is False


def test_report_error_paths(run: Runner, db_path: Path) -> None:
    _buyer(run, "BUY-01", activate=True)
    with Store(db_path) as store:
        with pytest.raises(NotFoundError):
            cppa_reports.contract_report(store, buyer_code="BUY-99")
        with pytest.raises(ValidationError):
            cppa_reports.portfolio_report(store, as_of="2027-13-01")
        with pytest.raises(ValidationError):
            cppa_reports.contract_report(store, as_of="not-a-date")
    # A known buyer with no contracts is an empty report, not an error.
    with Store(db_path) as store:
        empty = cppa_reports.contract_report(store, buyer_code="BUY-01", as_of="2027-01-01")
    assert empty["contract_count"] == 0
    assert empty["has_contract_concern"] is False
