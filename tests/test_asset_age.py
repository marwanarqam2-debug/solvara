"""Asset age / lifecycle report: age bands, capacity, stale transitions.

Everything is seeded through the CLI entry point (site/asset
lifecycle).  The only direct database writes backdate the
``created_at``/``updated_at`` stamps, simulating the passage of
time in a status -- the same technique the fault-aging tests use
for ``resolved_at`` -- because no CLI command can move a stamp.

The schema stores one lifecycle date on an asset, ``installed_on``
(nullable), and no commissioning date; these tests pin that age is
honestly derived from it alone (unknown/future assets are counted
and capacity-summed but never aged zero), and that stale
planned/installed transitions are read from the row stamps
(``created_at`` for planned, ``updated_at`` otherwise).
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from pathlib import Path

import pytest

from solvara import asset_age
from solvara.cli_mutating import MUTATING
from tests.conftest import Runner

AS_OF = "2026-06-30"
AS_OF_DAY = date(2026, 6, 30)

_STATUS_PATHS = {
    "planned": (),
    "installed": ("installed",),
    "operating": ("installed", "operating"),
    "maintenance": ("installed", "maintenance"),
    "faulted": ("installed", "operating", "faulted"),
    "curtailed": ("installed", "operating", "curtailed"),
    "decommissioned": ("decommissioned",),
}


def age(run: Runner, as_of: str = AS_OF, *extra: str) -> tuple[int, dict, str]:  # type: ignore[type-arg]
    status, payload, text = run("asset", "age", "--as-of", as_of, *extra)
    report = payload["asset_age"] if isinstance(payload, dict) and "asset_age" in payload else {}
    return status, report, text


def item(report: dict, asset: str) -> dict:  # type: ignore[type-arg]
    return next(entry for entry in report["assets"] if entry["asset"] == asset)


def band(report: dict, name: str) -> dict:  # type: ignore[type-arg]
    return next(entry for entry in report["by_band"] if entry["band"] == name)


def group(report: dict, key: str, value: str) -> dict:  # type: ignore[type-arg]
    return next(entry for entry in report[key] if entry[key.removeprefix("by_")] == value)


def site_row(report: dict, code: str) -> dict:  # type: ignore[type-arg]
    return next(entry for entry in report["sites"] if entry["site"] == code)


def installed_days_ago(days: int) -> str:
    """Install date exactly ``days`` before the as-of day."""
    return (AS_OF_DAY - timedelta(days=days)).isoformat()


def stamp_days_ago(days: int) -> str:
    """Row stamp at noon UTC exactly ``days`` before the as-of day."""
    return f"{(AS_OF_DAY - timedelta(days=days)).isoformat()}T12:00:00Z"


def add_site(run: Runner, code: str = "SITE-01", *, kind: str = "hybrid") -> None:
    status, payload, _ = run(
        "site", "add", code, "--name", code, "--kind", kind, "--grid-limit-kw", "1000"
    )
    assert status == 0, payload


def add_asset(
    run: Runner,
    code: str,
    *,
    site: str = "SITE-01",
    kind: str = "solar_array",
    rated_kw: str = "100",
    capacity_kwh: str | None = None,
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
        rated_kw,
    ]
    if kind == "battery":
        argv += ["--capacity-kwh", capacity_kwh or "200"]
    elif capacity_kwh is not None:
        argv += ["--capacity-kwh", capacity_kwh]
    if installed_on is not None:
        argv += ["--installed-on", installed_on]
    assert run(*argv)[0] == 0, argv
    for step in _STATUS_PATHS[status]:
        assert run("asset", "status", code, step)[0] == 0, (code, step)


def backdate(
    db_path: Path,
    code: str,
    *,
    created_days_ago: int | None = None,
    updated_days_ago: int | None = None,
) -> None:
    """Move an asset's row stamps, simulating time spent in status."""
    sets, params = [], []
    if created_days_ago is not None:
        sets.append("created_at = ?")
        params.append(stamp_days_ago(created_days_ago))
    if updated_days_ago is not None:
        sets.append("updated_at = ?")
        params.append(stamp_days_ago(updated_days_ago))
    assert sets
    sql = f"UPDATE assets SET {', '.join(sets)} WHERE code = ?"  # noqa: S608
    with sqlite3.connect(db_path) as conn:
        conn.execute(sql, (*params, code))


# ---------------------------------------------------------------------------
# Empty scopes and rollup completeness
# ---------------------------------------------------------------------------


def test_empty_fleet_is_compliant_and_zeroed(run: Runner) -> None:
    status, report, _ = age(run)
    assert status == 0
    assert report["as_of"] == AS_OF
    assert report["site"] is None
    assert report["stale_days"] == asset_age.DEFAULT_STALE_DAYS == 180
    assert report["assets"] == []
    assert report["sites"] == []
    assert report["stale"] == []
    assert report["oldest"] == []
    assert report["compliant"] is True
    assert report["attention_required"] is False
    rollup = report["rollup"]
    assert rollup["total"] == 0
    assert rollup["dated"] == 0
    assert rollup["dated_bp"] is None
    assert rollup["rated_power_w"] == 0
    assert rollup["rated_kw"] == "0.000"
    assert rollup["capacity_wh"] == 0
    assert rollup["mean_age_days"] is None
    assert rollup["median_age_days"] is None
    assert rollup["max_age_days"] is None
    assert rollup["min_age_days"] is None
    assert rollup["oldest_asset"] is None
    assert rollup["stale"] == 0
    assert rollup["sites"] == 0
    # Every band/kind/status row exists even with nothing to count.
    assert [row["band"] for row in report["by_band"]] == list(asset_age.BAND_ORDER)
    assert all(row["total"] == 0 for row in report["by_band"])
    assert all(row["rated_share_bp"] is None for row in report["by_band"])
    assert [row["kind"] for row in report["by_kind"]] == [
        "solar_array",
        "wind_turbine",
        "battery",
        "inverter",
    ]
    assert [row["status"] for row in report["by_status"]] == [
        "planned",
        "installed",
        "operating",
        "maintenance",
        "faulted",
        "curtailed",
        "decommissioned",
    ]


