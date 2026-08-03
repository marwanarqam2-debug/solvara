"""Direct tests for the thin ``tidal_summary`` rollup module.

The CLI exercises the summary end to end elsewhere; these pin the
module contract itself: empty-fleet zeroes (no division by an empty
denominator), active-only rated capacity, kind grouping, the
faulted-cable attention flag, and the site filter refusing an
unknown site instead of silently reporting the whole fleet.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from solvara import sites, tidal, tidal_summary
from solvara.errors import NotFoundError, ValidationError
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
        sites.add_site(
            opened,
            ACTOR,
            code="SITE-02",
            name="South Field",
            kind="hybrid",
            grid_limit_w=10_000_000,
        )
        yield opened


def _device(
    store: Store,
    code: str,
    *,
    site: str = "SITE-01",
    kind: str = "tidal_turbine",
    rated_w: int = 400_000,
) -> None:
    tidal.add_device(
        store,
        ACTOR,
        code=code,
        site_code=site,
        kind=kind,
        rated_power_w=rated_w,
        dimension_milli_m=16_000,
        depth_milli_m=40_000,
        min_resource_milli=800,
        rated_resource_milli=2_500,
        max_resource_milli=4_000,
        availability_target_bp=9_500,
        cleaning_trigger_bp=3_000,
    )


def test_empty_fleet_reports_zeroes_not_a_crash(store: Store) -> None:
    report = tidal_summary.summary_report(store, as_of="2026-06-01")
    assert report["as_of"] == "2026-06-01"
    assert report["device_count"] == 0
    assert report["active_count"] == 0
    assert report["active_rated_power_w"] == 0
    assert report["active_rated_kw"] == "0.000"
    assert report["faulted_cables"] == 0
    assert report["verified_net_wh"] == 0
    assert report["has_attention"] is False
    assert report["by_kind"] == []
    assert report["devices"] == []


def test_active_capacity_and_kind_grouping(store: Store) -> None:
    _device(store, "TD-01")
    _device(store, "TD-02", kind="wave_point_absorber", rated_w=250_000)
    _device(store, "TD-03", site="SITE-02", rated_w=900_000)
    tidal.set_device_status(store, ACTOR, "TD-01", "active")
    tidal.set_device_status(store, ACTOR, "TD-02", "active")
    tidal.set_device_status(store, ACTOR, "TD-02", "maintenance")
    report = tidal_summary.summary_report(store, as_of="2026-06-01", site_code="SITE-01")
    assert report["device_count"] == 2
    assert report["active_count"] == 1
    assert report["maintenance_count"] == 1
    assert report["retired_count"] == 0
    # Only the active device's rating counts toward fleet capacity;
    # the maintenance device and the other site's device do not.
    assert report["active_rated_power_w"] == 400_000
    assert report["active_rated_kw"] == "400.000"
    by_kind = {row["kind"]: row for row in report["by_kind"]}
    assert by_kind["tidal_turbine"]["devices"] == 1
    assert by_kind["tidal_turbine"]["active"] == 1
    assert by_kind["wave_point_absorber"]["active"] == 0
    assert by_kind["wave_point_absorber"]["rated_power_w"] == 250_000
    # Unfiltered, the second site joins the rollup.
    whole = tidal_summary.summary_report(store, as_of="2026-06-01")
    assert whole["device_count"] == 3


def test_faulted_cable_raises_attention(store: Store) -> None:
    _device(store, "TD-01")
    tidal.set_device_status(store, ACTOR, "TD-01", "active")
    tidal.add_cable(
        store,
        ACTOR,
        code="CB-01",
        device_code="TD-01",
        kind="export_cable",
        length_milli_m=2_500_000,
        voltage_milli_kv=33_000,
        burial_milli_m=1_500,
    )
    calm = tidal_summary.summary_report(store, as_of="2026-06-01")
    assert calm["faulted_cables"] == 0
    assert calm["has_attention"] is False
    tidal.set_cable_status(store, ACTOR, "CB-01", "active")
    tidal.set_cable_status(store, ACTOR, "CB-01", "faulted")
    report = tidal_summary.summary_report(store, as_of="2026-06-01")
    assert report["faulted_cables"] == 1
    assert report["has_attention"] is True


def test_unknown_site_and_bad_day_refuse_typed(store: Store) -> None:
    with pytest.raises(NotFoundError) as raised:
        tidal_summary.summary_report(store, as_of="2026-06-01", site_code="NOPE-01")
    assert raised.value.code == "site_not_found"
    with pytest.raises(ValidationError) as bad_day:
        tidal_summary.summary_report(store, as_of="not-a-day")
    assert bad_day.value.code == "bad_date"


def test_retired_devices_and_empty_site_filter(store: Store) -> None:
    _device(store, "TD-01")
    _device(store, "TD-02", rated_w=100_000)
    tidal.set_device_status(store, ACTOR, "TD-01", "active")
    tidal.set_device_status(store, ACTOR, "TD-02", "retired")
    report = tidal_summary.summary_report(store, as_of="2026-06-01")
    assert report["retired_count"] == 1
    assert report["active_rated_power_w"] == 400_000
    assert [row["code"] for row in report["devices"]] == ["TD-01", "TD-02"]
    # A site with no devices reports the empty rollup, not an error.
    empty = tidal_summary.summary_report(store, as_of="2026-06-01", site_code="SITE-02")
    assert empty["device_count"] == 0
    assert empty["by_kind"] == []
    assert empty["has_attention"] is False


def test_summary_carries_subreport_figures(store: Store) -> None:
    _device(store, "TD-01")
    tidal.set_device_status(store, ACTOR, "TD-01", "active")
    report = tidal_summary.summary_report(store, as_of="2026-06-01")
    # No windows, inspections or cleanings recorded yet: every
    # sub-report figure the summary folds in is present and zero
    # (or None where the sub-report has no denominator).
    assert report["open_windows"] == 0
    assert report["scheduled_inspections"] == 0
    assert report["overdue_inspections"] == 0
    assert report["failed_inspections"] == 0
    assert report["due_cleanings"] == 0
    assert report["verified_net_kwh"] == "0.000"
    assert report["by_kind"][0]["verified_net_wh"] == 0
