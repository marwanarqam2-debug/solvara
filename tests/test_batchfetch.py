"""Batched child fetching: grouped, latest and totals over a real store.

Report code depends on three promises here: row order inside a
group is the query's order, parents with no children are absent
(not zero-filled), and id lists larger than one chunk still return
every parent exactly once.
"""

from __future__ import annotations

from pathlib import Path

from solvara import batchfetch
from solvara.store import Store
from tests.conftest import Runner, ok

SELECT = "SELECT site_id, code, rated_power_w FROM assets"


def _seed_two_sites(run: Runner) -> None:
    ok(run, "site add SITE-01 --name North --kind hybrid --grid-limit-kw 1000")
    ok(run, "site add SITE-02 --name South --kind solar --grid-limit-kw 500")
    ok(run, "site add SITE-03 --name Empty --kind solar --grid-limit-kw 100")
    ok(run, "asset add PV-02 --site SITE-01 --kind solar_array --name B --rated-kw 200")
    ok(run, "asset add PV-01 --site SITE-01 --kind solar_array --name A --rated-kw 500")
    ok(run, "asset add PV-03 --site SITE-02 --kind solar_array --name C --rated-kw 100")
    ok(run, "asset status PV-01 installed")
    ok(run, "asset status PV-01 operating")


def _site_ids(store: Store) -> dict[str, int]:
    return {
        str(row["code"]): int(row["id"]) for row in store.fetch_all("SELECT id, code FROM sites")
    }


def test_grouped_orders_rows_and_omits_childless_parents(run: Runner, db_path: Path) -> None:
    _seed_two_sites(run)
    with Store(db_path) as store:
        ids = _site_ids(store)
        groups = batchfetch.grouped(
            store,
            SELECT,
            "assets.site_id",
            [ids["SITE-01"], ids["SITE-02"], ids["SITE-03"]],
            key="site_id",
            tail=" ORDER BY site_id, code",
        )
    assert [row["code"] for row in groups[ids["SITE-01"]]] == ["PV-01", "PV-02"]
    assert [row["code"] for row in groups[ids["SITE-02"]]] == ["PV-03"]
    assert ids["SITE-03"] not in groups


def test_grouped_tail_params_filter_and_duplicate_ids_collapse(run: Runner, db_path: Path) -> None:
    _seed_two_sites(run)
    with Store(db_path) as store:
        site_id = _site_ids(store)["SITE-01"]
        groups = batchfetch.grouped(
            store,
            SELECT,
            "assets.site_id",
            [site_id, site_id, site_id],
            key="site_id",
            tail=" AND status = ? ORDER BY code",
            params=("operating",),
        )
    # The duplicated parent id is queried once, so PV-01 appears
    # once even though it was asked for three times.
    assert [row["code"] for row in groups[site_id]] == ["PV-01"]


def test_latest_keeps_first_row_per_parent_under_tail_order(run: Runner, db_path: Path) -> None:
    _seed_two_sites(run)
    with Store(db_path) as store:
        ids = _site_ids(store)
        latest = batchfetch.latest(
            store,
            SELECT,
            "assets.site_id",
            list(ids.values()),
            key="site_id",
            tail=" ORDER BY site_id, rated_power_w DESC, code",
        )
    assert latest[ids["SITE-01"]]["code"] == "PV-01"  # 500 kW beats 200 kW
    assert latest[ids["SITE-02"]]["code"] == "PV-03"
    assert ids["SITE-03"] not in latest


def test_totals_aggregate_per_parent(run: Runner, db_path: Path) -> None:
    _seed_two_sites(run)
    with Store(db_path) as store:
        ids = _site_ids(store)
        totals = batchfetch.totals(
            store,
            "SELECT site_id, COUNT(*) AS n, SUM(rated_power_w) AS watts FROM assets",
            "assets.site_id",
            list(ids.values()),
            key="site_id",
            tail=" GROUP BY site_id",
        )
    assert (totals[ids["SITE-01"]]["n"], totals[ids["SITE-01"]]["watts"]) == (
        2,
        700_000,
    )
    assert (totals[ids["SITE-02"]]["n"], totals[ids["SITE-02"]]["watts"]) == (
        1,
        100_000,
    )
    assert ids["SITE-03"] not in totals


def test_empty_and_oversized_id_lists(run: Runner, db_path: Path) -> None:
    _seed_two_sites(run)
    with Store(db_path) as store:
        ids = _site_ids(store)
        assert batchfetch.grouped(store, SELECT, "assets.site_id", [], key="site_id") == {}
        # Past the 400-id chunk boundary every parent still comes
        # back once, and unknown ids stay absent.
        many = [ids["SITE-01"], *range(10_000, 10_450), ids["SITE-02"]]
        groups = batchfetch.grouped(
            store, SELECT, "assets.site_id", many, key="site_id", tail=" ORDER BY code"
        )
    assert sorted(groups) == sorted([ids["SITE-01"], ids["SITE-02"]])
    assert len(groups[ids["SITE-01"]]) == 2
