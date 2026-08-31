"""Direct pins for thin VPP, hybrid, repowering and geo reports.

Like the floating-PV/desalination/second-life reports, the
virtual-power-plant, hybrid-plant, wind-repowering and geothermal
report modules had no direct suite: only seeded CLI scenarios
reached them, leaving the empty-register contract (zero totals,
``None`` overall shares with no denominator, no concern, filter
echoes, typed refusals for unknown codes, bad days and an
out-of-range decline threshold) unpinned. These suites call each
report directly against a migrated empty store and assert the
whole payload, key for key.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from solvara import geo_reports, hybrid_reports, vpp_reports, wrp_reports
from solvara.errors import NotFoundError, ValidationError
from solvara.store import Store

AS_OF = "2027-01-15"


@pytest.fixture(scope="module")
def store(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Store]:
    # Reports are reads; one migrated empty register serves all.
    opened = Store(tmp_path_factory.mktemp("thin") / "thin2.db")
    opened.migrate()
    yield opened
    opened.close()


def test_vpp_portfolio_report_empty(store: Store) -> None:
    assert vpp_reports.portfolio_report(store, as_of=AS_OF) == {
        "as_of": AS_OF,
        "portfolio_count": 0,
        "active_count": 0,
        "active_enrollments": 0,
        "target_capacity_w": 0,
        "active_capacity_w": 0,
        "open_signals": 0,
        "failed_signals": 0,
        "below_target_count": 0,
        "has_portfolio_concern": False,
        "portfolios": [],
    }


def test_vpp_dispatch_report_empty(store: Store) -> None:
    assert vpp_reports.dispatch_report(store, as_of=AS_OF) == {
        "as_of": AS_OF,
        "signal_count": 0,
        "open_count": 0,
        "completed_count": 0,
        "failed_count": 0,
        "cancelled_count": 0,
        "requested_power_w": 0,
        "delivered_power_w": 0,
        "overall_performance_bp": None,
        "below_target_count": 0,
        "overdue_open_count": 0,
        "has_dispatch_concern": False,
        "signals": [],
    }


def test_vpp_market_report_empty(store: Store) -> None:
    assert vpp_reports.market_report(store, as_of=AS_OF) == {
        "as_of": AS_OF,
        "bid_count": 0,
        "submitted_count": 0,
        "accepted_count": 0,
        "rejected_count": 0,
        "offered_power_w": 0,
        "accepted_power_w": 0,
        "accepted_value_cents": 0,
        "settlement_count": 0,
        "settled_count": 0,
        "settled_net_cents": 0,
        "open_settlement_net_cents": 0,
        "unsettled_accepted_count": 0,
        "has_market_concern": False,
        "bids": [],
    }


def test_vpp_availability_report_empty(store: Store) -> None:
    assert vpp_reports.availability_report(store, as_of=AS_OF) == {
        "as_of": AS_OF,
        "declaration_count": 0,
        "recorded_count": 0,
        "verified_count": 0,
        "contracted_power_w": 0,
        "available_power_w": 0,
        "derated_w": 0,
        "overall_availability_bp": None,
        "below_target_count": 0,
        "overdue_unverified_count": 0,
        "has_availability_concern": False,
        "declarations": [],
    }


def test_vpp_portfolio_unknown_site_refused(store: Store) -> None:
    with pytest.raises(NotFoundError) as exc:
        vpp_reports.portfolio_report(store, site_code="NOPE", as_of=AS_OF)
    assert exc.value.code == "site_not_found"


def test_vpp_reports_bad_as_of_refused(store: Store) -> None:
    reports = (
        vpp_reports.portfolio_report,
        vpp_reports.dispatch_report,
        vpp_reports.market_report,
        vpp_reports.availability_report,
    )
    for report in reports:
        with pytest.raises(ValidationError) as exc:
            report(store, as_of="15-01-2027")
        assert exc.value.code == "bad_date"


def test_hybrid_plant_report_empty(store: Store) -> None:
    assert hybrid_reports.plant_report(store, as_of=AS_OF) == {
        "as_of": AS_OF,
        "plant_count": 0,
        "active_count": 0,
        "nameplate_w": 0,
        "interconnection_limit_w": 0,
        "oversize_bp": None,
        "verified_exported_wh": 0,
        "verified_clipped_wh": 0,
        "clipping_bp": None,
        "silent_count": 0,
        "clipping_concern_count": 0,
        "open_curtailment_count": 0,
        "has_plant_concern": False,
        "plants": [],
    }


def test_hybrid_curtailment_report_empty(store: Store) -> None:
    assert hybrid_reports.curtailment_report(store, as_of=AS_OF) == {
        "as_of": AS_OF,
        "curtailment_count": 0,
        "verified_count": 0,
        "unverified_count": 0,
        "available_wh": 0,
        "allowed_wh": 0,
        "curtailed_wh": 0,
        "solar_curtailed_wh": 0,
        "wind_curtailed_wh": 0,
        "curtailment_bp": None,
        "solar_curtailed_share_bp": None,
        "has_curtailment_concern": False,
        "curtailments": [],
    }


def test_hybrid_clipping_concern_threshold_is_a_fifth() -> None:
    assert hybrid_reports.CLIPPING_CONCERN_BP == 2000


def test_hybrid_curtailment_unknown_plant_refused(store: Store) -> None:
    with pytest.raises(NotFoundError) as exc:
        hybrid_reports.curtailment_report(
            store, plant_code="NOPE", as_of=AS_OF
        )
    assert exc.value.code == "hybrid_plant_not_found"


def test_hybrid_reports_bad_as_of_refused(store: Store) -> None:
    for report in (hybrid_reports.plant_report, hybrid_reports.curtailment_report):
        with pytest.raises(ValidationError) as exc:
            report(store, as_of="2027-02-30")
        assert exc.value.code == "bad_date"


def test_wrp_project_report_empty(store: Store) -> None:
    assert wrp_reports.project_report(store, as_of=AS_OF) == {
        "as_of": AS_OF,
        "site": None,
        "project_count": 0,
        "building_count": 0,
        "removed_old": 0,
        "commissioned_new": 0,
        "old_capacity_w": 0,
        "new_capacity_w": 0,
        "open_works": 0,
        "overdue_works": 0,
        "concern_count": 0,
        "has_wrp_concern": False,
        "projects": [],
    }


def test_wrp_project_report_unknown_site_refused(store: Store) -> None:
    with pytest.raises(NotFoundError) as exc:
        wrp_reports.project_report(store, site_code="NOPE", as_of=AS_OF)
    assert exc.value.code == "site_not_found"


def test_wrp_project_report_bad_as_of_refused(store: Store) -> None:
    with pytest.raises(ValidationError) as exc:
        wrp_reports.project_report(store, as_of="Jan 15 2027")
    assert exc.value.code == "bad_date"


def test_geo_summary_report_empty(store: Store) -> None:
    assert geo_reports.summary_report(store, as_of=AS_OF) == {
        "as_of": AS_OF,
        "site": None,
        "plant_count": 0,
        "plants_by_status": {},
        "well_count": 0,
        "confirmed_electric_wh": 0,
        "confirmed_electric_kwh": "0.000",
        "confirmed_heat_wh": 0,
        "confirmed_heat_kwh": "0.000",
        "heat_settled_cents": 0,
        "heat_settled_usd": "0.00",
        "heat_outstanding_cents": 0,
        "heat_outstanding_usd": "0.00",
        "open_workover_count": 0,
        "overdue_workover_count": 0,
        "has_overdue_workovers": False,
    }


def test_geo_decline_report_empty(store: Store) -> None:
    assert geo_reports.decline_report(store) == {
        "decline_threshold_bp": 500,
        "well_count": 0,
        "sufficient_count": 0,
        "insufficient_count": 0,
        "below_min_pressure_count": 0,
        "concern_count": 0,
        "has_concern": False,
        "wells": [],
    }
    assert geo_reports.DEFAULT_DECLINE_THRESHOLD_BP == 500


def test_geo_decline_report_threshold_echoed(store: Store) -> None:
    payload = geo_reports.decline_report(store, decline_threshold_bp=1250)
    assert payload["decline_threshold_bp"] == 1250
    assert payload["well_count"] == 0


@pytest.mark.parametrize("threshold", [0, -1, 10_001])
def test_geo_decline_report_threshold_out_of_range_refused(
    store: Store, threshold: int
) -> None:
    with pytest.raises(ValidationError) as exc:
        geo_reports.decline_report(store, decline_threshold_bp=threshold)
    assert exc.value.code == "percent_out_of_range"


def test_geo_compliance_report_empty(store: Store) -> None:
    assert geo_reports.compliance_report(store) == {
        "plant_count": 0,
        "compliant_count": 0,
        "violation_count": 0,
        "has_violations": False,
        "plants": [],
    }


def test_geo_reports_unknown_filters_refused(store: Store) -> None:
    with pytest.raises(NotFoundError) as exc:
        geo_reports.summary_report(store, site_code="NOPE", as_of=AS_OF)
    assert exc.value.code == "site_not_found"
    with pytest.raises(NotFoundError):
        geo_reports.decline_report(store, site_code="NOPE")
    with pytest.raises(NotFoundError):
        geo_reports.compliance_report(store, plant_code="NOPE")


def test_geo_summary_bad_as_of_refused(store: Store) -> None:
    with pytest.raises(ValidationError) as exc:
        geo_reports.summary_report(store, as_of="2027/01/15")
    assert exc.value.code == "bad_date"
