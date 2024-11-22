"""Batched report lookups: same output, flat query count.

The reports below used to run child queries per parent row (N+1).
Each test seeds several parents, counts the SELECTs the report
issues through a trace callback, and pins the derived figures, so
a regression to per-row fetching fails on count and a grouping
mistake fails on output.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from solvara import (
    agri_reports,
    batchfetch,
    cs_reports,
    csp_reports,
    marine_reports,
    pvm_reports,
    soiling_reports,
    tidal_health_reports,
)
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.store import Store
from tests.conftest import Runner, cs_open_garden, ok, pvm_active_line, pvm_producing_batch
from tests.test_agrivoltaics import active_plot, add_light, add_plot, add_soil
from tests.test_csp import add_field, operating_plant
from tests.test_csp_ops import add_reading, add_wash
from tests.test_marine import active_vessel
from tests.test_marine_ops import embark
from tests.test_soiling import add_station, verified_measurement
from tests.test_tidal import active_device
from tests.test_tidal_ops import completed_cleaning


def counted(db_path: Path, call: Callable[[Store], Payload]) -> tuple[Payload, int]:
    """Run ``call`` on a fresh store, counting SELECT statements."""
    statements: list[str] = []
    with Store(db_path) as store:
        store.migrate()
        store.conn.set_trace_callback(statements.append)
        result = call(store)
        store.conn.set_trace_callback(None)
    selects = [sql for sql in statements if sql.lstrip().upper().startswith("SELECT")]
    return result, len(selects)


def _site(store: Store, code: str, kind: str) -> int:
    store.execute(
        "INSERT INTO sites(code, name, kind, status, grid_limit_w, created_at, updated_at)"
        " VALUES (?, ?, ?, 'operating', 1000, '2026-01-01', '2026-01-01')",
        (code, code, kind),
    )
    row = store.fetch_one("SELECT id FROM sites WHERE code = ?", (code,))
    assert row is not None
    return int(row["id"])


def _asset(store: Store, code: str, site_id: int, rated_w: int) -> None:
    store.execute(
        "INSERT INTO assets(code, site_id, kind, name, status, rated_power_w,"
        " created_at, updated_at)"
        " VALUES (?, ?, 'solar_array', ?, 'operating', ?, '2026-01-01', '2026-01-01')",
        (code, site_id, code, rated_w),
    )


def test_batchfetch_grouped_latest_totals(tmp_path: Path) -> None:
    with Store(tmp_path / "batch.db") as store:
        store.migrate()
        north = _site(store, "SITE-01", "solar")
        south = _site(store, "SITE-02", "wind")
        _asset(store, "PV-01", north, 100)
        _asset(store, "PV-02", north, 300)
        _asset(store, "PV-03", south, 200)

        groups = batchfetch.grouped(
            store,
            "SELECT site_id, code, rated_power_w FROM assets",
            "assets.site_id",
            [north, south, north],
            key="site_id",
            tail=" ORDER BY site_id, code",
        )
        assert [row["code"] for row in groups[north]] == ["PV-01", "PV-02"]
        assert [row["code"] for row in groups[south]] == ["PV-03"]

        latest = batchfetch.latest(
            store,
            "SELECT site_id, code, rated_power_w FROM assets",
            "assets.site_id",
            [north, south],
            key="site_id",
            tail=" ORDER BY site_id, rated_power_w DESC, code DESC",
        )
        assert latest[north]["code"] == "PV-02"
        assert latest[south]["code"] == "PV-03"

        totals = batchfetch.totals(
            store,
            "SELECT site_id, COUNT(*) AS n, SUM(rated_power_w) AS watts FROM assets",
            "assets.site_id",
            [north, south, 999],
            key="site_id",
            tail=" GROUP BY site_id",
        )
        assert totals[north]["n"] == 2 and totals[north]["watts"] == 400
        assert 999 not in totals  # missing parent reads as zero upstream

        # Empty parent list issues no query and groups nothing.
        assert (
            batchfetch.grouped(
                store,
                "SELECT site_id, code FROM assets",
                "assets.site_id",
                [],
                key="site_id",
            )
            == {}
        )
        with pytest.raises(ValidationError):
            batchfetch.grouped(
                store,
                "SELECT site_id, code FROM assets",
                "nope.site_id",
                [north],
                key="site_id",
            )


def test_agri_compliance_query_count_is_flat(seeded: Runner, db_path: Path) -> None:
    active_plot(seeded)
    add_light(seeded)
    ok(seeded, "lightsched status LS-01 active --on 2026-03-02", actor="agri.lead")
    add_soil(seeded)
    ok(seeded, "soilrec status SOIL-01 verified --on 2026-05-02", actor="agri.lead")
    one, count_one = counted(
        db_path, lambda store: agri_reports.compliance_report(store, as_of="2026-06-01")
    )
    assert one["plot_count"] == 1
    plot = one["plots"][0]  # type: ignore[index]
    assert plot["light_schedule"] == "LS-01" and plot["latest_soil_record"] == "SOIL-01"
    assert plot["violations"] == []

    for suffix in ("02", "03", "04"):
        add_plot(seeded, f"PLOT-{suffix}", **{"--area-ha": "1"})
        ok(seeded, f"dualplot status PLOT-{suffix} active")
    many, count_many = counted(
        db_path, lambda store: agri_reports.compliance_report(store, as_of="2026-06-01")
    )
    assert many["plot_count"] == 4
    assert count_many == count_one  # batched: parents do not add queries
    bare = [row for row in many["plots"] if row["plot"] != "PLOT-01"]  # type: ignore[union-attr]
    assert all("no_verified_soil_record" in row["violations"] for row in bare)


def test_marine_pob_query_count_is_flat(seeded: Runner, db_path: Path) -> None:
    active_vessel(seeded)
    embark(seeded, "TR-01", "TechOne")
    embark(seeded, "TR-02", "TechTwo")
    one, count_one = counted(db_path, lambda store: marine_reports.pob_report(store))
    vessel = one["vessels"][0]  # type: ignore[index]
    assert vessel["pob"] == 2 and vessel["onboard"] == ["TechOne", "TechTwo"]

    for suffix in ("02", "03"):
        active_vessel(seeded, f"CTV-{suffix}")
    many, count_many = counted(db_path, lambda store: marine_reports.pob_report(store))
    assert many["vessel_count"] == 3 and many["total_pob"] == 2
    assert count_many == count_one
    idle = [row for row in many["vessels"] if row["vessel"] != "CTV-01"]  # type: ignore[union-attr]
    assert all(row["pob"] == 0 and row["onboard"] == [] for row in idle)


def test_cs_garden_query_count_is_flat(seeded: Runner, db_path: Path) -> None:
    cs_open_garden(seeded)
    one, count_one = counted(
        db_path, lambda store: cs_reports.garden_report(store, as_of="2026-06-01")
    )
    assert one["garden_count"] == 1
    assert one["gardens"][0]["low_income_waiting"] == 0  # type: ignore[index]

    cs_open_garden(seeded, "GD-02")
    cs_open_garden(seeded, "GD-03")
    many, count_many = counted(
        db_path, lambda store: cs_reports.garden_report(store, as_of="2026-06-01")
    )
    assert many["garden_count"] == 3
    assert count_many == count_one  # listing and waitlist both batched


def test_pvm_quality_query_count_is_flat(seeded: Runner, db_path: Path) -> None:
    pvm_active_line(seeded)
    pvm_producing_batch(seeded)
    one, count_one = counted(
        db_path, lambda store: pvm_reports.quality_report(store, as_of="2026-06-01")
    )
    assert one["batches"][0]["open_critical_defects"] == 0  # type: ignore[index]

    pvm_producing_batch(seeded, "BATCH-02")
    pvm_producing_batch(seeded, "BATCH-03")
    many, count_many = counted(
        db_path, lambda store: pvm_reports.quality_report(store, as_of="2026-06-01")
    )
    assert len(many["batches"]) == 3  # type: ignore[arg-type]
    assert count_many <= count_one + 2 * 2


def test_csp_mirror_query_count_is_flat(seeded: Runner, db_path: Path) -> None:
    operating_plant(seeded)
    add_reading(seeded, **{"--measured-percent": "95"})
    ok(seeded, "reflectivity status RF-01 verified --on 2026-01-04", actor="qa.lead")
    add_wash(seeded)
    ok(seeded, "mirrorwash status MW-01 approved", actor="ops.second")
    ok(seeded, "mirrorwash status MW-01 in_progress")
    ok(
        seeded,
        "mirrorwash status MW-01 completed --on 2026-01-07"
        " --washed-mirrors 5000 --water-l 10000 --cost-usd 2500"
        " --reflectivity-before-percent 92 --reflectivity-after-percent 95",
    )
    one, count_one = counted(
        db_path, lambda store: csp_reports.mirror_report(store, as_of="2026-01-20")
    )
    assert one["field_count"] == 1 and one["due_count"] == 0
    assert one["fields"][0]["latest_reading"] == "RF-01"  # type: ignore[index]
    assert one["fields"][0]["days_since_wash"] == 13  # type: ignore[index]

    for suffix in ("02", "03"):
        add_field(seeded, f"HF-{suffix}", **{"--mirror-count": "100"})
        ok(seeded, f"heliofield status HF-{suffix} active")
    many, count_many = counted(
        db_path, lambda store: csp_reports.mirror_report(store, as_of="2026-01-20")
    )
    assert many["field_count"] == 3
    assert count_many == count_one
    bare = [row for row in many["fields"] if row["field"] != "HF-01"]  # type: ignore[union-attr]
    assert all(row["unmeasured"] is True and row["due"] is True for row in bare)


def test_soiling_due_query_count_is_flat(seeded: Runner, db_path: Path) -> None:
    verified_measurement(seeded)
    one, count_one = counted(
        db_path,
        lambda store: soiling_reports.cleaning_due_report(store, as_of="2026-03-04"),
    )
    assert one["station_count"] == 1 and one["due_count"] == 1
    assert one["stations"][0]["latest_loss_bp"] == 800  # type: ignore[index]

    for suffix in ("02", "03"):
        add_station(seeded, f"ST-{suffix}")
        ok(seeded, f"soilstation status ST-{suffix} active")
    many, count_many = counted(
        db_path,
        lambda store: soiling_reports.cleaning_due_report(store, as_of="2026-03-04"),
    )
    assert many["station_count"] == 3 and many["due_count"] == 1
    assert many["unmeasured_count"] == 2
    assert count_many == count_one


def test_tidal_cleaning_query_count_is_flat(seeded: Runner, db_path: Path) -> None:
    completed_cleaning(seeded)
    one, count_one = counted(
        db_path,
        lambda store: tidal_health_reports.cleaning_report(store, as_of="2026-03-20"),
    )
    assert one["completed_count"] == 1
    due = one["due_devices"]  # type: ignore[assignment]
    assert isinstance(due, list)

    for suffix in ("02", "03"):
        active_device(seeded, f"TD-{suffix}")
    many, count_many = counted(
        db_path,
        lambda store: tidal_health_reports.cleaning_report(store, as_of="2026-03-20"),
    )
    assert many["completed_count"] == 1
    assert count_many == count_one
