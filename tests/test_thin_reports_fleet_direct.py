"""Direct pins for more thin report modules on an empty register.

The peer-to-peer trading, e-fuels, flexibility, recycling,
hydrogen, noise and topology report modules had no direct suite:
only seeded CLI scenarios reached them, leaving the
empty-register contract (zero totals, ``None`` rates with no
denominator, no concern, horizon/threshold echoes, typed
refusals for unknown codes, negative horizons and bad
thresholds) unpinned. These suites call each report directly
against a migrated empty store and assert the whole payload,
key for key.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from solvara import (
    ef_reports,
    flex_reports,
    hydrogen_reports,
    noise_reports,
    p2p_reports,
    recycling_reports,
    topology_reports,
)
from solvara.errors import NotFoundError, ValidationError
from solvara.store import Store

AS_OF = "2027-01-15"


@pytest.fixture(scope="module")
def store(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Store]:
    # Reports are reads; one migrated empty register serves all.
    opened = Store(tmp_path_factory.mktemp("thin3") / "thin3.db")
    opened.migrate()
    yield opened
    opened.close()


def test_p2p_community_report_empty(store: Store) -> None:
    assert p2p_reports.community_report(store, as_of=AS_OF) == {
        "as_of": AS_OF,
        "community_count": 0,
        "traded_wh": 0,
        "paid_cents": 0,
        "unpaid_cents": 0,
        "overdue_cents": 0,
        "fee_cents": 0,
        "open_dispute_count": 0,
        "has_community_concern": False,
        "communities": [],
    }


def test_p2p_community_report_unknown_community_refused(store: Store) -> None:
    with pytest.raises(NotFoundError) as exc:
        p2p_reports.community_report(store, community_code="NOPE", as_of=AS_OF)
    assert exc.value.code == "trading_community_not_found"


def test_p2p_community_report_bad_as_of_refused(store: Store) -> None:
    with pytest.raises(ValidationError) as exc:
        p2p_reports.community_report(store, as_of="15/01/2027")
    assert exc.value.code == "bad_date"


def test_ef_plant_report_empty(store: Store) -> None:
    assert ef_reports.plant_report(store, as_of=AS_OF) == {
        "as_of": AS_OF,
        "site": None,
        "plant_count": 0,
        "active_plants": 0,
        "inventory_tonnes": 0,
        "open_shipments": 0,
        "concern_plants": [],
        "has_plant_concern": False,
        "plants": [],
    }


def test_ef_contract_report_empty(store: Store) -> None:
    assert ef_reports.contract_report(store, as_of=AS_OF) == {
        "as_of": AS_OF,
        "within_days": 90,
        "contract_count": 0,
        "delivered_tonnes": 0,
        "remaining_tonnes": 0,
        "delivered_value_cents": 0,
        "shortfall_contracts": [],
        "has_contract_concern": False,
        "contracts": [],
    }


def test_ef_contract_report_horizon_echoed(store: Store) -> None:
    payload = ef_reports.contract_report(store, as_of=AS_OF, within_days=30)
    assert payload["within_days"] == 30
    assert payload["contract_count"] == 0


def test_ef_safety_report_empty(store: Store) -> None:
    assert ef_reports.safety_report(store, as_of=AS_OF) == {
        "as_of": AS_OF,
        "within_days": 90,
        "safety_case_count": 0,
        "expired": [],
        "expiring": [],
        "catalysts_due": [],
        "has_safety_concern": False,
        "safety_cases": [],
    }


def test_ef_intensity_report_empty(store: Store) -> None:
    assert ef_reports.intensity_report(store, as_of=AS_OF) == {
        "as_of": AS_OF,
        "record_count": 0,
        "verified_count": 0,
        "verified_production_tonnes": 0,
        "renewable_share_bp": None,
        "weighted_carbon_tenths_g_per_mj": None,
        "above_limit_records": [],
        "above_design_records": [],
        "has_intensity_concern": False,
        "by_plant": [],
        "records": [],
    }


@pytest.mark.parametrize("within_days", [-1, -3650])
def test_ef_reports_negative_horizon_refused(
    store: Store, within_days: int
) -> None:
    for report in (ef_reports.contract_report, ef_reports.safety_report):
        with pytest.raises(ValidationError) as exc:
            report(store, as_of=AS_OF, within_days=within_days)
        assert exc.value.code == "negative_value"


def test_ef_plant_report_unknown_site_refused(store: Store) -> None:
    with pytest.raises(NotFoundError) as exc:
        ef_reports.plant_report(store, site_code="NOPE", as_of=AS_OF)
    assert exc.value.code == "site_not_found"


def test_ef_reports_bad_as_of_refused(store: Store) -> None:
    reports = (
        ef_reports.plant_report,
        ef_reports.contract_report,
        ef_reports.safety_report,
        ef_reports.intensity_report,
    )
    for report in reports:
        with pytest.raises(ValidationError) as exc:
            report(store, as_of="2027-13-01")
        assert exc.value.code == "bad_date"


def test_flex_summary_report_empty(store: Store) -> None:
    assert flex_reports.summary_report(
        store, from_on="2027-01-01", to_on="2027-01-31"
    ) == {
        "site": None,
        "from": "2027-01-01",
        "to": "2027-01-31",
        "portfolio_count": 0,
        "active_capacity_w": 0,
        "event_count": 0,
        "open_event_count": 0,
        "settled_event_count": 0,
        "instructed_w": 0,
        "committed_w": 0,
        "delivered_w": 0,
        "delivered_wh": 0,
        "performance_bp": None,
        "availability_cents": 0,
        "utilisation_cents": 0,
        "penalty_cents": 0,
        "net_cents": 0,
        "net_usd": "0.00",
        "underperforming_count": 0,
        "underperforming": False,
        "portfolios": [],
    }


def test_flex_summary_report_reversed_window_refused(store: Store) -> None:
    with pytest.raises(ValidationError) as exc:
        flex_reports.summary_report(
            store, from_on="2027-02-01", to_on="2027-01-01"
        )
    assert exc.value.code == "bad_period"


def test_flex_summary_report_unknown_site_refused(store: Store) -> None:
    with pytest.raises(NotFoundError) as exc:
        flex_reports.summary_report(store, site_code="NOPE")
    assert exc.value.code == "site_not_found"


def test_flex_portfolio_report_unknown_portfolio_refused(store: Store) -> None:
    with pytest.raises(NotFoundError) as exc:
        flex_reports.portfolio_report(store, "NOPE")
    assert exc.value.code == "flex_portfolio_not_found"


def test_recycling_recovery_rate_empty(store: Store) -> None:
    assert recycling_reports.recovery_rate(store) == {
        "site": None,
        "contract": None,
        "source_kind": None,
        "batch_count": 0,
        "judged_batch_count": 0,
        "input_grams": 0,
        "input_kg": "0.000",
        "recovered_grams": 0,
        "recovered_kg": "0.000",
        "landfill_grams": 0,
        "accounted_grams": 0,
        "recovery_rate_bp": None,
        "judged_recovery_rate_bp": None,
        "diversion_bp": None,
        "accounted_bp": None,
        "target_bp": 8500,
        "meets_target": False,
        "below_target": False,
        "verified_value_cents": 0,
        "by_material": [],
        "by_disposition": [],
        "by_site": [],
        "by_source_kind": [],
    }


def test_recycling_mass_balance_report_empty(store: Store) -> None:
    assert recycling_reports.mass_balance_report(store) == {
        "site": None,
        "contract": None,
        "tolerance_bp": 200,
        "batch_count": 0,
        "incomplete_count": 0,
        "incomplete_found": False,
        "batches": [],
    }


def test_recycling_custody_aging_empty(store: Store) -> None:
    assert recycling_reports.custody_aging(store, as_of=AS_OF) == {
        "as_of": AS_OF,
        "site": None,
        "max_days": 30,
        "open_count": 0,
        "received_count": 0,
        "overdue_count": 0,
        "discrepancy_accepted_count": 0,
        "overdue_found": False,
        "transfers": [],
    }


def test_recycling_contract_performance_empty(store: Store) -> None:
    assert recycling_reports.contract_performance(store) == {
        "contract": None,
        "contract_count": 0,
        "below_target_count": 0,
        "below_target": False,
        "contracts": [],
    }


def test_recycling_circularity_summary_empty(store: Store) -> None:
    assert recycling_reports.circularity_summary(store) == {
        "site": None,
        "from": None,
        "to": None,
        "unit_count": 0,
        "batch_count": 0,
        "input_grams": 0,
        "input_kg": "0.000",
        "recovered_grams": 0,
        "recovered_kg": "0.000",
        "landfill_grams": 0,
        "accounted_grams": 0,
        "recovery_rate_bp": None,
        "diversion_bp": None,
        "accounted_bp": None,
        "verified_value_cents": 0,
        "certificates": 0,
        "verified_certificates": 0,
        "certified_recovered_grams": 0,
        "open_custody": 0,
        "open_hazardous_lots": 0,
        "open_hazardous_grams": 0,
        "by_status": [],
        "by_source_kind": [],
    }


def test_recycling_reports_unknown_site_refused(store: Store) -> None:
    with pytest.raises(NotFoundError) as exc:
        recycling_reports.mass_balance_report(store, site_code="NOPE")
    assert exc.value.code == "site_not_found"
    with pytest.raises(NotFoundError):
        recycling_reports.recovery_rate(store, site_code="NOPE")


def test_hydrogen_inventory_report_empty(store: Store) -> None:
    assert hydrogen_reports.inventory_report(store, as_of=AS_OF) == {
        "as_of": AS_OF,
        "site": None,
        "stale_days": 90,
        "storage_count": 0,
        "capacity_kg_milli": 0,
        "inventory_kg_milli": 0,
        "inventory_kg": "0.000",
        "headroom_kg_milli": 0,
        "fill_bp": None,
        "nearly_full_count": 0,
        "stale_count": 0,
        "attention": False,
        "vessels": [],
    }


def test_hydrogen_outlier_report_empty(store: Store) -> None:
    assert hydrogen_reports.outlier_report(store) == {
        "threshold_bp": 1000,
        "site": None,
        "electrolyser": None,
        "examined": 0,
        "outlier_count": 0,
        "above_count": 0,
        "below_count": 0,
        "outliers_found": False,
        "outliers": [],
    }


def test_hydrogen_inventory_negative_stale_days_refused(store: Store) -> None:
    with pytest.raises(ValidationError) as exc:
        hydrogen_reports.inventory_report(
            store, as_of=AS_OF, stale_days=-1
        )
    assert exc.value.code == "negative_value"


@pytest.mark.parametrize("threshold_bp", [0, -100, 10_001])
def test_hydrogen_outlier_bad_threshold_refused(
    store: Store, threshold_bp: int
) -> None:
    with pytest.raises(ValidationError) as exc:
        hydrogen_reports.outlier_report(store, threshold_bp=threshold_bp)
    assert exc.value.code in ("bad_threshold", "percent_out_of_range")


def test_hydrogen_inventory_unknown_site_refused(store: Store) -> None:
    with pytest.raises(NotFoundError) as exc:
        hydrogen_reports.inventory_report(
            store, as_of=AS_OF, site_code="NOPE"
        )
    assert exc.value.code == "site_not_found"


def test_noise_compliance_report_empty(store: Store) -> None:
    assert noise_reports.compliance_report(store, as_of=AS_OF) == {
        "as_of": AS_OF,
        "site": None,
        "receptor": None,
        "year": None,
        "receptor_count": 0,
        "noncompliant_count": 0,
        "open_exceedances": 0,
        "overdue_complaints": 0,
        "noncompliant_found": False,
        "receptors": [],
    }


def test_noise_compliance_report_year_echoed(store: Store) -> None:
    payload = noise_reports.compliance_report(
        store, as_of=AS_OF, year=2027
    )
    assert payload["year"] == 2027
    assert payload["receptor_count"] == 0


def test_noise_compliance_unknown_site_refused(store: Store) -> None:
    with pytest.raises(NotFoundError) as exc:
        noise_reports.compliance_report(store, site_code="NOPE", as_of=AS_OF)
    assert exc.value.code == "site_not_found"


def test_topology_site_orphans_empty(store: Store) -> None:
    assert topology_reports.site_orphans(store) == {
        "site": None,
        "sites_checked": 0,
        "orphan_count": 0,
        "orphan_rated_w": 0,
        "orphans": [],
    }


def test_topology_unknown_codes_refused(store: Store) -> None:
    with pytest.raises(NotFoundError) as exc:
        topology_reports.site_orphans(store, site_code="NOPE")
    assert exc.value.code == "site_not_found"
    with pytest.raises(NotFoundError) as exc:
        topology_reports.asset_path(store, asset_code="NOPE")
    assert exc.value.code == "asset_not_found"
    with pytest.raises(NotFoundError):
        topology_reports.site_tree(store, site_code="NOPE")
    with pytest.raises(NotFoundError):
        topology_reports.asset_subtree(store, asset_code="NOPE")