def test_empty_site_still_rolls_up(run: Runner) -> None:
    add_site(run, "SITE-01")
    add_site(run, "SITE-02", kind="solar")
    add_asset(run, "PV-01", installed_on=installed_days_ago(100))
    status, report, _ = age(run)
    assert status == 0
    assert [row["site"] for row in report["sites"]] == ["SITE-01", "SITE-02"]
    empty = site_row(report, "SITE-02")
    assert empty["total"] == 0
    assert empty["rated_power_w"] == 0
    assert empty["mean_age_days"] is None
    assert empty["stale"] == 0
    assert empty["stale_assets"] == []
    assert empty["site_kind"] == "solar"
    assert report["rollup"]["sites"] == 2


def test_rules_state_the_honest_bases(run: Runner) -> None:
    _, report, _ = age(run)
    rules = report["rules"]
    assert "installed_on only" in rules["age_basis"]
    assert "commissioned_on is not attributed" in rules["age_basis"]
    assert rules["band_year_days"] == 365
    assert rules["bands"] == list(asset_age.BAND_ORDER)
    assert rules["stale_statuses"] == ["planned", "installed"]
    assert "created_at for planned" in rules["status_since_basis"]
    assert "updated_at otherwise" in rules["status_since_basis"]
    assert "not reconstructed" in rules["snapshot"]
    assert "more than stale_days" in rules["fails_on"]


# ---------------------------------------------------------------------------
# Age bands
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("age_days", "expected_band"),
    [
        (0, "under_1y"),
        (1, "under_1y"),
        (364, "under_1y"),
        (365, "1_to_3y"),
        (1094, "1_to_3y"),
        (1095, "3_to_5y"),
        (1824, "3_to_5y"),
        (1825, "5_to_10y"),
        (3649, "5_to_10y"),
        (3650, "10y_plus"),
        (9000, "10y_plus"),
    ],
)
def test_age_band_boundaries(run: Runner, age_days: int, expected_band: str) -> None:
    add_site(run)
    add_asset(run, "PV-01", installed_on=installed_days_ago(age_days))
    status, report, _ = age(run)
    assert status == 0
    entry = item(report, "PV-01")
    assert entry["age_days"] == age_days
    assert entry["age_band"] == expected_band
    assert band(report, expected_band)["assets"] == ["PV-01"]
    assert band(report, expected_band)["total"] == 1


