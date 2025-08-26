"""Fleet-scale listing, search and capacity aggregation.

A real operator fleet is dozens of sites with a dozen assets each,
not the single seeded site of the register tests. These suites seed
that shape through the domain layer (one transaction per row, the
same writes the CLI performs) and then prove the read paths an
operator actually runs -- site list with search and kind filters,
per-site asset list, capacity roll-up, status counts and the audit
tail -- stay exact and fast at that size. Timing bounds are
generous regression guards, not benchmarks.
"""

from __future__ import annotations

import time
from pathlib import Path

from solvara import assets, sites
from solvara.store import Store
from tests.conftest import Runner, ok

SITE_COUNT = 60
ASSETS_PER_SITE = 12
RATED_W = 250_000


def seed_fleet(db_path: Path) -> float:
    """60 solar sites x 12 arrays each; returns seeding seconds."""
    started = time.perf_counter()
    with Store(db_path) as store:
        store.migrate()
        for index in range(SITE_COUNT):
            code = f"FLEET-{index:03d}"
            sites.add_site(
                store,
                "ops.lead",
                code=code,
                name=f"Fleet Site {index:03d}",
                kind="solar",
                grid_limit_w=ASSETS_PER_SITE * RATED_W,
            )
            for slot in range(ASSETS_PER_SITE):
                assets.add_asset(
                    store,
                    "ops.lead",
                    code=f"PV-{index:03d}-{slot:02d}",
                    site_code=code,
                    kind="solar_array",
                    name=f"Array {slot:02d}",
                    rated_power_w=RATED_W,
                )
    return time.perf_counter() - started


def timed(run: Runner, text: str) -> tuple[dict, float]:  # type: ignore[type-arg]
    started = time.perf_counter()
    payload = ok(run, text)
    return payload, time.perf_counter() - started


def test_fleet_seed_and_site_listing(run: Runner, db_path: Path) -> None:
    assert seed_fleet(db_path) < 30.0
    payload, elapsed = timed(run, "site list")
    assert elapsed < 10.0
    assert payload["count"] == SITE_COUNT
    codes = [site["code"] for site in payload["sites"]]
    assert codes == sorted(codes)
    assert codes[0] == "FLEET-000" and codes[-1] == f"FLEET-{SITE_COUNT - 1:03d}"
    # Kind and status filters partition the fleet exactly.
    solar, _ = timed(run, "site list --kind solar")
    assert solar["count"] == SITE_COUNT
    wind, _ = timed(run, "site list --kind wind")
    assert wind["count"] == 0 and wind["sites"] == []
    planned, _ = timed(run, "site list --status planned")
    assert planned["count"] == SITE_COUNT
    operating, _ = timed(run, "site list --status operating")
    assert operating["count"] == 0


def test_fleet_search_narrows_by_code_and_name(run: Runner, db_path: Path) -> None:
    seed_fleet(db_path)
    # Code prefix search hits exactly the sites whose code carries it.
    payload, elapsed = timed(run, "site list --search FLEET-05")
    assert elapsed < 10.0
    assert [site["code"] for site in payload["sites"]] == [
        f"FLEET-05{digit}" for digit in range(10)
    ]
    # Name search is a substring match over the display name.
    status, payload, _ = run("site", "list", "--search", "Site 007")
    assert status == 0
    assert [site["code"] for site in payload["sites"]] == ["FLEET-007"]
    payload, _ = timed(run, "site list --search no-such-place")
    assert payload["count"] == 0


def test_fleet_asset_listing_and_capacity_rollup(run: Runner, db_path: Path) -> None:
    seed_fleet(db_path)
    payload, elapsed = timed(run, "asset list --site FLEET-042")
    assert elapsed < 10.0
    assert payload["count"] == ASSETS_PER_SITE
    assert {asset["site"] for asset in payload["assets"]} == {"FLEET-042"}
    assert sum(asset["rated_power_w"] for asset in payload["assets"]) == (
        ASSETS_PER_SITE * RATED_W
    )
    # Capacity roll-up agrees with the listing, row for row.
    capacity, elapsed = timed(run, "site capacity FLEET-042")
    assert elapsed < 10.0
    report = capacity["capacity"]
    assert report["grid_limit_w"] == ASSETS_PER_SITE * RATED_W
    assert report["operating_rated_w"] == 0  # nothing operating yet
    assert report["over_grid_limit"] is False
    assert report["breakdown"] == [
        {
            "kind": "solar_array",
            "status": "planned",
            "assets": ASSETS_PER_SITE,
            "rated_w": ASSETS_PER_SITE * RATED_W,
            "capacity_wh": 0,
        }
    ]
    # Bringing every array operating fills the grid limit exactly,
    # which is at the limit, not over it.
    for slot in range(ASSETS_PER_SITE):
        code = f"PV-042-{slot:02d}"
        ok(run, f"asset status {code} installed")
        ok(run, f"asset status {code} operating")
    report = ok(run, "site capacity FLEET-042")["capacity"]
    assert report["operating_rated_w"] == ASSETS_PER_SITE * RATED_W
    assert report["installed_rated_w"] == ASSETS_PER_SITE * RATED_W
    assert report["over_grid_limit"] is False


def test_fleet_status_counts_and_audit_tail(run: Runner, db_path: Path) -> None:
    seed_fleet(db_path)
    payload, elapsed = timed(run, "status")
    assert elapsed < 10.0
    counts = payload["counts"]
    assert counts["sites"] == SITE_COUNT
    assert counts["assets"] == SITE_COUNT * ASSETS_PER_SITE
    # One audit row per seeded mutation, no more, no fewer.
    assert counts["audit_log"] == SITE_COUNT * (1 + ASSETS_PER_SITE)
    # The audit tail is the most recent entries, oldest first, even
    # when the log is far longer than the limit.
    audit, elapsed = timed(run, "audit --limit 5")
    assert elapsed < 10.0
    assert audit["count"] == 5
    ids = [entry["id"] for entry in audit["audit"]]
    assert ids == sorted(ids)
    assert audit["audit"][-1]["entity_code"] == f"PV-{SITE_COUNT - 1:03d}-11"
    by_site, _ = timed(run, "audit --code FLEET-000")
    assert [entry["entity_code"] for entry in by_site["audit"]] == ["FLEET-000"]
    everything, _ = timed(run, f"audit --limit {SITE_COUNT * 20}")
    assert everything["count"] == SITE_COUNT * (1 + ASSETS_PER_SITE)
