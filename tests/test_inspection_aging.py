"""Inspection aging report: due/overdue assets, bands, site rollup.

Everything is seeded through the CLI entry point (site/asset
lifecycle and ``inspection add``). The schema stores no inspection
interval, so the report's interval is caller policy; these tests
pin that the due date is honestly derived from the last inspection
on/before the as-of day (else ``installed_on``, else unknown) and
never from an invented stored schedule.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from solvara import inspection_aging
from solvara.cli_mutating import MUTATING
from solvara.store import Store
from tests.conftest import Runner

AS_OF = "2026-06-30"  # evaluated at 2026-07-01T00:00:00Z, end of day

_STATUS_PATHS = {
    "planned": (),
    "installed": ("installed",),
    "operating": ("installed", "operating"),
    "maintenance": ("installed", "maintenance"),
    "faulted": ("installed", "operating", "faulted"),
    "curtailed": ("installed", "operating", "curtailed"),
    "decommissioned": ("decommissioned",),
}


def aging(run: Runner, as_of: str = AS_OF, *extra: str) -> tuple[int, dict, str]:  # type: ignore[type-arg]
    status, payload, text = run("inspection", "aging", "--as-of", as_of, *extra)
    report = (
        payload["inspection_aging"]
        if isinstance(payload, dict) and "inspection_aging" in payload
        else {}
    )
    return status, report, text


def item(report: dict, asset: str) -> dict:  # type: ignore[type-arg]
    return next(entry for entry in report["assets"] if entry["asset"] == asset)


def add_site(run: Runner, code: str = "SITE-01") -> None:
    status, payload, _ = run(
        "site", "add", code, "--name", code, "--kind", "hybrid", "--grid-limit-kw", "1000"
    )
    assert status == 0, payload


def add_asset(
    run: Runner,
    code: str,
    *,
    site: str = "SITE-01",
    kind: str = "solar_array",
    installed_on: str | None = None,
    status: str = "operating",
) -> None:
    argv = [
        "asset",
        "add",
        code,
        "--site",
        site,
        "--kind",
        kind,
        "--name",
        code,
        "--rated-kw",
        "100",
    ]
    if kind == "battery":
        argv += ["--capacity-kwh", "200"]
    if installed_on is not None:
        argv += ["--installed-on", installed_on]
    assert run(*argv)[0] == 0, argv
    for step in _STATUS_PATHS[status]:
        assert run("asset", "status", code, step)[0] == 0, (code, step)


def inspect(
    run: Runner,
    code: str,
    asset: str,
    at: str,
    *,
    result: str = "pass",
    inspector: str = "tech.a",
) -> None:
    argv = [
        "inspection",
        "add",
        code,
        "--asset",
        asset,
        "--at",
        at,
        "--inspector",
        inspector,
        "--result",
        result,
    ]
    if result == "fail":
        argv += ["--findings", "cracked housing"]
    assert run(*argv)[0] == 0, argv


def test_empty_fleet_is_compliant(run: Runner) -> None:
    status, report, _ = aging(run)
    assert status == 0
    assert report["as_of"] == AS_OF
    assert report["as_of_end_exclusive"] == "2026-07-01T00:00:00Z"
    assert report["site"] is None
    assert report["interval_days"] == 365
    assert report["grace_days"] == 0
    assert report["due_within_days"] == 30
    assert report["assets"] == []
    assert report["overdue"] == []
    assert report["due_soon"] == []
    assert report["never_inspected"] == []
    assert report["sites"] == []
    assert report["compliant"] is True
    assert report["rules"]["subject_statuses"] == [
        "installed",
        "operating",
        "maintenance",
        "faulted",
        "curtailed",
    ]
    assert report["rules"]["excluded_statuses"] == ["planned", "decommissioned"]
    assert "no interval is stored" in report["rules"]["interval_source"]
    assert report["rules"]["fails_on"] == "subject asset overdue by more than grace_days"
    for band in report["by_band"].values():
        assert band["count"] == 0
        assert band["beyond_grace"] == 0
        assert band["assets"] == []
        assert set(band["by_kind"]) == {"solar_array", "wind_turbine", "battery", "inverter"}
    rollup = report["rollup"]
    assert rollup["total"] == 0
    assert rollup["subject"] == 0
    assert rollup["excluded"] == 0
    assert rollup["by_classification"] == {
        "overdue": 0,
        "due_soon": 0,
        "current": 0,
        "never_inspected": 0,
        "excluded": 0,
    }
    assert rollup["max_overdue_days"] is None
    assert rollup["median_overdue_days"] is None
    assert rollup["evidenced_bp"] is None
    assert rollup["sites"] == 0
    assert rollup["compliant"] is True


def test_seeded_assets_without_evidence_are_unknown_not_overdue(seeded: Runner) -> None:
    """PV-01/BAT-01 operate with no installed_on and no inspection:
    the data supports no due date, so they warn, never fail."""
    status, report, _ = aging(seeded)
    assert status == 0
    assert report["compliant"] is True
    for code in ("PV-01", "BAT-01"):
        entry = item(report, code)
        assert entry["subject"] is True
        assert entry["classification"] == "never_inspected"
        assert entry["basis"] == "none"
        assert entry["basis_date"] is None
        assert entry["due_date"] is None
        assert entry["days_until_due"] is None
        assert entry["overdue_days"] == 0
        assert entry["overdue_band"] is None
        assert entry["beyond_grace"] is False
        assert entry["inspection_count"] == 0
        assert entry["last_inspection"] is None
        assert entry["last_result"] is None
        assert entry["flags"] == ["never_inspected", "unknown_basis"]
    assert [row["asset"] for row in report["never_inspected"]] == ["BAT-01", "PV-01"]
    rollup = report["rollup"]
    assert rollup["subject"] == 2
    assert rollup["never_inspected"] == 2
    assert rollup["unknown_basis"] == 2
    assert rollup["overdue"] == 0
    assert rollup["evidenced_bp"] == 0
    assert report["sites"] == [
        {
            "site": "SITE-01",
            "total": 2,
            "subject": 2,
            "excluded": 0,
            "by_classification": {
                "overdue": 0,
                "due_soon": 0,
                "current": 0,
                "never_inspected": 2,
                "excluded": 0,
            },
            "overdue": 0,
            "due_soon": 0,
            "current": 0,
            "never_inspected": 2,
            "unknown_basis": 2,
            "beyond_grace": 0,
            "max_overdue_days": None,
            "compliant": True,
        }
    ]


def test_site_without_assets_still_rolls_up(run: Runner) -> None:
    add_site(run, "SITE-01")
    add_site(run, "SITE-02")
    add_asset(run, "PV-01", installed_on="2026-01-01")
    status, report, _ = aging(run)
    assert status == 0
    assert [site["site"] for site in report["sites"]] == ["SITE-01", "SITE-02"]
    empty = report["sites"][1]
    assert empty["total"] == 0
    assert empty["subject"] == 0
    assert empty["compliant"] is True
    assert empty["max_overdue_days"] is None
    assert report["rollup"]["sites"] == 2


def test_due_date_is_last_inspection_plus_interval(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01", installed_on="2024-01-01")
    inspect(run, "INS-01", "PV-01", "2025-06-01T10:30:00Z")
    status, report, _ = aging(run)
    assert status == 1
    entry = item(report, "PV-01")
    assert entry["basis"] == "last_inspection"
    assert entry["basis_date"] == "2025-06-01"
    assert entry["due_date"] == "2026-06-01"
    assert entry["days_until_due"] == -29
    assert entry["overdue_days"] == 29
    assert entry["overdue_band"] == "1_30"
    assert entry["classification"] == "overdue"
    assert entry["beyond_grace"] is True
    assert entry["last_inspection"] == "INS-01"
    assert entry["last_inspection_at"] == "2025-06-01T10:30:00Z"
    assert entry["last_result"] == "pass"
    assert entry["flags"] == []
    assert report["overdue"] == [
        {
            "asset": "PV-01",
            "site": "SITE-01",
            "kind": "solar_array",
            "status": "operating",
            "basis": "last_inspection",
            "basis_date": "2025-06-01",
            "due_date": "2026-06-01",
            "overdue_days": 29,
            "overdue_band": "1_30",
            "beyond_grace": True,
            "last_inspection_at": "2025-06-01T10:30:00Z",
            "last_result": "pass",
        }
    ]
    assert report["compliant"] is False
    assert report["rollup"]["beyond_grace"] == 1
    assert report["rollup"]["sites_beyond_grace"] == 1
    assert report["sites"][0]["compliant"] is False


def test_due_today_is_due_soon_not_overdue(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01")
    inspect(run, "INS-01", "PV-01", "2025-06-30T23:59:00Z")
    status, report, _ = aging(run)
    assert status == 0
    entry = item(report, "PV-01")
    assert entry["due_date"] == AS_OF
    assert entry["days_until_due"] == 0
    assert entry["overdue_days"] == 0
    assert entry["classification"] == "due_soon"
    assert [row["asset"] for row in report["due_soon"]] == ["PV-01"]
    # One day later the same asset is one day overdue and fails.
    status, report, _ = aging(run, "2026-07-01")
    assert status == 1
    assert item(report, "PV-01")["overdue_days"] == 1
    assert item(report, "PV-01")["classification"] == "overdue"


def test_current_asset_beyond_due_window(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01")
    inspect(run, "INS-01", "PV-01", "2026-06-01T00:00:00Z")
    status, report, _ = aging(run)
    assert status == 0
    entry = item(report, "PV-01")
    assert entry["due_date"] == "2027-06-01"
    assert entry["days_until_due"] == 336
    assert entry["classification"] == "current"
    assert report["rollup"]["current"] == 1
    assert report["rollup"]["evidenced_bp"] == 10000


@pytest.mark.parametrize(
    ("inspected", "overdue_days", "band"),
    [
        ("2025-06-29", 1, "1_30"),
        ("2025-05-31", 30, "1_30"),
        ("2025-05-30", 31, "31_90"),
        ("2025-04-01", 90, "31_90"),
        ("2025-03-31", 91, "91_180"),
        ("2025-01-01", 180, "91_180"),
        ("2024-12-31", 181, "181_365"),
        ("2024-06-30", 365, "181_365"),
        ("2024-06-29", 366, "over_365"),
    ],
)
def test_overdue_band_boundaries(run: Runner, inspected: str, overdue_days: int, band: str) -> None:
    add_site(run)
    add_asset(run, "PV-01")
    inspect(run, "INS-01", "PV-01", f"{inspected}T00:00:00Z")
    status, report, _ = aging(run)
    assert status == 1
    entry = item(report, "PV-01")
    assert entry["overdue_days"] == overdue_days
    assert entry["overdue_band"] == band
    assert report["by_band"][band]["count"] == 1
    assert report["by_band"][band]["assets"] == ["PV-01"]
    assert report["by_band"][band]["by_kind"]["solar_array"] == 1
    assert report["by_band"][band]["beyond_grace"] == 1
    assert sum(b["count"] for b in report["by_band"].values()) == 1


def test_grace_days_boundary_is_exact(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01")
    inspect(run, "INS-01", "PV-01", "2025-06-01T00:00:00Z")  # 29d overdue
    status, report, _ = aging(run, AS_OF, "--grace-days", "29")
    assert status == 0
    assert report["compliant"] is True
    assert item(report, "PV-01")["classification"] == "overdue"
    assert item(report, "PV-01")["beyond_grace"] is False
    assert report["rollup"]["overdue"] == 1
    assert report["rollup"]["beyond_grace"] == 0
    assert report["sites"][0]["compliant"] is True
    status, report, _ = aging(run, AS_OF, "--grace-days", "28")
    assert status == 1
    assert report["compliant"] is False
    assert item(report, "PV-01")["beyond_grace"] is True


def test_interval_days_is_caller_policy(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01")
    inspect(run, "INS-01", "PV-01", "2026-06-01T00:00:00Z")
    # Default annual interval: current. A 30-day policy makes the
    # same evidence due 2026-07-01; a 29-day policy, due today.
    status, report, _ = aging(run, AS_OF, "--interval-days", "30")
    assert status == 0
    assert report["interval_days"] == 30
    assert item(report, "PV-01")["due_date"] == "2026-07-01"
    assert item(report, "PV-01")["classification"] == "due_soon"
    status, report, _ = aging(run, AS_OF, "--interval-days", "29")
    assert status == 0
    assert item(report, "PV-01")["due_date"] == AS_OF
    assert item(report, "PV-01")["days_until_due"] == 0
    status, report, _ = aging(run, AS_OF, "--interval-days", "28")
    assert status == 1
    assert item(report, "PV-01")["overdue_days"] == 1
    # A long policy pushes the due date out; nothing stored changes.
    status, report, _ = aging(run, AS_OF, "--interval-days", "730")
    assert status == 0
    assert item(report, "PV-01")["due_date"] == "2028-05-31"
    assert item(report, "PV-01")["classification"] == "current"


def test_due_within_window_boundary(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01", installed_on="2025-07-30")  # due 2026-07-30, in 30d
    status, report, _ = aging(run)
    assert status == 0
    assert item(report, "PV-01")["days_until_due"] == 30
    assert item(report, "PV-01")["classification"] == "due_soon"
    status, report, _ = aging(run, AS_OF, "--due-within-days", "29")
    assert status == 0
    assert item(report, "PV-01")["classification"] == "current"
    assert report["due_soon"] == []
    status, report, _ = aging(run, AS_OF, "--due-within-days", "0")
    assert item(report, "PV-01")["classification"] == "current"


def test_never_inspected_falls_back_to_installed_on(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-OLD", installed_on="2025-06-01")  # due 2026-06-01
    add_asset(run, "PV-NEW", installed_on="2026-01-15")  # due 2027-01-15
    status, report, _ = aging(run)
    assert status == 1
    old = item(report, "PV-OLD")
    assert old["basis"] == "installed_on"
    assert old["basis_date"] == "2025-06-01"
    assert old["due_date"] == "2026-06-01"
    assert old["overdue_days"] == 29
    assert old["classification"] == "overdue"
    assert old["flags"] == ["never_inspected"]
    new = item(report, "PV-NEW")
    assert new["basis"] == "installed_on"
    assert new["due_date"] == "2027-01-15"
    assert new["classification"] == "current"
    assert new["flags"] == ["never_inspected"]
    assert [row["asset"] for row in report["never_inspected"]] == ["PV-OLD", "PV-NEW"]
    never_old = next(r for r in report["never_inspected"] if r["asset"] == "PV-OLD")
    assert never_old["installed_on"] == "2025-06-01"
    assert never_old["overdue_days"] == 29
    rollup = report["rollup"]
    assert rollup["never_inspected"] == 2
    assert rollup["unknown_basis"] == 0
    assert rollup["evidenced_bp"] == 10000


def test_latest_inspection_wins_and_history_counts(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01", installed_on="2020-01-01")
    inspect(run, "INS-OLD", "PV-01", "2024-01-01T00:00:00Z", result="fail")
    inspect(run, "INS-MID", "PV-01", "2025-01-01T00:00:00Z", result="conditional")
    inspect(run, "INS-NEW", "PV-01", "2026-06-15T12:00:00Z", result="pass")
    status, report, _ = aging(run)
    assert status == 0
    entry = item(report, "PV-01")
    assert entry["inspection_count"] == 3
    assert entry["last_inspection"] == "INS-NEW"
    assert entry["last_result"] == "pass"
    assert entry["basis_date"] == "2026-06-15"
    assert entry["due_date"] == "2027-06-15"
    assert entry["classification"] == "current"
    assert entry["flags"] == []
    assert report["rollup"]["last_failed"] == 0
    assert report["rollup"]["last_conditional"] == 0
    # As of before the newest inspection, the conditional is last.
    status, report, _ = aging(run, "2025-06-30")
    assert status == 0
    entry = item(report, "PV-01")
    assert entry["inspection_count"] == 2
    assert entry["future_inspection_count"] == 1
    assert entry["last_inspection"] == "INS-MID"
    assert entry["last_result"] == "conditional"
    assert entry["due_date"] == "2026-01-01"
    assert entry["classification"] == "current"
    assert entry["flags"] == ["future_inspection", "last_conditional"]


def test_same_instant_tie_breaks_on_inspection_code(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01")
    inspect(run, "INS-A", "PV-01", "2026-06-01T09:00:00Z", result="fail")
    inspect(run, "INS-B", "PV-01", "2026-06-01T09:00:00Z", result="pass")
    status, report, _ = aging(run)
    assert status == 0
    entry = item(report, "PV-01")
    assert entry["inspection_count"] == 2
    assert entry["last_inspection"] == "INS-B"
    assert entry["last_result"] == "pass"
    assert entry["flags"] == []


def test_future_inspection_is_not_last_inspection(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01", installed_on="2025-06-01")
    inspect(run, "INS-FUTURE", "PV-01", "2026-07-01T00:00:00Z")
    status, report, _ = aging(run)
    # The only inspection is after the as-of day, so the snapshot
    # still ages from installed_on and is overdue.
    assert status == 1
    entry = item(report, "PV-01")
    assert entry["inspection_count"] == 0
    assert entry["future_inspection_count"] == 1
    assert entry["last_inspection"] is None
    assert entry["basis"] == "installed_on"
    assert entry["overdue_days"] == 29
    assert entry["flags"] == ["never_inspected", "future_inspection"]
    assert report["rollup"]["future_inspection_assets"] == 1
    # An inspection late on the as-of day itself does count.
    inspect(run, "INS-TODAY", "PV-01", "2026-06-30T23:59:59Z")
    status, report, _ = aging(run)
    assert status == 0
    entry = item(report, "PV-01")
    assert entry["inspection_count"] == 1
    assert entry["future_inspection_count"] == 1
    assert entry["last_inspection"] == "INS-TODAY"
    assert entry["due_date"] == "2027-06-30"
    assert entry["classification"] == "current"
    assert entry["flags"] == ["future_inspection"]


def seed_fleet(run: Runner) -> None:
    """Two sites: overdue, due-soon, current, failed, excluded."""
    add_site(run, "SITE-01")
    add_site(run, "SITE-02")
    add_asset(run, "PV-01", site="SITE-01")
    inspect(run, "INS-PV01", "PV-01", "2025-06-01T00:00:00Z")  # 29d overdue
    add_asset(run, "BAT-01", site="SITE-01", kind="battery", installed_on="2025-07-15")
    add_asset(run, "WT-01", site="SITE-02", kind="wind_turbine")
    inspect(run, "INS-WT01", "WT-01", "2026-06-01T00:00:00Z", result="conditional")
    add_asset(run, "INV-01", site="SITE-02", kind="inverter", status="maintenance")
    inspect(run, "INS-INV01", "INV-01", "2024-01-15T00:00:00Z", result="fail")
    add_asset(run, "PV-02", site="SITE-02", installed_on="2020-01-01", status="planned")
    add_asset(
        run,
        "BAT-02",
        site="SITE-02",
        kind="battery",
        installed_on="2020-01-01",
        status="decommissioned",
    )
    inspect(run, "INS-BAT02", "BAT-02", "2020-06-01T00:00:00Z")


def test_fleet_rollup_bands_and_site_table(run: Runner) -> None:
    seed_fleet(run)
    status, report, _ = aging(run)
    assert status == 1
    assert report["compliant"] is False
    rollup = report["rollup"]
    assert rollup["total"] == 6
    assert rollup["subject"] == 4
    assert rollup["excluded"] == 2
    assert rollup["by_classification"] == {
        "overdue": 2,
        "due_soon": 1,
        "current": 1,
        "never_inspected": 0,
        "excluded": 2,
    }
    assert rollup["overdue"] == 2
    assert rollup["due_soon"] == 1
    assert rollup["current"] == 1
    assert rollup["never_inspected"] == 1
    assert rollup["unknown_basis"] == 0
    assert rollup["last_failed"] == 1
    assert rollup["last_conditional"] == 1
    assert rollup["beyond_grace"] == 2
    assert rollup["max_overdue_days"] == 532
    assert rollup["median_overdue_days"] == 281  # half-up of (29 + 532) / 2
    assert rollup["evidenced_bp"] == 10000
    assert rollup["sites"] == 2
    assert rollup["sites_beyond_grace"] == 2
    # Assets sort by site, then classification severity, then code.
    assert [entry["asset"] for entry in report["assets"]] == [
        "PV-01",
        "BAT-01",
        "INV-01",
        "WT-01",
        "BAT-02",
        "PV-02",
    ]
    assert [row["asset"] for row in report["overdue"]] == ["INV-01", "PV-01"]
    assert [row["asset"] for row in report["due_soon"]] == ["BAT-01"]
    assert report["due_soon"][0]["due_date"] == "2026-07-15"
    assert report["due_soon"][0]["days_until_due"] == 15
    assert report["by_band"]["1_30"]["count"] == 1
    assert report["by_band"]["1_30"]["assets"] == ["PV-01"]
    assert report["by_band"]["over_365"]["count"] == 1
    assert report["by_band"]["over_365"]["assets"] == ["INV-01"]
    assert report["by_band"]["over_365"]["by_kind"]["inverter"] == 1
    assert report["by_band"]["31_90"]["count"] == 0
    sites = {site["site"]: site for site in report["sites"]}
    assert sites["SITE-01"]["total"] == 2
    assert sites["SITE-01"]["subject"] == 2
    assert sites["SITE-01"]["overdue"] == 1
    assert sites["SITE-01"]["due_soon"] == 1
    assert sites["SITE-01"]["never_inspected"] == 1
    assert sites["SITE-01"]["max_overdue_days"] == 29
    assert sites["SITE-01"]["compliant"] is False
    assert sites["SITE-02"]["total"] == 4
    assert sites["SITE-02"]["subject"] == 2
    assert sites["SITE-02"]["excluded"] == 2
    assert sites["SITE-02"]["overdue"] == 1
    assert sites["SITE-02"]["current"] == 1
    assert sites["SITE-02"]["max_overdue_days"] == 532
    assert sites["SITE-02"]["compliant"] is False
    # Grace covering the worst asset makes the fleet compliant
    # while both assets remain classified overdue.
    status, report, _ = aging(run, AS_OF, "--grace-days", "532")
    assert status == 0
    assert report["rollup"]["overdue"] == 2
    assert report["rollup"]["beyond_grace"] == 0
    status, _, _ = aging(run, AS_OF, "--grace-days", "531")
    assert status == 1


def test_site_scope_limits_assets_and_rollup(run: Runner) -> None:
    seed_fleet(run)
    status, report, _ = aging(run, AS_OF, "--site", "SITE-02")
    assert status == 1
    assert report["site"] == "SITE-02"
    assert [site["site"] for site in report["sites"]] == ["SITE-02"]
    assert {entry["site"] for entry in report["assets"]} == {"SITE-02"}
    assert report["rollup"]["total"] == 4
    assert report["rollup"]["sites"] == 1
    status, report, _ = aging(run, AS_OF, "--site", "SITE-01", "--grace-days", "29")
    assert status == 0
    assert report["rollup"]["total"] == 2
    assert report["compliant"] is True


@pytest.mark.parametrize(
    "status_name", ["installed", "operating", "maintenance", "faulted", "curtailed"]
)
def test_every_in_service_status_is_subject(run: Runner, status_name: str) -> None:
    add_site(run)
    add_asset(run, "PV-01", installed_on="2025-06-01", status=status_name)
    status, report, _ = aging(run)
    assert status == 1
    entry = item(report, "PV-01")
    assert entry["status"] == status_name
    assert entry["subject"] is True
    assert entry["classification"] == "overdue"
    assert entry["overdue_days"] == 29


@pytest.mark.parametrize("status_name", ["planned", "decommissioned"])
def test_excluded_statuses_never_fail(run: Runner, status_name: str) -> None:
    add_site(run)
    add_asset(run, "PV-01", installed_on="2020-01-01", status=status_name)
    inspect(run, "INS-01", "PV-01", "2020-06-01T00:00:00Z", result="fail")
    status, report, _ = aging(run)
    assert status == 0
    assert report["compliant"] is True
    entry = item(report, "PV-01")
    assert entry["subject"] is False
    assert entry["classification"] == "excluded"
    assert entry["due_date"] == "2021-06-01"
    assert entry["overdue_days"] == 0
    assert entry["overdue_band"] is None
    assert entry["beyond_grace"] is False
    assert report["overdue"] == []
    assert report["rollup"]["excluded"] == 1
    assert report["rollup"]["last_failed"] == 0
    assert report["sites"][0]["compliant"] is True


@pytest.mark.parametrize(
    ("result", "flag"), [("fail", "last_failed"), ("conditional", "last_conditional")]
)
def test_last_result_flagged_without_invented_interval(run: Runner, result: str, flag: str) -> None:
    add_site(run)
    add_asset(run, "PV-01")
    inspect(run, "INS-01", "PV-01", "2026-06-01T00:00:00Z", result=result)
    status, report, _ = aging(run)
    assert status == 0
    entry = item(report, "PV-01")
    # Same due date as a pass: no re-inspection interval is stored.
    assert entry["due_date"] == "2027-06-01"
    assert entry["classification"] == "current"
    assert entry["last_result"] == result
    assert entry["flags"] == [flag]
    assert report["rollup"][flag] == 1


def test_text_rendering_names_the_chase_lists(run: Runner) -> None:
    seed_fleet(run)
    status, _, text = run("inspection", "aging", "--as-of", AS_OF, as_json=False)
    assert status == 1
    assert (
        "fleet inspection aging as of 2026-06-30: 4 subject assets (2 excluded),"
        " 2 overdue (2 beyond 0d grace), 1 due within 30d,"
        " 1 never inspected (0 unknown basis), interval 365d" in text
    )
    assert "SITE-01" in text
    assert "SITE-02" in text
    assert (
        "overdue INV-01 at SITE-02 (maintenance): due 2025-01-14"
        " (last_inspection 2024-01-15), 532d past [over_365]" in text
    )
    assert (
        "overdue PV-01 at SITE-01 (operating): due 2026-06-01"
        " (last_inspection 2025-06-01), 29d past [1_30]" in text
    )
    assert "due soon BAT-01 at SITE-01: due 2026-07-15 in 15d (installed_on)" in text
    assert "never inspected BAT-01 at SITE-01: installed 2025-07-15, due 2026-07-15" in text
    status, _, text = run(
        "inspection", "aging", "--as-of", AS_OF, "--site", "SITE-01", as_json=False
    )
    assert status == 1
    assert "SITE-01 inspection aging as of 2026-06-30: 2 subject assets" in text
    assert "INV-01" not in text


@pytest.mark.parametrize(
    ("extra", "error", "expected_status"),
    [
        (("--as-of", "2026-13-01"), "bad_date", 2),
        (("--as-of", "30-06-2026"), "bad_date", 2),
        (("--as-of", "not-a-date"), "bad_date", 2),
        (("--as-of", "2026-02-30"), "bad_date", 2),
        (("--as-of", AS_OF, "--interval-days", "0"), "non_positive_value", 2),
        (("--as-of", AS_OF, "--interval-days", "-30"), "non_positive_value", 2),
        (("--as-of", AS_OF, "--grace-days", "-1"), "negative_value", 2),
        (("--as-of", AS_OF, "--due-within-days", "-1"), "negative_value", 2),
        (("--as-of", AS_OF, "--site", "bad code!"), "bad_code", 2),
        (("--as-of", AS_OF, "--site", "SITE-99"), "site_not_found", 1),
    ],
)
def test_bad_inputs_are_errors(
    seeded: Runner, extra: tuple[str, ...], error: str, expected_status: int
) -> None:
    status, payload, _ = seeded("inspection", "aging", *extra)
    assert status == expected_status
    assert payload["error"] == error  # type: ignore[index]


def test_missing_as_of_is_a_usage_error(run: Runner) -> None:
    with pytest.raises(SystemExit) as excinfo:
        run("inspection", "aging")
    assert excinfo.value.code == 2


def test_help_names_the_policy_flags(run: Runner) -> None:
    with pytest.raises(SystemExit) as excinfo:
        run("inspection", "aging", "--help", as_json=False)
    assert excinfo.value.code == 0


def test_leap_day_inspection_ages_exactly(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01")
    inspect(run, "INS-LEAP", "PV-01", "2024-02-29T12:00:00Z")
    status, report, _ = aging(run, "2025-02-28")
    assert status == 0
    entry = item(report, "PV-01")
    assert entry["due_date"] == "2025-02-28"
    assert entry["days_until_due"] == 0
    assert entry["classification"] == "due_soon"
    status, report, _ = aging(run, "2025-03-01")
    assert status == 1
    assert item(report, "PV-01")["overdue_days"] == 1


def test_calendar_edges_do_not_crash(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01", installed_on="2025-06-01")
    inspect(run, "INS-01", "PV-01", "2025-06-01T00:00:00Z")
    status, report, _ = aging(run, "9999-12-31")
    assert status == 1
    entry = item(report, "PV-01")
    assert entry["due_date"] == "2026-06-01"
    assert entry["overdue_days"] > 2_900_000
    assert entry["overdue_band"] == "over_365"
    status, report, _ = aging(run, "0001-01-01")
    assert status == 0
    entry = item(report, "PV-01")
    assert entry["inspection_count"] == 0
    assert entry["future_inspection_count"] == 1
    assert entry["basis"] == "installed_on"
    assert entry["classification"] == "current"
    assert entry["flags"] == ["never_inspected", "future_inspection"]


def test_huge_interval_due_beyond_calendar(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01")
    inspect(run, "INS-01", "PV-01", "2026-06-01T00:00:00Z")
    status, report, _ = aging(run, AS_OF, "--interval-days", "10000000")
    assert status == 0
    entry = item(report, "PV-01")
    assert entry["due_date"] is None
    assert entry["days_until_due"] == 10000000 - 29
    assert entry["classification"] == "current"
    assert entry["overdue_days"] == 0


def test_overdue_and_due_soon_lists_sort_by_urgency(run: Runner) -> None:
    add_site(run)
    for code, inspected in [
        ("PV-A", "2025-06-01"),  # 29d overdue
        ("PV-B", "2025-01-01"),  # 180d overdue
        ("PV-C", "2025-05-01"),  # 60d overdue
    ]:
        add_asset(run, code)
        inspect(run, f"INS-{code}", code, f"{inspected}T00:00:00Z")
    for code, installed in [("PV-D", "2025-07-20"), ("PV-E", "2025-07-05")]:
        add_asset(run, code, installed_on=installed)  # due in 20d / 5d
    status, report, _ = aging(run)
    assert status == 1
    assert [row["asset"] for row in report["overdue"]] == ["PV-B", "PV-C", "PV-A"]
    assert [row["overdue_days"] for row in report["overdue"]] == [180, 60, 29]
    assert [row["asset"] for row in report["due_soon"]] == ["PV-E", "PV-D"]
    assert [row["days_until_due"] for row in report["due_soon"]] == [5, 20]
    assert report["rollup"]["median_overdue_days"] == 60
    assert report["rollup"]["max_overdue_days"] == 180
    assert report["by_band"]["91_180"]["assets"] == ["PV-B"]
    assert report["by_band"]["31_90"]["assets"] == ["PV-C"]
    assert report["by_band"]["1_30"]["assets"] == ["PV-A"]


def test_evidenced_share_counts_only_known_basis(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-KNOWN", installed_on="2026-01-01")
    add_asset(run, "PV-UNKNOWN")
    add_asset(run, "PV-PLANNED", status="planned")
    status, report, _ = aging(run)
    assert status == 0
    rollup = report["rollup"]
    assert rollup["subject"] == 2
    assert rollup["unknown_basis"] == 1
    assert rollup["evidenced_bp"] == 5000
    assert item(report, "PV-PLANNED")["classification"] == "excluded"
    assert item(report, "PV-PLANNED")["flags"] == []


def test_report_is_read_only_and_repeatable(seeded: Runner) -> None:
    inspect(seeded, "INS-01", "PV-01", "2025-06-01T00:00:00Z")
    first_status, first, _ = aging(seeded)
    second_status, second, _ = aging(seeded)
    assert first_status == second_status == 1
    assert first == second
    status, payload, _ = seeded("inspection", "list")
    assert status == 0
    assert payload["count"] == 1  # type: ignore[index]
    assert "inspection aging" not in MUTATING


def test_report_uses_batched_queries(seeded: Runner, db_path: Path) -> None:
    for index in range(5):
        inspect(seeded, f"INS-{index}", "PV-01", f"202{index}-06-01T00:00:00Z")
    with Store(db_path) as store:
        calls = 0
        original = store.fetch_all

        def counting(sql: str, params: tuple[object, ...] = ()) -> list[object]:
            nonlocal calls
            calls += 1
            return original(sql, params)  # type: ignore[arg-type,return-value]

        store.fetch_all = counting  # type: ignore[method-assign]
        report = inspection_aging.aging_report(store, as_of=AS_OF)
    assert calls == 3  # sites, assets, inspections -- never per asset
    assert item(report, "PV-01")["inspection_count"] == 5  # type: ignore[arg-type]


def test_defaults_match_module_constants(run: Runner) -> None:
    add_site(run)
    status, report, _ = aging(run)
    assert status == 0
    assert report["interval_days"] == inspection_aging.DEFAULT_INTERVAL_DAYS
    assert report["grace_days"] == inspection_aging.DEFAULT_GRACE_DAYS
    assert report["due_within_days"] == inspection_aging.DEFAULT_DUE_WITHIN_DAYS
    assert inspection_aging.SUBJECT_STATUSES == (
        "installed",
        "operating",
        "maintenance",
        "faulted",
        "curtailed",
    )
    assert [name for name, _, _ in inspection_aging.OVERDUE_BANDS] == [
        "1_30",
        "31_90",
        "91_180",
        "181_365",
        "over_365",
    ]


def test_band_counts_split_by_kind_and_grace(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01")
    inspect(run, "INS-PV", "PV-01", "2025-06-01T00:00:00Z")  # 29d overdue
    add_asset(run, "BAT-01", kind="battery")
    inspect(run, "INS-BAT", "BAT-01", "2025-06-20T00:00:00Z")  # 10d overdue
    add_asset(run, "WT-01", kind="wind_turbine")
    inspect(run, "INS-WT", "WT-01", "2025-06-10T00:00:00Z")  # 20d overdue
    status, report, _ = aging(run, AS_OF, "--grace-days", "15")
    assert status == 1
    band = report["by_band"]["1_30"]
    assert band["count"] == 3
    assert band["beyond_grace"] == 2
    assert band["assets"] == ["PV-01", "WT-01", "BAT-01"]
    assert band["by_kind"] == {
        "solar_array": 1,
        "wind_turbine": 1,
        "battery": 1,
        "inverter": 0,
    }
    assert report["rollup"]["median_overdue_days"] == 20
    assert report["rollup"]["beyond_grace"] == 2


def test_only_noncompliant_site_counts_toward_sites_beyond_grace(run: Runner) -> None:
    add_site(run, "SITE-01")
    add_site(run, "SITE-02")
    add_asset(run, "PV-01", site="SITE-01")
    inspect(run, "INS-01", "PV-01", "2026-06-01T00:00:00Z")
    add_asset(run, "PV-02", site="SITE-02")
    inspect(run, "INS-02", "PV-02", "2025-06-01T00:00:00Z")
    status, report, _ = aging(run)
    assert status == 1
    sites = {site["site"]: site for site in report["sites"]}
    assert sites["SITE-01"]["compliant"] is True
    assert sites["SITE-01"]["current"] == 1
    assert sites["SITE-02"]["compliant"] is False
    assert sites["SITE-02"]["overdue"] == 1
    assert report["rollup"]["sites_beyond_grace"] == 1
    assert report["compliant"] is False


def test_unknown_basis_text_rendering(seeded: Runner) -> None:
    status, _, text = seeded("inspection", "aging", "--as-of", AS_OF, as_json=False)
    assert status == 0
    assert (
        "fleet inspection aging as of 2026-06-30: 2 subject assets (0 excluded),"
        " 0 overdue (0 beyond 0d grace), 0 due within 30d,"
        " 2 never inspected (2 unknown basis), interval 365d" in text
    )
    assert "never inspected PV-01 at SITE-01: installed unknown, due unknown" in text
    assert "never inspected BAT-01 at SITE-01: installed unknown, due unknown" in text
    assert "overdue PV-01" not in text


def test_every_asset_kind_is_subject(run: Runner) -> None:
    add_site(run)
    for code, kind in [
        ("PV-01", "solar_array"),
        ("WT-01", "wind_turbine"),
        ("BAT-01", "battery"),
        ("INV-01", "inverter"),
    ]:
        add_asset(run, code, kind=kind, installed_on="2026-01-01")
    status, report, _ = aging(run)
    assert status == 0
    assert report["rollup"]["subject"] == 4
    assert report["rollup"]["current"] == 4
    assert {entry["kind"] for entry in report["assets"]} == {
        "solar_array",
        "wind_turbine",
        "battery",
        "inverter",
    }
    assert all(entry["classification"] == "current" for entry in report["assets"])


def test_inspection_offset_normalises_to_utc_day(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01")
    # 2025-07-01T01:00+02:00 is 2025-06-30T23:00Z, so the basis
    # day is 2025-06-30 and the asset is due on the as-of day.
    inspect(run, "INS-01", "PV-01", "2025-07-01T01:00:00+02:00")
    status, report, _ = aging(run)
    assert status == 0
    entry = item(report, "PV-01")
    assert entry["basis_date"] == "2025-06-30"
    assert entry["due_date"] == AS_OF
    assert entry["classification"] == "due_soon"


def test_inspections_do_not_leak_between_assets(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01")
    add_asset(run, "PV-02", installed_on="2025-06-01")
    inspect(run, "INS-01", "PV-01", "2026-06-01T00:00:00Z")
    status, report, _ = aging(run)
    assert status == 1
    assert item(report, "PV-01")["classification"] == "current"
    assert item(report, "PV-01")["inspection_count"] == 1
    other = item(report, "PV-02")
    assert other["inspection_count"] == 0
    assert other["basis"] == "installed_on"
    assert other["classification"] == "overdue"
    assert other["flags"] == ["never_inspected"]


def test_grace_applies_to_never_inspected_overdue(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01", installed_on="2025-06-01")  # 29d overdue
    status, report, _ = aging(run, AS_OF, "--grace-days", "29")
    assert status == 0
    assert item(report, "PV-01")["beyond_grace"] is False
    assert report["by_band"]["1_30"]["beyond_grace"] == 0
    status, report, _ = aging(run, AS_OF, "--grace-days", "28")
    assert status == 1
    assert report["by_band"]["1_30"]["beyond_grace"] == 1


def test_wide_due_window_and_daily_interval(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01")
    inspect(run, "INS-01", "PV-01", "2026-06-29T00:00:00Z")
    status, report, _ = aging(run, AS_OF, "--interval-days", "1")
    assert status == 0
    assert item(report, "PV-01")["due_date"] == AS_OF
    assert item(report, "PV-01")["classification"] == "due_soon"
    status, report, _ = aging(run, AS_OF, "--due-within-days", "400")
    assert status == 0
    assert item(report, "PV-01")["days_until_due"] == 364
    assert item(report, "PV-01")["classification"] == "due_soon"


def test_site_scope_on_empty_site(run: Runner) -> None:
    add_site(run, "SITE-01")
    add_site(run, "SITE-02")
    add_asset(run, "PV-01", site="SITE-01", installed_on="2020-01-01")
    status, report, _ = aging(run, AS_OF, "--site", "SITE-02")
    assert status == 0
    assert report["assets"] == []
    assert report["sites"][0]["site"] == "SITE-02"
    assert report["sites"][0]["total"] == 0
    assert report["rollup"]["total"] == 0
    assert report["compliant"] is True
    status, _, _ = aging(run, AS_OF, "--site", "SITE-01")
    assert status == 1


def test_excluded_asset_future_inspection_still_flagged(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01", status="planned")
    inspect(run, "INS-01", "PV-01", "2027-01-01T00:00:00Z")
    status, report, _ = aging(run)
    assert status == 0
    entry = item(report, "PV-01")
    assert entry["classification"] == "excluded"
    assert entry["inspection_count"] == 0
    assert entry["future_inspection_count"] == 1
    assert entry["flags"] == ["future_inspection"]
    assert report["rollup"]["future_inspection_assets"] == 1
    assert report["rollup"]["never_inspected"] == 0