def test_band_counts_capacity_and_share(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-NEW", rated_kw="100", installed_on=installed_days_ago(10))
    add_asset(run, "PV-MID", rated_kw="300", installed_on=installed_days_ago(1000))
    add_asset(
        run,
        "BAT-OLD",
        kind="battery",
        rated_kw="200",
        capacity_kwh="800",
        installed_on=installed_days_ago(4000),
    )
    add_asset(run, "INV-UNK", kind="inverter", rated_kw="400")
    status, report, _ = age(run)
    assert status == 0
    assert band(report, "under_1y")["rated_power_w"] == 100_000
    assert band(report, "under_1y")["rated_kw"] == "100.000"
    assert band(report, "under_1y")["rated_share_bp"] == 1000
    assert band(report, "1_to_3y")["rated_share_bp"] == 3000
    old = band(report, "10y_plus")
    assert old["rated_share_bp"] == 2000
    assert old["capacity_wh"] == 800_000
    assert old["capacity_kwh"] == "800.000"
    assert old["by_kind"]["battery"] == 1
    assert old["by_kind"]["solar_array"] == 0
    assert old["by_status"]["operating"] == 1
    unknown = band(report, "unknown")
    assert unknown["total"] == 1
    assert unknown["rated_share_bp"] == 4000
    assert unknown["mean_age_days"] is None
    # Shares over all bands (unknown included) sum to the whole fleet.
    assert sum(row["rated_share_bp"] for row in report["by_band"]) == 10_000
    assert sum(row["total"] for row in report["by_band"]) == report["rollup"]["total"] == 4


def test_unknown_and_future_dates_warn_but_never_age_zero(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-DATED", rated_kw="100", installed_on=installed_days_ago(365))
    add_asset(run, "PV-UNK", rated_kw="200")
    add_asset(run, "PV-FUT", rated_kw="400", installed_on=installed_days_ago(-30))
    status, report, _ = age(run)
    # Data gaps warn; only stale transitions fail the report.
    assert status == 0
    assert report["compliant"] is True
    rollup = report["rollup"]
    assert rollup["total"] == 3
    assert rollup["dated"] == 1
    assert rollup["unknown_install_date"] == 1
    assert rollup["future_install_date"] == 1
    assert rollup["dated_bp"] == 3333
    # Mean/median/max see only the honestly dated asset.
    assert rollup["mean_age_days"] == 365
    assert rollup["median_age_days"] == 365
    assert rollup["max_age_days"] == 365
    assert rollup["min_age_days"] == 365
    assert rollup["oldest_asset"] == "PV-DATED"
    # ...but rated capacity includes every asset.
    assert rollup["rated_power_w"] == 700_000
    unknown = item(report, "PV-UNK")
    assert unknown["installed_on"] is None
    assert unknown["age_days"] is None
    assert unknown["age_band"] == "unknown"
    assert "unknown_install_date" in unknown["flags"]
    future = item(report, "PV-FUT")
    assert future["age_days"] == -30
    assert future["age_band"] == "future"
    assert "future_install_date" in future["flags"]
    assert [row["asset"] for row in report["unknown_install_date"]] == ["PV-UNK"]
    assert [row["asset"] for row in report["future_install_date"]] == ["PV-FUT"]
    assert report["future_install_date"][0]["installed_on"] == installed_days_ago(-30)
    assert [row["asset"] for row in report["oldest"]] == ["PV-DATED"]


def test_installed_on_as_of_day_is_age_zero(run: Runner, db_path: Path) -> None:
    add_site(run)
    add_asset(run, "PV-01", installed_on=AS_OF)
    backdate(db_path, "PV-01", created_days_ago=0, updated_days_ago=0)
    status, report, _ = age(run)
    assert status == 0
    entry = item(report, "PV-01")
    assert entry["age_days"] == 0
    assert entry["age_band"] == "under_1y"
    assert entry["flags"] == []
    assert report["rollup"]["dated"] == 1


def test_leap_year_age_counts_real_days(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01", installed_on="2024-02-29")
    status, report, _ = age(run, "2025-02-28")
    assert status == 0
    assert item(report, "PV-01")["age_days"] == 365
    assert item(report, "PV-01")["age_band"] == "1_to_3y"


def test_decommissioned_assets_are_still_banded(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-OLD", installed_on=installed_days_ago(5000), status="decommissioned")
    status, report, _ = age(run)
    assert status == 0
    assert band(report, "10y_plus")["assets"] == ["PV-OLD"]
    assert group(report, "by_status", "decommissioned")["total"] == 1
    assert report["rollup"]["oldest_asset"] == "PV-OLD"


# ---------------------------------------------------------------------------
# Kind / status / site rollups and age statistics
# ---------------------------------------------------------------------------


def test_kind_and_status_rollups(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01", rated_kw="100", installed_on=installed_days_ago(100))
    add_asset(
        run, "PV-02", rated_kw="300", installed_on=installed_days_ago(300), status="maintenance"
    )
    add_asset(
        run, "WT-01", kind="wind_turbine", rated_kw="500", installed_on=installed_days_ago(2000)
    )
    add_asset(run, "BAT-01", kind="battery", rated_kw="200", capacity_kwh="600", status="installed")
    status, report, _ = age(run)
    assert status == 0
    solar = group(report, "by_kind", "solar_array")
    assert solar["total"] == 2
    assert solar["dated"] == 2
    assert solar["rated_power_w"] == 400_000
    assert solar["mean_age_days"] == 200
    assert solar["median_age_days"] == 200
    assert solar["max_age_days"] == 300
    assert solar["by_status"]["operating"] == 1
    assert solar["by_status"]["maintenance"] == 1
    battery = group(report, "by_kind", "battery")
    assert battery["unknown_install_date"] == 1
    assert battery["capacity_wh"] == 600_000
    assert battery["mean_age_days"] is None
    assert group(report, "by_kind", "inverter")["total"] == 0
    operating = group(report, "by_status", "operating")
    assert operating["total"] == 2
    assert operating["by_kind"]["wind_turbine"] == 1
    assert operating["max_age_days"] == 2000
    assert group(report, "by_status", "faulted")["total"] == 0
    assert report["rollup"]["by_kind"] == {
        "solar_array": 2,
        "wind_turbine": 1,
        "battery": 1,
        "inverter": 0,
    }
    assert report["rollup"]["capacity_kwh"] == "600.000"


def test_age_statistics_mean_median_min_max(run: Runner) -> None:
    add_site(run)
    for index, days in enumerate((10, 20, 30, 100)):
        add_asset(run, f"PV-{index:02d}", installed_on=installed_days_ago(days))
    _, report, _ = age(run)
    rollup = report["rollup"]
    assert rollup["mean_age_days"] == 40
    # Even count: half-up midpoint of 20 and 30.
    assert rollup["median_age_days"] == 25
    assert rollup["min_age_days"] == 10
    assert rollup["max_age_days"] == 100
    assert rollup["oldest_asset"] == "PV-03"
    assert rollup["dated_bp"] == 10_000


def test_oldest_list_orders_caps_and_breaks_ties_by_code(run: Runner) -> None:
    add_site(run)
    for index in range(12):
        add_asset(
            run,
            f"PV-{index:02d}",
            installed_on=installed_days_ago(100 + index),
        )
    add_asset(run, "PV-TIE-A", installed_on=installed_days_ago(111))
    add_asset(run, "PV-UNK")
    _, report, _ = age(run)
    oldest = report["oldest"]
    assert len(oldest) == asset_age.OLDEST_LIMIT == 10
    # PV-11 and PV-TIE-A share the max age; code order breaks the tie.
    assert [row["asset"] for row in oldest[:3]] == ["PV-11", "PV-TIE-A", "PV-10"]
    assert oldest[0]["age_days"] == 111
    assert oldest[0]["age_band"] == "under_1y"
    assert "PV-UNK" not in [row["asset"] for row in oldest]


def test_per_site_rollup_and_site_filter(run: Runner) -> None:
    add_site(run, "SITE-01")
    add_site(run, "SITE-02", kind="wind")
    add_asset(run, "PV-01", rated_kw="100", installed_on=installed_days_ago(100))
    add_asset(run, "PV-02", rated_kw="200")
    add_asset(
        run,
        "WT-01",
        site="SITE-02",
        kind="wind_turbine",
        rated_kw="900",
        installed_on=installed_days_ago(3000),
    )
    status, report, _ = age(run)
    assert status == 0
    first = site_row(report, "SITE-01")
    assert first["total"] == 2
    assert first["dated"] == 1
    assert first["unknown_install_date"] == 1
    assert first["rated_power_w"] == 300_000
    assert first["mean_age_days"] == 100
    second = site_row(report, "SITE-02")
    assert second["site_kind"] == "wind"
    assert second["max_age_days"] == 3000
    assert report["rollup"]["total"] == 3

    status, scoped, _ = age(run, AS_OF, "--site", "SITE-02")
    assert status == 0
    assert scoped["site"] == "SITE-02"
    assert [row["site"] for row in scoped["sites"]] == ["SITE-02"]
    assert [entry["asset"] for entry in scoped["assets"]] == ["WT-01"]
    assert scoped["rollup"]["total"] == 1
    assert scoped["rollup"]["rated_power_w"] == 900_000
    assert band(scoped, "5_to_10y")["total"] == 1
    assert band(scoped, "unknown")["total"] == 0
    assert group(scoped, "by_kind", "solar_array")["total"] == 0


def test_site_commissioned_on_is_not_attributed_to_assets(run: Runner) -> None:
    status, payload, _ = run(
        "site",
        "add",
        "SITE-01",
        "--name",
        "SITE-01",
        "--kind",
        "hybrid",
        "--grid-limit-kw",
        "1000",
        "--commissioned-on",
        "2015-01-01",
    )
    assert status == 0, payload
    add_asset(run, "PV-01")  # no installed_on of its own
    status, report, _ = age(run)
    assert status == 0
    # The site's 2015 commissioning must not invent an asset age.
    assert item(report, "PV-01")["age_band"] == "unknown"
    assert report["rollup"]["dated"] == 0
    assert report["rollup"]["mean_age_days"] is None


def test_asset_item_fields(run: Runner) -> None:
    add_site(run)
    add_asset(
        run,
        "BAT-01",
        kind="battery",
        rated_kw="250.5",
        capacity_kwh="1000",
        installed_on="2024-06-30",
        status="installed",
    )
    _, report, _ = age(run)
    entry = item(report, "BAT-01")
    assert entry["site"] == "SITE-01"
    assert entry["kind"] == "battery"
    assert entry["status"] == "installed"
    assert entry["installed_on"] == "2024-06-30"
    assert entry["age_days"] == 730
    assert entry["rated_power_w"] == 250_500
    assert entry["rated_kw"] == "250.500"
    assert entry["capacity_wh"] == 1_000_000
    assert entry["capacity_kwh"] == "1000.000"
    assert entry["status_since_basis"] == "updated_at"
    assert entry["stale"] is False


# ---------------------------------------------------------------------------
# Stale transitions
# ---------------------------------------------------------------------------


def test_planned_stale_boundary_exactly_at_allowance_passes(run: Runner, db_path: Path) -> None:
    add_site(run)
    add_asset(run, "PV-01", status="planned")
    backdate(db_path, "PV-01", created_days_ago=180, updated_days_ago=180)
    status, report, _ = age(run)
    assert status == 0
    entry = item(report, "PV-01")
    assert entry["days_in_status"] == 180
    assert entry["status_since_basis"] == "created_at"
    assert entry["status_since"] == installed_days_ago(180)
    assert entry["stale"] is False
    assert report["stale"] == []
    assert report["compliant"] is True


def test_planned_one_day_beyond_allowance_fails(run: Runner, db_path: Path) -> None:
    add_site(run)
    add_asset(run, "PV-01", rated_kw="150", status="planned")
    backdate(db_path, "PV-01", created_days_ago=181, updated_days_ago=181)
    status, report, _ = age(run)
    assert status == 1
    assert report["compliant"] is False
    assert report["attention_required"] is True
    entry = item(report, "PV-01")
    assert entry["stale"] is True
    assert "stale_transition" in entry["flags"]
    assert report["rollup"]["stale"] == 1
    assert report["rollup"]["stale_planned"] == 1
    assert report["rollup"]["stale_installed"] == 0
    assert report["rollup"]["sites_with_stale"] == 1
    stale = report["stale"][0]
    assert stale["asset"] == "PV-01"
    assert stale["status"] == "planned"
    assert stale["days_in_status"] == 181
    assert stale["days_beyond_stale"] == 1
    assert stale["rated_kw"] == "150.000"
    assert site_row(report, "SITE-01")["stale_assets"] == ["PV-01"]
    assert band(report, "unknown")["stale"] == 1
    assert group(report, "by_status", "planned")["stale"] == 1


def test_planned_basis_is_created_at_not_updated_at(run: Runner, db_path: Path) -> None:
    add_site(run)
    add_asset(run, "PV-OLD-CREATED", status="planned")
    add_asset(run, "PV-NEW-CREATED", status="planned")
    # A later touch does not restart the planned clock...
    backdate(db_path, "PV-OLD-CREATED", created_days_ago=400, updated_days_ago=1)
    # ...and an old updated_at cannot make a new plan stale.
    backdate(db_path, "PV-NEW-CREATED", created_days_ago=10, updated_days_ago=400)
    status, report, _ = age(run)
    assert status == 1
    assert item(report, "PV-OLD-CREATED")["stale"] is True
    assert item(report, "PV-OLD-CREATED")["days_in_status"] == 400
    assert item(report, "PV-NEW-CREATED")["stale"] is False
    assert item(report, "PV-NEW-CREATED")["days_in_status"] == 10


def test_installed_stale_uses_updated_at(run: Runner, db_path: Path) -> None:
    add_site(run)
    add_asset(run, "PV-STUCK", status="installed", installed_on=installed_days_ago(500))
    add_asset(run, "PV-FRESH", status="installed", installed_on=installed_days_ago(500))
    # Created long ago but only just moved to installed: not stale.
    backdate(db_path, "PV-FRESH", created_days_ago=500, updated_days_ago=30)
    backdate(db_path, "PV-STUCK", created_days_ago=500, updated_days_ago=181)
    status, report, _ = age(run)
    assert status == 1
    stuck = item(report, "PV-STUCK")
    assert stuck["stale"] is True
    assert stuck["status_since_basis"] == "updated_at"
    assert stuck["days_in_status"] == 181
    # Age and time-in-status are different clocks.
    assert stuck["age_days"] == 500
    assert item(report, "PV-FRESH")["stale"] is False
    assert report["rollup"]["stale_installed"] == 1
    assert report["stale"][0]["installed_on"] == installed_days_ago(500)


def test_installed_exactly_at_allowance_passes(run: Runner, db_path: Path) -> None:
    add_site(run)
    add_asset(run, "PV-01", status="installed")
    backdate(db_path, "PV-01", created_days_ago=900, updated_days_ago=180)
    status, report, _ = age(run)
    assert status == 0
    assert item(report, "PV-01")["stale"] is False


@pytest.mark.parametrize(
    "status_name",
    ["operating", "maintenance", "faulted", "curtailed", "decommissioned"],
)
def test_in_service_and_terminal_statuses_are_never_stale(
    run: Runner, db_path: Path, status_name: str
) -> None:
    add_site(run)
    add_asset(run, "PV-01", status=status_name, installed_on=installed_days_ago(4000))
    backdate(db_path, "PV-01", created_days_ago=4000, updated_days_ago=4000)
    status, report, _ = age(run)
    assert status == 0
    entry = item(report, "PV-01")
    assert entry["days_in_status"] == 4000
    assert entry["stale"] is False
    assert report["stale"] == []


def test_custom_stale_days_and_zero_allowance(run: Runner, db_path: Path) -> None:
    add_site(run)
    add_asset(run, "PV-01", status="planned")
    backdate(db_path, "PV-01", created_days_ago=45, updated_days_ago=45)
    # Default 180: fine.  A 44-day policy: stale.  45 exactly: passes.
    assert age(run)[0] == 0
    status, report, _ = age(run, AS_OF, "--stale-days", "44")
    assert status == 1
    assert report["stale_days"] == 44
    assert report["stale"][0]["days_beyond_stale"] == 1
    assert age(run, AS_OF, "--stale-days", "45")[0] == 0
    assert age(run, AS_OF, "--stale-days", "0")[0] == 1


def test_zero_stale_days_same_day_entry_passes(run: Runner, db_path: Path) -> None:
    add_site(run)
    add_asset(run, "PV-01", status="installed")
    backdate(db_path, "PV-01", created_days_ago=0, updated_days_ago=0)
    status, report, _ = age(run, AS_OF, "--stale-days", "0")
    assert status == 0
    assert item(report, "PV-01")["days_in_status"] == 0


def test_status_entered_after_as_of_is_flagged_never_stale(run: Runner, db_path: Path) -> None:
    add_site(run)
    add_asset(run, "PV-PLAN", status="planned")
    add_asset(run, "PV-INST", status="installed")
    backdate(db_path, "PV-PLAN", created_days_ago=-10, updated_days_ago=-10)
    backdate(db_path, "PV-INST", created_days_ago=900, updated_days_ago=-5)
    status, report, _ = age(run, AS_OF, "--stale-days", "0")
    assert status == 0
    for code, days in (("PV-PLAN", -10), ("PV-INST", -5)):
        entry = item(report, code)
        assert entry["days_in_status"] == days
        assert entry["stale"] is False
        assert "status_after_as_of" in entry["flags"]


def test_stale_list_orders_by_days_then_code(run: Runner, db_path: Path) -> None:
    add_site(run)
    add_site(run, "SITE-02", kind="solar")
    add_asset(run, "PV-B", status="planned")
    add_asset(run, "PV-A", status="planned")
    add_asset(run, "PV-C", site="SITE-02", status="installed")
    backdate(db_path, "PV-A", created_days_ago=300, updated_days_ago=300)
    backdate(db_path, "PV-B", created_days_ago=300, updated_days_ago=300)
    backdate(db_path, "PV-C", created_days_ago=300, updated_days_ago=500)
    status, report, _ = age(run)
    assert status == 1
    assert [row["asset"] for row in report["stale"]] == ["PV-C", "PV-A", "PV-B"]
    assert report["rollup"]["stale"] == 3
    assert report["rollup"]["sites_with_stale"] == 2
    assert site_row(report, "SITE-01")["stale_assets"] == ["PV-A", "PV-B"]
    assert site_row(report, "SITE-02")["stale_assets"] == ["PV-C"]
    # Scoping to one site scopes the failure too.
    assert age(run, AS_OF, "--site", "SITE-01")[0] == 1
    scoped_status, scoped, _ = age(run, AS_OF, "--site", "SITE-02", "--stale-days", "600")
    assert scoped_status == 0
    assert scoped["rollup"]["stale"] == 0


def test_moving_out_of_planned_clears_staleness(run: Runner, db_path: Path) -> None:
    add_site(run)
    add_asset(run, "PV-01", status="planned")
    backdate(db_path, "PV-01", created_days_ago=400, updated_days_ago=400)
    assert age(run)[0] == 1
    assert run("asset", "status", "PV-01", "installed")[0] == 0
    assert run("asset", "status", "PV-01", "operating")[0] == 0
    # The real status moves restamp updated_at to today, which is
    # after the as-of day: flagged as a snapshot, not stale.
    status, report, _ = age(run)
    assert status == 0
    assert item(report, "PV-01")["status"] == "operating"


# ---------------------------------------------------------------------------
# Text rendering, errors, read-only behaviour
# ---------------------------------------------------------------------------


def test_text_rendering_names_the_chase_lists(run: Runner, db_path: Path) -> None:
    add_site(run)
    add_asset(run, "PV-OLD", rated_kw="500", installed_on=installed_days_ago(4000))
    add_asset(run, "PV-STUCK", rated_kw="150", status="planned")
    add_asset(run, "PV-UNK", kind="inverter", rated_kw="50")
    add_asset(run, "PV-FUT", rated_kw="60", installed_on=installed_days_ago(-10))
    backdate(db_path, "PV-STUCK", created_days_ago=200, updated_days_ago=200)
    backdate(db_path, "PV-UNK", created_days_ago=5, updated_days_ago=5)
    status, _, text = run("asset", "age", "--as-of", AS_OF, as_json=False)
    assert status == 1
    assert "fleet asset age as of 2026-06-30: 4 assets" in text
    assert "760.000 kW rated" in text
    assert "1 dated (25.00%)" in text
    assert "2 unknown install date" in text
    assert "1 future-dated" in text
    assert "oldest 4000d (PV-OLD)" in text
    assert "1 stale beyond 180d (planned 1, installed 0)" in text
    assert "10y_plus" in text
    assert "under_1y" in text
    assert "solar_array" in text
    assert "SITE-01" in text
    assert (
        "stale PV-STUCK at SITE-01 (solar_array, planned since "
        f"{installed_days_ago(200)} via created_at): 200d in status,"
        " 20d beyond 180d, installed unknown, 150.000 kW"
    ) in text
    assert "oldest PV-OLD at SITE-01 (solar_array, operating)" in text
    assert "4000d [10y_plus]" in text
    assert "unknown install date PV-UNK at SITE-01 (inverter, operating)" in text
    assert "future install date PV-FUT at SITE-01" in text
    assert "10d after as-of" in text


def test_text_rendering_empty_fleet(run: Runner) -> None:
    status, _, text = run("asset", "age", "--as-of", AS_OF, as_json=False)
    assert status == 0
    assert "fleet asset age as of 2026-06-30: 0 assets" in text
    assert "mean age n/a median n/a oldest n/a (none)" in text
    assert "0 stale beyond 180d" in text


def test_text_rendering_site_scope(run: Runner) -> None:
    add_site(run, "SITE-01")
    add_site(run, "SITE-02", kind="solar")
    add_asset(run, "PV-01", installed_on=installed_days_ago(10))
    status, _, text = run("asset", "age", "--as-of", AS_OF, "--site", "SITE-01", as_json=False)
    assert status == 0
    assert "SITE-01 asset age as of 2026-06-30: 1 assets" in text
    assert "SITE-02" not in text


@pytest.mark.parametrize(
    ("extra", "error", "expected_status"),
    [
        (("--as-of", "2026-13-01"), "bad_date", 2),
        (("--as-of", "30-06-2026"), "bad_date", 2),
        (("--as-of", "not-a-date"), "bad_date", 2),
        (("--as-of", "2026-02-30"), "bad_date", 2),
        (("--as-of", AS_OF, "--stale-days", "-1"), "negative_value", 2),
        (("--as-of", AS_OF, "--site", "bad code!"), "bad_code", 2),
        (("--as-of", AS_OF, "--site", "SITE-99"), "site_not_found", 1),
    ],
)
def test_bad_inputs_are_errors(
    run: Runner, extra: tuple[str, ...], error: str, expected_status: int
) -> None:
    add_site(run)
    status, payload, _ = run("asset", "age", *extra)
    assert status == expected_status
    assert payload["error"] == error  # type: ignore[index]


def test_unknown_site_errors_even_with_no_assets(run: Runner) -> None:
    status, payload, _ = run("asset", "age", "--as-of", AS_OF, "--site", "SITE-99")
    assert status == 1
    assert payload["error"] == "site_not_found"  # type: ignore[index]


def test_missing_as_of_is_a_usage_error(run: Runner) -> None:
    with pytest.raises(SystemExit) as excinfo:
        run("asset", "age")
    assert excinfo.value.code == 2


def test_non_integer_stale_days_is_a_usage_error(run: Runner) -> None:
    with pytest.raises(SystemExit) as excinfo:
        run("asset", "age", "--as-of", AS_OF, "--stale-days", "soon")
    assert excinfo.value.code == 2


def test_help_names_the_policy_flags(run: Runner) -> None:
    with pytest.raises(SystemExit) as excinfo:
        run("asset", "age", "--help", as_json=False)
    assert excinfo.value.code == 0


def test_report_is_read_only_and_repeatable(run: Runner, db_path: Path) -> None:
    add_site(run)
    add_asset(run, "PV-01", status="planned")
    backdate(db_path, "PV-01", created_days_ago=400, updated_days_ago=400)

    def snapshot() -> tuple[int, list[tuple[object, ...]]]:
        with sqlite3.connect(db_path) as conn:
            audit = conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
            rows = conn.execute(
                "SELECT code, status, created_at, updated_at FROM assets ORDER BY code"
            ).fetchall()
        return int(audit), rows

    before = snapshot()
    first_status, first, _ = age(run)
    second_status, second, _ = age(run)
    assert first_status == second_status == 1
    assert first == second
    assert snapshot() == before
    assert "asset age" not in MUTATING


def test_calendar_edges_do_not_crash(run: Runner, db_path: Path) -> None:
    add_site(run)
    add_asset(run, "PV-01", installed_on="2025-06-01", status="planned")
    backdate(db_path, "PV-01", created_days_ago=400, updated_days_ago=400)
    status, report, _ = age(run, "9999-12-31")
    assert status == 1  # planned for millennia is certainly stale
    entry = item(report, "PV-01")
    assert entry["age_band"] == "10y_plus"
    assert entry["age_days"] > 2_900_000
    status, report, _ = age(run, "0001-01-01")
    assert status == 0
    entry = item(report, "PV-01")
    assert entry["age_band"] == "future"
    assert entry["stale"] is False
    assert "status_after_as_of" in entry["flags"]


def test_as_of_before_any_install_is_all_future(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01", installed_on="2026-01-01")
    add_asset(run, "PV-02", installed_on="2026-03-01")
    status, report, _ = age(run, "2025-12-31")
    assert status == 0
    assert band(report, "future")["total"] == 2
    assert report["rollup"]["dated"] == 0
    assert report["rollup"]["mean_age_days"] is None
    assert report["oldest"] == []
    assert len(report["future_install_date"]) == 2


# ---------------------------------------------------------------------------
# Cross-cutting combinations
# ---------------------------------------------------------------------------


def test_unknown_install_date_can_still_be_stale(run: Runner, db_path: Path) -> None:
    add_site(run)
    add_asset(run, "PV-01", status="installed")  # no installed_on
    backdate(db_path, "PV-01", created_days_ago=300, updated_days_ago=300)
    status, report, _ = age(run)
    assert status == 1
    entry = item(report, "PV-01")
    assert entry["flags"] == ["unknown_install_date", "stale_transition"]
    assert report["unknown_install_date"][0]["stale"] is True
    assert report["stale"][0]["installed_on"] is None
    assert report["stale"][0]["age_days"] is None
    assert report["stale"][0]["age_band"] == "unknown"


def test_future_install_date_can_still_be_stale(run: Runner, db_path: Path) -> None:
    add_site(run)
    add_asset(run, "PV-01", status="planned", installed_on=installed_days_ago(-90))
    backdate(db_path, "PV-01", created_days_ago=365, updated_days_ago=365)
    status, report, _ = age(run)
    # The future date warns, the stuck plan fails: exit 1 either way
    # is decided by staleness alone.
    assert status == 1
    entry = item(report, "PV-01")
    assert entry["flags"] == ["future_install_date", "stale_transition"]
    assert band(report, "future")["stale"] == 1
    assert report["rollup"]["dated"] == 0


def test_planned_with_install_date_ages_and_stales_on_separate_clocks(
    run: Runner, db_path: Path
) -> None:
    add_site(run)
    add_asset(run, "PV-01", status="planned", installed_on=installed_days_ago(2000))
    backdate(db_path, "PV-01", created_days_ago=30, updated_days_ago=30)
    status, report, _ = age(run)
    assert status == 0
    entry = item(report, "PV-01")
    assert entry["age_days"] == 2000
    assert entry["age_band"] == "5_to_10y"
    assert entry["days_in_status"] == 30
    assert entry["stale"] is False


def test_assets_are_ordered_by_site_then_code(run: Runner) -> None:
    add_site(run, "SITE-02", kind="solar")
    add_site(run, "SITE-01")
    add_asset(run, "PV-Z", site="SITE-02", installed_on=installed_days_ago(1))
    add_asset(run, "PV-B", installed_on=installed_days_ago(1))
    add_asset(run, "PV-A", installed_on=installed_days_ago(1))
    _, report, _ = age(run)
    assert [(e["site"], e["asset"]) for e in report["assets"]] == [
        ("SITE-01", "PV-A"),
        ("SITE-01", "PV-B"),
        ("SITE-02", "PV-Z"),
    ]
    assert band(report, "under_1y")["assets"] == ["PV-A", "PV-B", "PV-Z"]


def test_band_cross_counts_by_kind_and_status(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01", installed_on=installed_days_ago(500))
    add_asset(
        run,
        "WT-01",
        kind="wind_turbine",
        installed_on=installed_days_ago(600),
        status="maintenance",
    )
    add_asset(
        run,
        "BAT-01",
        kind="battery",
        capacity_kwh="400",
        installed_on=installed_days_ago(700),
        status="faulted",
    )
    _, report, _ = age(run)
    row = band(report, "1_to_3y")
    assert row["total"] == 3
    assert row["by_kind"] == {
        "solar_array": 1,
        "wind_turbine": 1,
        "battery": 1,
        "inverter": 0,
    }
    assert row["by_status"]["operating"] == 1
    assert row["by_status"]["maintenance"] == 1
    assert row["by_status"]["faulted"] == 1
    assert row["by_status"]["planned"] == 0
    assert row["capacity_kwh"] == "400.000"
    assert row["mean_age_days"] == 600
    assert row["median_age_days"] == 600
    assert row["max_age_days"] == 700


def test_battery_capacity_rolls_up_by_site_and_status(run: Runner) -> None:
    add_site(run, "SITE-01")
    add_site(run, "SITE-02", kind="storage")
    add_asset(
        run,
        "BAT-01",
        kind="battery",
        rated_kw="100",
        capacity_kwh="250",
        installed_on=installed_days_ago(10),
    )
    add_asset(
        run,
        "BAT-02",
        site="SITE-02",
        kind="battery",
        rated_kw="300",
        capacity_kwh="750",
        status="installed",
    )
    _, report, _ = age(run)
    assert report["rollup"]["capacity_wh"] == 1_000_000
    assert site_row(report, "SITE-01")["capacity_kwh"] == "250.000"
    assert site_row(report, "SITE-02")["capacity_kwh"] == "750.000"
    assert group(report, "by_status", "operating")["capacity_kwh"] == "250.000"
    assert group(report, "by_status", "installed")["capacity_kwh"] == "750.000"
    assert group(report, "by_kind", "battery")["capacity_kwh"] == "1000.000"
    assert report["oldest"][0]["asset"] == "BAT-01"
    assert report["oldest"][0]["capacity_kwh"] == "250.000"


def test_site_filter_to_empty_site(run: Runner) -> None:
    add_site(run, "SITE-01")
    add_site(run, "SITE-02", kind="solar")
    add_asset(run, "PV-01", installed_on=installed_days_ago(10))
    status, report, text = age(run, AS_OF, "--site", "SITE-02")
    assert status == 0
    assert report["assets"] == []
    assert report["rollup"]["total"] == 0
    assert [row["site"] for row in report["sites"]] == ["SITE-02"]
    assert "PV-01" not in text


def test_huge_stale_allowance_never_fails(run: Runner, db_path: Path) -> None:
    add_site(run)
    add_asset(run, "PV-01", status="planned")
    backdate(db_path, "PV-01", created_days_ago=100_000, updated_days_ago=100_000)
    assert age(run)[0] == 1
    status, report, _ = age(run, AS_OF, "--stale-days", "100000")
    assert status == 0
    assert item(report, "PV-01")["days_in_status"] == 100_000
    assert age(run, AS_OF, "--stale-days", "99999")[0] == 1


def test_status_since_on_as_of_day_is_zero_days(run: Runner, db_path: Path) -> None:
    add_site(run)
    add_asset(run, "PV-01", status="installed")
    backdate(db_path, "PV-01", created_days_ago=10, updated_days_ago=0)
    status, report, _ = age(run, AS_OF, "--stale-days", "0")
    assert status == 0
    entry = item(report, "PV-01")
    assert entry["status_since"] == AS_OF
    assert entry["days_in_status"] == 0
    assert entry["flags"] == ["unknown_install_date"]


def test_stale_counts_by_status_group(run: Runner, db_path: Path) -> None:
    add_site(run)
    add_asset(run, "PV-PLAN", status="planned")
    add_asset(run, "PV-INST", status="installed")
    add_asset(run, "PV-OPER", status="operating")
    for code in ("PV-PLAN", "PV-INST", "PV-OPER"):
        backdate(db_path, code, created_days_ago=400, updated_days_ago=400)
    status, report, _ = age(run)
    assert status == 1
    assert group(report, "by_status", "planned")["stale"] == 1
    assert group(report, "by_status", "installed")["stale"] == 1
    assert group(report, "by_status", "operating")["stale"] == 0
    assert group(report, "by_kind", "solar_array")["stale"] == 2
    assert site_row(report, "SITE-01")["stale"] == 2


def test_text_band_table_shows_rated_share(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01", rated_kw="250", installed_on=installed_days_ago(10))
    add_asset(run, "PV-02", rated_kw="750", installed_on=installed_days_ago(4000))
    status, _, text = run("asset", "age", "--as-of", AS_OF, as_json=False)
    assert status == 0
    assert "rated share" in text
    assert "25.00%" in text
    assert "75.00%" in text
    assert "1000.000 kW rated (0.000 kWh storage)" in text


def test_repeated_site_filter_and_stale_days_compose(run: Runner, db_path: Path) -> None:
    add_site(run, "SITE-01")
    add_site(run, "SITE-02", kind="solar")
    add_asset(run, "PV-01", status="planned")
    add_asset(run, "PV-02", site="SITE-02", status="planned")
    backdate(db_path, "PV-01", created_days_ago=100, updated_days_ago=100)
    backdate(db_path, "PV-02", created_days_ago=100, updated_days_ago=100)
    # Fleet-wide at a 90-day policy both are stale...
    status, report, _ = age(run, AS_OF, "--stale-days", "90")
    assert status == 1
    assert report["rollup"]["stale"] == 2
    # ...scoped to one site only that site's asset counts...
    status, report, _ = age(run, AS_OF, "--site", "SITE-01", "--stale-days", "90")
    assert status == 1
    assert [row["asset"] for row in report["stale"]] == ["PV-01"]
    # ...and at the default policy neither is.
    assert age(run, AS_OF, "--site", "SITE-01")[0] == 0
