"""Direct tests for the thin ``dra_reports`` portfolio module.

The CLI report is covered elsewhere; these pin the module
contract itself: an empty portfolio, the idle/underperforming/
overdue concern rules at their exact boundaries (80% performance
floor, due date itself not yet overdue), committed capacity only
inside the program window, and the site filter refusing an
unknown site instead of reporting the whole portfolio.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from solvara import dra_aggregators, dra_events, dra_programs, dra_reports, dra_settlements, sites
from solvara.errors import NotFoundError
from solvara.store import Store

ACTOR = "ops.lead"


@pytest.fixture()
def store(db_path: Path) -> Store:
    with Store(db_path) as opened:
        opened.migrate()
        sites.add_site(
            opened,
            ACTOR,
            code="SITE-01",
            name="North Field",
            kind="hybrid",
            grid_limit_w=10_000_000,
        )
        yield opened


def _aggregator(store: Store, code: str = "AGG-01") -> None:
    dra_aggregators.add_aggregator(
        store,
        ACTOR,
        code=code,
        site_code="SITE-01",
        name="FlexPool",
        market="capacity",
        grid_operator="GridCo",
        license_ref="LIC-77",
        max_capacity_w=1_000_000,
        participant_share_bp=8_000,
        registered_on="2026-12-01",
    )
    dra_aggregators.set_aggregator_status(store, ACTOR, code, "active")


def _program(store: Store) -> None:
    dra_programs.add_program(
        store,
        ACTOR,
        code="PRG-01",
        aggregator_code="AGG-01",
        name="WinterPeak",
        kind="peak_shaving",
        starts_on="2027-01-01",
        ends_on="2027-04-01",
        committed_capacity_w=600_000,
        availability_cents_per_kw_month=200,
        performance_cents_per_mwh=10_000,
        penalty_cents_per_mwh=15_000,
    )
    dra_programs.set_program_status(store, "grid.lead", "PRG-01", "active", on="2026-12-15")


def _event(store: Store, code: str, *, baseline_wh: int, actual_wh: int) -> None:
    dra_events.add_event(
        store,
        ACTOR,
        code=code,
        program_code="PRG-01",
        event_on="2027-01-10",
        duration_minutes=120,
        dispatched_capacity_w=500_000,
        baseline_wh=baseline_wh,
        actual_wh=actual_wh,
    )
    dra_events.set_event_status(store, "grid.lead", code, "verified", on="2027-01-12")


def test_empty_portfolio_reports_zeroes(store: Store) -> None:
    report = dra_reports.portfolio_report(store, as_of="2027-01-15")
    assert report["aggregator_count"] == 0
    assert report["active_count"] == 0
    assert report["concern_count"] == 0
    assert report["has_dra_concern"] is False
    assert report["aggregators"] == []


def test_idle_then_committed_inside_window_only(store: Store) -> None:
    _aggregator(store)
    report = dra_reports.portfolio_report(store, as_of="2027-01-15")
    row = report["aggregators"][0]
    assert row["idle"] is True
    assert row["concern"] is True
    assert row["performance_bp"] is None
    _program(store)
    inside = dra_reports.portfolio_report(store, as_of="2027-01-15")["aggregators"][0]
    assert inside["idle"] is False
    assert inside["committed_w"] == 600_000
    assert inside["utilization_bp"] == 6_000
    # Before the program starts the commitment is not yet selling.
    before = dra_reports.portfolio_report(store, as_of="2026-12-31")["aggregators"][0]
    assert before["active_programs"] == 1
    assert before["committed_w"] == 0
    assert before["utilization_bp"] == 0


def test_performance_floor_and_overdue_boundaries(store: Store) -> None:
    _aggregator(store)
    _program(store)
    # Curtailed 800 of 1000 dispatched kWh: exactly the 80% floor.
    _event(store, "EVT-01", baseline_wh=1_000_000, actual_wh=200_000)
    row = dra_reports.portfolio_report(store, as_of="2027-01-15")["aggregators"][0]
    assert row["performance_bp"] == 8_000
    assert row["underperforming"] is False
    # A second event dragging the share under the floor flags it.
    _event(store, "EVT-02", baseline_wh=1_000_000, actual_wh=900_000)
    row = dra_reports.portfolio_report(store, as_of="2027-01-15")["aggregators"][0]
    assert row["performance_bp"] == 4_500
    assert row["underperforming"] is True
    dra_settlements.add_settlement(
        store,
        ACTOR,
        code="SET-01",
        program_code="PRG-01",
        period_start="2027-01-01",
        period_end="2027-02-01",
        due_on="2027-02-15",
    )
    dra_settlements.set_settlement_status(
        store, "finance.lead", "SET-01", "confirmed", on="2027-02-01"
    )
    # The due date itself is not yet overdue; the day after is.
    due = dra_reports.portfolio_report(store, as_of="2027-02-15")["aggregators"][0]
    assert due["overdue"] is False
    assert due["confirmed_due_cents"] > 0
    late = dra_reports.portfolio_report(store, as_of="2027-02-16")
    assert late["overdue_count"] == 1
    assert late["aggregators"][0]["overdue"] is True
    assert late["has_dra_concern"] is True


def test_unknown_site_filter_refuses(store: Store) -> None:
    _aggregator(store)
    with pytest.raises(NotFoundError) as raised:
        dra_reports.portfolio_report(store, site_code="NOPE-01", as_of="2027-01-15")
    assert raised.value.code == "site_not_found"
    filtered = dra_reports.portfolio_report(store, site_code="SITE-01", as_of="2027-01-15")
    assert filtered["site"] == "SITE-01"
    assert filtered["aggregator_count"] == 1


def test_settled_money_and_suspended_not_idle(store: Store) -> None:
    _aggregator(store)
    _program(store)
    _event(store, "EVT-01", baseline_wh=1_000_000, actual_wh=200_000)
    dra_settlements.add_settlement(
        store,
        ACTOR,
        code="SET-01",
        program_code="PRG-01",
        period_start="2027-01-01",
        period_end="2027-02-01",
        due_on="2027-02-15",
    )
    dra_settlements.set_settlement_status(
        store, "finance.lead", "SET-01", "confirmed", on="2027-02-01"
    )
    confirmed = dra_reports.portfolio_report(store, as_of="2027-02-16")
    due_cents = confirmed["confirmed_due_cents"]
    assert due_cents > 0
    assert confirmed["settled_net_cents"] == 0
    dra_settlements.set_settlement_status(store, "finance.lead", "SET-01", "settled")
    settled = dra_reports.portfolio_report(store, as_of="2027-02-16")
    assert settled["confirmed_due_cents"] == 0
    assert settled["settled_net_cents"] == due_cents
    assert settled["overdue_count"] == 0
    # A suspended aggregator with no program is not "idle": the
    # concern is only for active aggregators selling nothing.
    _aggregator(store, "AGG-02")
    dra_aggregators.set_aggregator_status(store, ACTOR, "AGG-02", "suspended")
    report = dra_reports.portfolio_report(store, as_of="2027-02-16")
    rows = {row["aggregator"]: row for row in report["aggregators"]}
    assert rows["AGG-02"]["idle"] is False
    assert rows["AGG-02"]["concern"] is False
    assert report["aggregator_count"] == 2
    assert report["active_count"] == 1


def test_overdelivery_performance_is_capped_at_dispatched(store: Store) -> None:
    _aggregator(store)
    _program(store)
    # Curtailed more than dispatched: performance counts at most
    # the dispatched energy, so the share caps at 10000 bp.
    _event(store, "EVT-01", baseline_wh=2_000_000, actual_wh=0)
    row = dra_reports.portfolio_report(store, as_of="2027-01-15")["aggregators"][0]
    assert row["dispatched_wh"] == 1_000_000
    assert row["performance_wh"] == 1_000_000
    assert row["performance_bp"] == 10_000
    assert row["underperforming"] is False
