"""Guarantee exposure report depth: elapsed slice, cap, settled totals.

``guarantee_reports`` measures an active guarantee over only the
elapsed slice of its period, so mid-period exposure uses the same
capacity-weighted arithmetic settlement will use, over fewer days.
Before the period starts there is nothing to measure and no risk;
after it ends the whole period counts. Draft, void and settled
guarantees are counted but never listed as at-risk entries.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from solvara import guarantee_reports
from solvara.errors import NotFoundError, ValidationError
from solvara.store import Store
from tests.conftest import Runner, add_second_site, ok
from tests.test_guarantees import active, contractor, drafted, outage
from tests.test_topology import add_asset


def test_report_empty_and_before_period_starts(seeded: Runner, db_path: Path) -> None:
    contractor(seeded)
    with Store(db_path) as store:
        empty = guarantee_reports.guarantee_report(store, as_of="2026-02-01")
    assert empty["active_count"] == 0
    assert empty["at_risk_count"] == 0
    assert empty["total_ld_exposure_cents"] == 0
    assert empty["settled_ld_cents"] == 0
    assert empty["guarantees"] == []

    active(seeded)  # 2026-02-01 to 2026-02-11, 95%, $2/bp
    outage(seeded, "OUT-01", "PV-01", "2026-02-02T00:00:00Z", "2026-02-03T00:00:00Z")
    with Store(db_path) as store:
        before = guarantee_reports.guarantee_report(store, as_of="2026-01-15")
        first_day = guarantee_reports.guarantee_report(store, as_of="2026-02-01")
    for report in (before, first_day):
        entry = report["guarantees"][0]
        assert entry["elapsed_days"] == 0
        assert entry["period_days"] == 10
        assert entry["measured_to_date_bp"] is None
        assert entry["shortfall_to_date_bp"] is None
        assert entry["ld_exposure_cents"] == 0
        assert entry["at_risk"] is False
        assert entry["capacity_missing"] is False
        assert report["at_risk_count"] == 0


def test_mid_period_elapsed_slice_prices_exposure(seeded: Runner, db_path: Path) -> None:
    contractor(seeded)
    active(seeded)
    outage(seeded, "OUT-01", "PV-01", "2026-02-02T00:00:00Z", "2026-02-03T00:00:00Z")
    with Store(db_path) as store:
        mid = guarantee_reports.guarantee_report(store, as_of="2026-02-06")
    entry = mid["guarantees"][0]
    # Elapsed 5 days: 1 - (500kW*24h)/(750kW*120h) = 8666.67bp.
    assert entry["elapsed_days"] == 5
    assert entry["measured_to_date_bp"] == 8667
    assert entry["measured_to_date_percent"] == "86.67%"
    assert entry["guaranteed_percent"] == "95.00%"
    assert entry["shortfall_to_date_bp"] == 833
    assert entry["ld_exposure_cents"] == 833 * 200
    assert entry["at_risk"] is True
    assert mid["at_risk_count"] == 1
    assert mid["total_ld_exposure_cents"] == 833 * 200
    assert mid["active_count"] == 1
    assert mid["draft_count"] == 0


def test_after_period_end_full_window_and_cap(seeded: Runner, db_path: Path) -> None:
    contractor(seeded)
    active(seeded, **{"--ld-cap-usd": "100"})
    outage(seeded, "OUT-01", "PV-01", "2026-02-02T00:00:00Z", "2026-02-03T00:00:00Z")
    with Store(db_path) as store:
        after = guarantee_reports.guarantee_report(store, as_of="2026-03-01")
    entry = after["guarantees"][0]
    # Full 10 days: measured 9333bp, shortfall 167bp, uncapped LD
    # would be 167*200c; the $100 cap binds the exposure.
    assert entry["elapsed_days"] == 10
    assert entry["measured_to_date_bp"] == 9333
    assert entry["shortfall_to_date_bp"] == 167
    assert entry["ld_exposure_cents"] == 10_000
    assert entry["ld_exposure_usd"] == "100.00"
    assert after["total_ld_exposure_cents"] == 10_000


def test_no_outage_is_not_at_risk(seeded: Runner, db_path: Path) -> None:
    contractor(seeded)
    active(seeded)
    with Store(db_path) as store:
        report = guarantee_reports.guarantee_report(store, as_of="2026-02-06")
    entry = report["guarantees"][0]
    assert entry["measured_to_date_bp"] == 10_000
    assert entry["shortfall_to_date_bp"] == 0
    assert entry["ld_exposure_cents"] == 0
    assert entry["at_risk"] is False
    assert report["at_risk_count"] == 0


def test_draft_void_settled_counted_not_listed(seeded: Runner, db_path: Path) -> None:
    contractor(seeded)
    drafted(seeded, "GUA-DRAFT", **{"--period-start": "2026-04-01", "--period-end": "2026-04-11"})
    active(seeded)
    outage(seeded, "OUT-01", "PV-01", "2026-02-02T00:00:00Z", "2026-02-03T00:00:00Z")
    ok(seeded, "guarantee measure GUA-01 --as-of 2026-02-11", actor="measurer")
    ok(seeded, "guarantee settle GUA-01 --on 2026-02-12", actor="settler")
    active(
        seeded, "GUA-VOID", **{"--period-start": "2026-05-01", "--period-end": "2026-05-11"}
    )
    ok(seeded, "guarantee void GUA-VOID")
    with Store(db_path) as store:
        report = guarantee_reports.guarantee_report(store, as_of="2026-02-06")
    assert report["draft_count"] == 1
    assert report["active_count"] == 0
    assert report["settled_count"] == 1
    assert report["void_count"] == 1
    assert report["guarantees"] == []  # only active guarantees are entries
    assert report["settled_ld_cents"] == 167 * 200
    assert report["total_ld_exposure_cents"] == 0


def test_capacity_missing_and_filters(seeded: Runner, db_path: Path) -> None:
    contractor(seeded)
    add_second_site(seeded)
    add_asset(seeded, "PV-09", "solar_array", "100", site="SITE-02")  # planned only
    active(seeded, **{"--site": "SITE-02"})
    with Store(db_path) as store:
        report = guarantee_reports.guarantee_report(store, as_of="2026-02-06")
        by_site = guarantee_reports.guarantee_report(
            store, as_of="2026-02-06", site_code="SITE-01"
        )
        by_contractor = guarantee_reports.guarantee_report(
            store, as_of="2026-02-06", contractor_code="CON-01"
        )
    entry = report["guarantees"][0]
    assert entry["capacity_missing"] is True
    assert entry["measured_to_date_bp"] is None
    assert entry["at_risk"] is False
    assert by_site["active_count"] == 0
    assert by_site["site"] == "SITE-01"
    assert by_contractor["active_count"] == 1
    assert by_contractor["contractor"] == "CON-01"


def test_guarantee_report_error_paths(seeded: Runner, db_path: Path) -> None:
    contractor(seeded)
    with Store(db_path) as store:
        with pytest.raises(ValidationError):
            guarantee_reports.guarantee_report(store, as_of="06-02-2026")
        with pytest.raises(NotFoundError):
            guarantee_reports.guarantee_report(store, as_of="2026-02-06", site_code="SITE-99")
        with pytest.raises(NotFoundError):
            guarantee_reports.guarantee_report(
                store, as_of="2026-02-06", contractor_code="CON-99"
            )
