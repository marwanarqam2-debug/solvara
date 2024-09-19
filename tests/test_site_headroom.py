"""Site grid headroom report: limit vs operating rated capacity.

Everything is seeded through the CLI entry point (site/asset
lifecycle transitions), so statuses always arrive via the real
state machines. The report deepens ``site capacity`` fleet-wide:
headroom kW/bp, the planned pipeline behind each site, over/near
limit classification against ``--warn-bp``, and a fleet rollup
whose net headroom never hides a gross excess.
"""

from __future__ import annotations

import pytest

from solvara.cli import main
from solvara.cli_mutating import MUTATING
from tests.conftest import Runner

_PATHS = {
    "planned": (),
    "installed": ("installed",),
    "operating": ("installed", "operating"),
    "maintenance": ("installed", "maintenance"),
    "faulted": ("installed", "operating", "faulted"),
    "curtailed": ("installed", "operating", "curtailed"),
    "decommissioned": ("decommissioned",),
}


def headroom(run: Runner, *extra: str) -> tuple[int, dict, str]:  # type: ignore[type-arg]
    status, payload, text = run("site", "headroom", *extra)
    report = payload["headroom"] if isinstance(payload, dict) and "headroom" in payload else {}
    return status, report, text


def entry(report: dict, code: str) -> dict:  # type: ignore[type-arg]
    return next(row for row in report["sites"] if row["site"] == code)


def add_site(run: Runner, code: str, limit_kw: str = "1000", kind: str = "hybrid") -> None:
    status, payload, _ = run(
        "site",
        "add",
        code,
        "--name",
        f"{code} name",
        "--kind",
        kind,
        "--grid-limit-kw",
        limit_kw,
    )
    assert status == 0, payload


def add_asset(
    run: Runner,
    code: str,
    site: str,
    kw: str,
    *,
    kind: str = "solar_array",
    status: str = "operating",
    capacity_kwh: str | None = None,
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
        kw,
    ]
    if capacity_kwh is not None:
        argv += ["--capacity-kwh", capacity_kwh]
    added = run(*argv)
    assert added[0] == 0, added
    for step in _PATHS[status]:
        moved = run("asset", "status", code, step)
        assert moved[0] == 0, moved


def site_status(run: Runner, code: str, *steps: str) -> None:
    for step in steps:
        moved = run("site", "status", code, step)
        assert moved[0] == 0, moved


# -- empty and seeded baselines -------------------------------------------


def test_empty_fleet_is_a_clean_zero_report(run: Runner) -> None:
    status, report, _ = headroom(run)
    assert status == 0
    assert report["site"] is None
    assert report["warn_bp"] == 1000
    assert report["warn_percent"] == "10.00%"
    assert report["sites"] == []
    assert report["over_limit_sites"] == []
    assert report["near_limit_sites"] == []
    assert report["attention_sites"] == []
    assert report["no_grid_limit_sites"] == []
    assert report["pipeline_exceed_sites"] == []
    assert report["attention_required"] is False
    rollup = report["rollup"]
    assert rollup["sites"] == 0
    assert rollup["limited_sites"] == 0
    assert rollup["grid_limit_w"] == 0
    assert rollup["operating_rated_w"] == 0
    assert rollup["pipeline_rated_w"] == 0
    assert rollup["headroom_w"] is None
    assert rollup["headroom_kw"] is None
    assert rollup["headroom_bp"] is None
    assert rollup["utilisation_bp"] is None
    assert rollup["gross_excess_w"] == 0
    assert rollup["gross_positive_headroom_w"] == 0
    assert rollup["mean_headroom_bp"] is None
    assert rollup["median_headroom_bp"] is None
    assert rollup["min_headroom_bp"] is None
    assert rollup["max_headroom_bp"] is None
    assert rollup["tightest_site"] is None
    assert rollup["loosest_site"] is None
    assert set(rollup["bands"].values()) == {0}
    assert set(report["by_site_status"]) == {
        "planned",
        "commissioning",
        "operating",
        "suspended",
        "decommissioned",
    }
    assert set(report["by_site_kind"]) == {"solar", "wind", "hybrid", "storage"}
    assert all(group["sites"] == 0 for group in report["by_site_status"].values())
    assert all(group["sites"] == 0 for group in report["by_site_kind"].values())


def test_rules_document_the_definitions(run: Runner) -> None:
    _, report, _ = headroom(run)
    rules = report["rules"]
    assert "static" in rules["limit"]
    assert "operating" in rules["operating"]
    assert "planned" in rules["pipeline"]
    assert "warn_bp" in rules["fails_on"]
    assert "does not fail" in rules["pipeline_exceed"]


def test_seeded_site_headroom(seeded: Runner) -> None:
    # SITE-01: 1000 kW limit, PV-01 500 kW + BAT-01 250 kW operating.
    status, report, _ = headroom(seeded)
    assert status == 0
    row = entry(report, "SITE-01")
    assert row["name"] == "NorthField"
    assert row["kind"] == "hybrid"
    assert row["status"] == "operating"
    assert row["grid_limit_w"] == 1_000_000
    assert row["grid_limit_kw"] == "1000.000"
    assert row["operating_rated_w"] == 750_000
    assert row["operating_rated_kw"] == "750.000"
    assert row["installed_rated_w"] == 750_000
    assert row["planned_rated_w"] == 0
    assert row["pipeline_rated_w"] == 0
    assert row["projected_rated_w"] == 750_000
    assert row["headroom_w"] == 250_000
    assert row["headroom_kw"] == "250.000"
    assert row["headroom_bp"] == 2500
    assert row["headroom_percent"] == "25.00%"
    assert row["utilisation_bp"] == 7500
    assert row["excess_w"] == 0
    assert row["state"] == "ok"
    assert row["band"] == "2500_5000"
    assert row["over_limit"] is False
    assert row["near_limit"] is False
    assert row["below_warn_headroom"] is False
    assert row["no_grid_limit"] is False
    assert row["pipeline_would_exceed"] is False
    assert row["assets"] == 2
    assert row["operating_assets"] == 2
    assert row["planned_assets"] == 0
    assert row["pipeline_assets"] == 0
    assert row["operating_capacity_wh"] == 1_000_000
    assert row["planned_capacity_wh"] == 0
    assert row["flags"] == []
    assert row["attention_required"] is False
    assert row["by_asset_kind"]["solar_array"]["operating_w"] == 500_000
    assert row["by_asset_kind"]["battery"]["operating_w"] == 250_000
    assert row["by_asset_kind"]["wind_turbine"]["assets"] == 0
    assert row["by_asset_status"]["operating"] == {
        "assets": 2,
        "rated_w": 750_000,
        "capacity_wh": 1_000_000,
    }
    rollup = report["rollup"]
    assert rollup["sites"] == 1
    assert rollup["headroom_w"] == 250_000
    assert rollup["headroom_bp"] == 2500
    assert rollup["tightest_site"] == {
        "site": "SITE-01",
        "headroom_bp": 2500,
        "headroom_w": 250_000,
    }
    assert rollup["loosest_site"] == rollup["tightest_site"]
    assert report["attention_required"] is False


def test_agrees_with_site_capacity_on_a_mixed_site(run: Runner) -> None:
    add_site(run, "MIX-01", "800")
    add_asset(run, "PV-OP", "MIX-01", "300", status="operating")
    add_asset(run, "PV-IN", "MIX-01", "100", status="installed")
    add_asset(run, "PV-PL", "MIX-01", "200", status="planned")
    add_asset(run, "PV-DE", "MIX-01", "50", status="decommissioned")
    cap_status, cap_payload, _ = run("site", "capacity", "MIX-01")
    assert cap_status == 0
    capacity = cap_payload["capacity"]  # type: ignore[index]
    _, report, _ = headroom(run, "--site", "MIX-01")
    row = entry(report, "MIX-01")
    assert row["grid_limit_w"] == capacity["grid_limit_w"]
    assert row["operating_rated_w"] == capacity["operating_rated_w"]
    assert row["installed_rated_w"] == capacity["installed_rated_w"]
    assert row["over_limit"] == capacity["over_grid_limit"]
    assert row["status"] == capacity["status"]


def test_assetless_site_has_full_headroom(run: Runner) -> None:
    add_site(run, "EMPTY-01", "400", kind="solar")
    status, report, _ = headroom(run)
    assert status == 0
    row = entry(report, "EMPTY-01")
    assert row["operating_rated_w"] == 0
    assert row["headroom_w"] == 400_000
    assert row["headroom_bp"] == 10_000
    assert row["utilisation_bp"] == 0
    assert row["state"] == "ok"
    assert row["band"] == "5000_plus"
    assert row["flags"] == ["no_operating_assets"]
    assert row["assets"] == 0


# -- over / near classification and the warn band --------------------------


def test_over_limit_fails_with_excess(run: Runner) -> None:
    add_site(run, "OVER-01", "500")
    add_asset(run, "PV-01", "OVER-01", "600")
    status, report, _ = headroom(run)
    assert status == 1
    row = entry(report, "OVER-01")
    assert row["headroom_w"] == -100_000
    assert row["headroom_kw"] == "-100.000"
    assert row["headroom_bp"] == -2000
    assert row["headroom_percent"] == "-20.00%"
    assert row["utilisation_bp"] == 12_000
    assert row["excess_w"] == 100_000
    assert row["state"] == "over_limit"
    assert row["band"] == "over_limit"
    assert row["over_limit"] is True
    assert row["near_limit"] is False
    assert row["below_warn_headroom"] is True
    assert "over_limit" in row["flags"]
    assert row["attention_required"] is True
    assert report["over_limit_sites"] == ["OVER-01"]
    assert report["near_limit_sites"] == []
    assert report["attention_sites"] == ["OVER-01"]
    assert report["attention_required"] is True
    assert report["rollup"]["gross_excess_w"] == 100_000
    assert report["rollup"]["gross_positive_headroom_w"] == 0
    assert report["rollup"]["headroom_w"] == -100_000


def test_near_limit_fails_by_default(run: Runner) -> None:
    add_site(run, "NEAR-01", "1000")
    add_asset(run, "PV-01", "NEAR-01", "950")
    status, report, _ = headroom(run)
    assert status == 1
    row = entry(report, "NEAR-01")
    assert row["headroom_w"] == 50_000
    assert row["headroom_bp"] == 500
    assert row["state"] == "near_limit"
    assert row["band"] == "0_1000"
    assert row["near_limit"] is True
    assert row["over_limit"] is False
    assert row["excess_w"] == 0
    assert report["near_limit_sites"] == ["NEAR-01"]
    assert report["rollup"]["near_limit_sites"] == 1


def test_exactly_at_warn_band_passes(run: Runner) -> None:
    add_site(run, "EDGE-01", "1000")
    add_asset(run, "PV-01", "EDGE-01", "900")  # headroom exactly 1000 bp
    status, report, _ = headroom(run)
    assert status == 0
    row = entry(report, "EDGE-01")
    assert row["headroom_bp"] == 1000
    assert row["state"] == "ok"
    assert row["band"] == "1000_2500"
    assert row["below_warn_headroom"] is False
    # One bp more of warn band and the same site fails.
    status, report, _ = headroom(run, "--warn-bp", "1001")
    assert status == 1
    assert entry(report, "EDGE-01")["state"] == "near_limit"
    assert report["warn_bp"] == 1001
    # One bp less and it is comfortably inside.
    status, _, _ = headroom(run, "--warn-bp", "999")
    assert status == 0


def test_exactly_at_limit_fails_positive_warn_only(run: Runner) -> None:
    add_site(run, "FULL-01", "1000")
    add_asset(run, "PV-01", "FULL-01", "1000")
    status, report, _ = headroom(run)
    assert status == 1
    row = entry(report, "FULL-01")
    assert row["headroom_w"] == 0
    assert row["headroom_bp"] == 0
    assert row["utilisation_bp"] == 10_000
    assert row["over_limit"] is False
    assert row["near_limit"] is True
    assert row["excess_w"] == 0
    status, report, _ = headroom(run, "--warn-bp", "0")
    assert status == 0
    assert entry(report, "FULL-01")["state"] == "ok"
    assert report["warn_percent"] == "0.00%"


def test_warn_bp_zero_still_fails_over_limit(run: Runner) -> None:
    add_site(run, "OVER-01", "500")
    add_asset(run, "PV-01", "OVER-01", "501")
    status, report, _ = headroom(run, "--warn-bp", "0")
    assert status == 1
    assert entry(report, "OVER-01")["headroom_bp"] == -20
    assert report["attention_required"] is True


def test_warn_bp_full_band(run: Runner) -> None:
    add_site(run, "EMPTY-01", "1000")
    add_site(run, "TINY-01", "1000")
    add_asset(run, "PV-01", "TINY-01", "1")
    # An asset-less site has exactly 10000 bp and passes even a
    # full warn band; 1 kW operating leaves 9990 bp and fails it.
    status, report, _ = headroom(run, "--warn-bp", "10000")
    assert status == 1
    assert entry(report, "EMPTY-01")["state"] == "ok"
    assert entry(report, "TINY-01")["headroom_bp"] == 9990
    assert entry(report, "TINY-01")["state"] == "near_limit"
    assert report["warn_percent"] == "100.00%"


@pytest.mark.parametrize("warn", ["10001", "-1", "99999"])
def test_warn_bp_out_of_range_is_a_validation_error(run: Runner, warn: str) -> None:
    status, payload, _ = run("site", "headroom", "--warn-bp", warn)
    assert status == 2
    assert payload["error"] == "bad_threshold"  # type: ignore[index]


def test_warn_bp_non_integer_is_an_argparse_error(run: Runner) -> None:
    with pytest.raises(SystemExit):
        run("site", "headroom", "--warn-bp", "soon")


def test_custom_warn_bp_rescues_a_near_site(run: Runner) -> None:
    add_site(run, "NEAR-01", "1000")
    add_asset(run, "PV-01", "NEAR-01", "950")  # 500 bp headroom
    status, report, _ = headroom(run, "--warn-bp", "500")
    assert status == 0
    assert entry(report, "NEAR-01")["state"] == "ok"
    assert report["warn_percent"] == "5.00%"
    status, _, _ = headroom(run, "--warn-bp", "501")
    assert status == 1


# -- zero limit -------------------------------------------------------------


def test_zero_limit_means_no_recorded_limit(run: Runner) -> None:
    add_site(run, "NOLIM-01", "0", kind="wind")
    add_asset(run, "WT-01", "NOLIM-01", "500", kind="wind_turbine")
    status, report, _ = headroom(run)
    assert status == 0
    row = entry(report, "NOLIM-01")
    assert row["grid_limit_w"] == 0
    assert row["operating_rated_w"] == 500_000
    assert row["headroom_w"] is None
    assert row["headroom_kw"] is None
    assert row["headroom_bp"] is None
    assert row["headroom_percent"] == "n/a"
    assert row["utilisation_bp"] is None
    assert row["pipeline_headroom_w"] is None
    assert row["pipeline_headroom_bp"] is None
    assert row["projected_utilisation_bp"] is None
    assert row["state"] == "no_grid_limit"
    assert row["band"] == "no_grid_limit"
    assert row["no_grid_limit"] is True
    assert row["over_limit"] is False
    assert row["below_warn_headroom"] is False
    assert "no_grid_limit" in row["flags"]
    assert row["attention_required"] is False
    assert report["no_grid_limit_sites"] == ["NOLIM-01"]
    rollup = report["rollup"]
    assert rollup["limited_sites"] == 0
    assert rollup["no_grid_limit_sites"] == 1
    assert rollup["headroom_w"] is None
    assert rollup["operating_rated_w"] == 500_000
    assert rollup["limited_operating_rated_w"] == 0
    assert rollup["tightest_site"] is None
    assert rollup["bands"]["no_grid_limit"] == 1


def test_zero_limit_site_does_not_pollute_fleet_headroom(run: Runner) -> None:
    add_site(run, "LIM-01", "1000")
    add_asset(run, "PV-01", "LIM-01", "800")
    add_site(run, "NOLIM-01", "0", kind="wind")
    add_asset(run, "WT-01", "NOLIM-01", "5000", kind="wind_turbine")
    status, report, _ = headroom(run)
    assert status == 0
    rollup = report["rollup"]
    # Net headroom is the limited site's alone; the 5 MW behind no
    # recorded limit neither manufactures nor erases headroom.
    assert rollup["grid_limit_w"] == 1_000_000
    assert rollup["operating_rated_w"] == 5_800_000
    assert rollup["limited_operating_rated_w"] == 800_000
    assert rollup["headroom_w"] == 200_000
    assert rollup["headroom_bp"] == 2000
    assert rollup["utilisation_bp"] == 8000
    assert rollup["gross_excess_w"] == 0
    assert rollup["gross_positive_headroom_w"] == 200_000
    assert rollup["tightest_site"]["site"] == "LIM-01"


# -- pipeline ---------------------------------------------------------------


def test_planned_pipeline_would_exceed_but_does_not_fail(run: Runner) -> None:
    add_site(run, "PIPE-01", "1000")
    add_asset(run, "PV-OP", "PIPE-01", "800")
    add_asset(run, "PV-PL", "PIPE-01", "300", status="planned")
    status, report, _ = headroom(run)
    assert status == 0
    row = entry(report, "PIPE-01")
    assert row["headroom_bp"] == 2000
    assert row["state"] == "ok"
    assert row["planned_rated_w"] == 300_000
    assert row["planned_rated_kw"] == "300.000"
    assert row["pipeline_rated_w"] == 300_000
    assert row["projected_rated_w"] == 1_100_000
    assert row["projected_rated_kw"] == "1100.000"
    assert row["pipeline_headroom_w"] == -100_000
    assert row["pipeline_headroom_kw"] == "-100.000"
    assert row["pipeline_headroom_bp"] == -1000
    assert row["projected_utilisation_bp"] == 11_000
    assert row["pipeline_would_exceed"] is True
    assert row["pipeline_below_warn"] is True
    assert "pipeline_would_exceed" in row["flags"]
    assert "pipeline_below_warn" not in row["flags"]
    assert row["attention_required"] is False
    assert report["pipeline_exceed_sites"] == ["PIPE-01"]
    assert report["rollup"]["pipeline_exceed_sites"] == 1
    assert report["rollup"]["pipeline_headroom_w"] == -100_000
    assert report["attention_required"] is False


def test_pipeline_counts_every_non_operating_live_status(run: Runner) -> None:
    add_site(run, "PIPE-01", "1000")
    add_asset(run, "A-OP", "PIPE-01", "500", status="operating")
    add_asset(run, "A-IN", "PIPE-01", "100", status="installed")
    add_asset(run, "A-MA", "PIPE-01", "50", status="maintenance")
    add_asset(run, "A-FA", "PIPE-01", "25", status="faulted")
    add_asset(run, "A-CU", "PIPE-01", "25", status="curtailed")
    add_asset(run, "A-PL", "PIPE-01", "100", status="planned")
    add_asset(run, "A-DE", "PIPE-01", "999", status="decommissioned")
    status, report, _ = headroom(run)
    assert status == 0
    row = entry(report, "PIPE-01")
    assert row["operating_rated_w"] == 500_000
    assert row["installed_not_operating_w"] == 200_000
    assert row["installed_rated_w"] == 700_000
    assert row["planned_rated_w"] == 100_000
    assert row["pipeline_rated_w"] == 300_000
    assert row["projected_rated_w"] == 800_000
    assert row["decommissioned_rated_w"] == 999_000
    assert row["total_rated_w"] == 1_799_000
    assert row["assets"] == 7
    assert row["operating_assets"] == 1
    assert row["planned_assets"] == 1
    assert row["pipeline_assets"] == 5
    for asset_status, watts in (
        ("operating", 500_000),
        ("installed", 100_000),
        ("maintenance", 50_000),
        ("faulted", 25_000),
        ("curtailed", 25_000),
        ("planned", 100_000),
        ("decommissioned", 999_000),
    ):
        assert row["by_asset_status"][asset_status]["rated_w"] == watts
        assert row["by_asset_status"][asset_status]["assets"] == 1
    # Decommissioned capacity is history, not pipeline: the
    # projection stays inside the limit despite 999 kW retired.
    assert row["pipeline_would_exceed"] is False
    assert row["pipeline_headroom_w"] == 200_000


def test_pipeline_below_warn_without_exceeding(run: Runner) -> None:
    add_site(run, "PIPE-01", "1000")
    add_asset(run, "PV-OP", "PIPE-01", "800")
    add_asset(run, "PV-PL", "PIPE-01", "150", status="planned")
    status, report, _ = headroom(run)
    assert status == 0
    row = entry(report, "PIPE-01")
    assert row["projected_rated_w"] == 950_000
    assert row["pipeline_headroom_bp"] == 500
    assert row["pipeline_would_exceed"] is False
    assert row["pipeline_below_warn"] is True
    assert "pipeline_below_warn" in row["flags"]
    assert report["pipeline_exceed_sites"] == []


def test_pipeline_exactly_at_limit_does_not_exceed(run: Runner) -> None:
    add_site(run, "PIPE-01", "1000")
    add_asset(run, "PV-OP", "PIPE-01", "800")
    add_asset(run, "PV-PL", "PIPE-01", "200", status="planned")
    status, report, _ = headroom(run)
    assert status == 0
    row = entry(report, "PIPE-01")
    assert row["pipeline_headroom_w"] == 0
    assert row["pipeline_headroom_bp"] == 0
    assert row["pipeline_would_exceed"] is False
    assert row["pipeline_below_warn"] is True


def test_pipeline_by_asset_kind(run: Runner) -> None:
    add_site(run, "PIPE-01", "2000")
    add_asset(run, "PV-OP", "PIPE-01", "400", kind="solar_array")
    add_asset(run, "PV-PL", "PIPE-01", "100", kind="solar_array", status="planned")
    add_asset(run, "WT-OP", "PIPE-01", "300", kind="wind_turbine")
    add_asset(run, "WT-IN", "PIPE-01", "50", kind="wind_turbine", status="installed")
    add_asset(run, "BAT-PL", "PIPE-01", "200", kind="battery", status="planned", capacity_kwh="800")
    add_asset(run, "INV-OP", "PIPE-01", "100", kind="inverter")
    status, report, _ = headroom(run)
    assert status == 0
    row = entry(report, "PIPE-01")
    kinds = row["by_asset_kind"]
    assert kinds["solar_array"] == {
        "assets": 2,
        "rated_w": 500_000,
        "operating_w": 400_000,
        "planned_w": 100_000,
        "pipeline_w": 100_000,
    }
    assert kinds["wind_turbine"]["operating_w"] == 300_000
    assert kinds["wind_turbine"]["planned_w"] == 0
    assert kinds["wind_turbine"]["pipeline_w"] == 50_000
    assert kinds["battery"]["planned_w"] == 200_000
    assert kinds["battery"]["pipeline_w"] == 200_000
    assert kinds["inverter"]["operating_w"] == 100_000
    assert row["operating_rated_w"] == 800_000
    assert row["pipeline_rated_w"] == 350_000
    assert row["planned_capacity_wh"] == 800_000
    assert row["operating_capacity_wh"] == 0


def test_over_limit_site_with_pipeline_still_fails_once(run: Runner) -> None:
    add_site(run, "OVER-01", "500")
    add_asset(run, "PV-OP", "OVER-01", "600")
    add_asset(run, "PV-PL", "OVER-01", "100", status="planned")
    status, report, _ = headroom(run)
    assert status == 1
    row = entry(report, "OVER-01")
    assert row["flags"] == ["over_limit", "pipeline_would_exceed"]
    assert report["attention_sites"] == ["OVER-01"]
    assert report["pipeline_exceed_sites"] == ["OVER-01"]


# -- ordering, rollup, groups -----------------------------------------------


def test_sites_sorted_tightest_first_no_limit_last(run: Runner) -> None:
    add_site(run, "ROOMY-01", "1000")
    add_asset(run, "PV-R", "ROOMY-01", "100")  # 9000 bp
    add_site(run, "TIGHT-01", "1000")
    add_asset(run, "PV-T", "TIGHT-01", "990")  # 100 bp
    add_site(run, "OVER-01", "1000")
    add_asset(run, "PV-O", "OVER-01", "1100")  # -1000 bp
    add_site(run, "MID-B", "1000")
    add_asset(run, "PV-MB", "MID-B", "500")  # 5000 bp
    add_site(run, "MID-A", "2000")
    add_asset(run, "PV-MA", "MID-A", "1000")  # 5000 bp, code tiebreak
    add_site(run, "NOLIM-01", "0")
    add_site(run, "ALIM-00", "0")
    status, report, _ = headroom(run)
    assert status == 1
    assert [row["site"] for row in report["sites"]] == [
        "OVER-01",
        "TIGHT-01",
        "MID-A",
        "MID-B",
        "ROOMY-01",
        "ALIM-00",
        "NOLIM-01",
    ]
    assert report["over_limit_sites"] == ["OVER-01"]
    assert report["near_limit_sites"] == ["TIGHT-01"]
    assert report["attention_sites"] == ["OVER-01", "TIGHT-01"]
    assert report["no_grid_limit_sites"] == ["ALIM-00", "NOLIM-01"]


def test_fleet_rollup_net_gross_and_bp_stats(run: Runner) -> None:
    add_site(run, "OVER-01", "1000")
    add_asset(run, "PV-O", "OVER-01", "1100")  # -100 kW, -1000 bp
    add_site(run, "ROOMY-01", "1000")
    add_asset(run, "PV-R", "ROOMY-01", "100")  # +900 kW, 9000 bp
    add_site(run, "MID-01", "1000")
    add_asset(run, "PV-M", "MID-01", "500")  # +500 kW, 5000 bp
    add_asset(run, "PV-MP", "MID-01", "100", status="planned")
    status, report, _ = headroom(run)
    assert status == 1
    rollup = report["rollup"]
    assert rollup["sites"] == 3
    assert rollup["grid_limit_w"] == 3_000_000
    assert rollup["operating_rated_w"] == 1_700_000
    assert rollup["headroom_w"] == 1_300_000
    assert rollup["headroom_bp"] == 4333
    assert rollup["utilisation_bp"] == 5667
    # The net must not hide the over-limit site.
    assert rollup["gross_excess_w"] == 100_000
    assert rollup["gross_positive_headroom_w"] == 1_400_000
    assert rollup["pipeline_rated_w"] == 100_000
    assert rollup["projected_rated_w"] == 1_800_000
    assert rollup["pipeline_headroom_w"] == 1_200_000
    assert rollup["pipeline_headroom_bp"] == 4000
    assert rollup["over_limit_sites"] == 1
    assert rollup["near_limit_sites"] == 0
    assert rollup["assets"] == 4
    assert rollup["operating_assets"] == 3
    assert rollup["planned_assets"] == 1
    assert rollup["mean_headroom_bp"] == 4333
    assert rollup["median_headroom_bp"] == 5000
    assert rollup["min_headroom_bp"] == -1000
    assert rollup["max_headroom_bp"] == 9000
    assert rollup["tightest_site"] == {
        "site": "OVER-01",
        "headroom_bp": -1000,
        "headroom_w": -100_000,
    }
    assert rollup["loosest_site"] == {
        "site": "ROOMY-01",
        "headroom_bp": 9000,
        "headroom_w": 900_000,
    }
    assert rollup["bands"] == {
        "over_limit": 1,
        "0_1000": 0,
        "1000_2500": 0,
        "2500_5000": 0,
        "5000_plus": 2,
        "no_grid_limit": 0,
    }


def test_median_and_mean_bp_even_site_count(run: Runner) -> None:
    for code, kw in (("S-01", "900"), ("S-02", "800"), ("S-03", "700"), ("S-04", "600")):
        add_site(run, code, "1000")
        add_asset(run, f"PV-{code}", code, kw)
    # Headroom bp: 1000, 2000, 3000, 4000.
    status, report, _ = headroom(run)
    assert status == 0
    assert report["rollup"]["mean_headroom_bp"] == 2500
    assert report["rollup"]["median_headroom_bp"] == 2500
    assert report["rollup"]["bands"]["1000_2500"] == 2
    assert report["rollup"]["bands"]["2500_5000"] == 2


def test_by_site_status_and_kind_subtotals(run: Runner) -> None:
    add_site(run, "SOL-01", "1000", kind="solar")
    add_asset(run, "PV-01", "SOL-01", "400")
    site_status(run, "SOL-01", "commissioning", "operating")
    add_site(run, "WND-01", "2000", kind="wind")
    add_asset(run, "WT-01", "WND-01", "500", kind="wind_turbine")
    site_status(run, "WND-01", "commissioning", "operating", "suspended")
    add_site(run, "STO-01", "500", kind="storage")
    add_asset(run, "BAT-01", "STO-01", "100", kind="battery", status="planned", capacity_kwh="400")
    add_site(run, "HYB-01", "800", kind="hybrid")
    status, report, _ = headroom(run)
    assert status == 0
    by_status = report["by_site_status"]
    assert by_status["operating"]["sites"] == 1
    assert by_status["operating"]["operating_rated_w"] == 400_000
    assert by_status["operating"]["headroom_w"] == 600_000
    assert by_status["suspended"]["sites"] == 1
    assert by_status["suspended"]["headroom_bp"] == 7500
    assert by_status["planned"]["sites"] == 2
    assert by_status["planned"]["pipeline_rated_w"] == 100_000
    assert by_status["commissioning"]["sites"] == 0
    assert by_status["decommissioned"]["sites"] == 0
    by_kind = report["by_site_kind"]
    assert by_kind["solar"]["headroom_bp"] == 6000
    assert by_kind["wind"]["grid_limit_w"] == 2_000_000
    assert by_kind["storage"]["planned_rated_w"] == 100_000
    assert by_kind["hybrid"]["sites"] == 1
    assert by_kind["hybrid"]["operating_rated_w"] == 0
    total_sites = sum(group["sites"] for group in by_kind.values())
    assert total_sites == report["rollup"]["sites"] == 4


def test_decommissioned_site_still_listed(run: Runner) -> None:
    add_site(run, "OLD-01", "1000")
    add_asset(run, "PV-01", "OLD-01", "300", status="decommissioned")
    site_status(run, "OLD-01", "decommissioned")
    status, report, _ = headroom(run)
    assert status == 0
    row = entry(report, "OLD-01")
    assert row["status"] == "decommissioned"
    assert row["operating_rated_w"] == 0
    assert row["headroom_bp"] == 10_000
    assert row["decommissioned_rated_w"] == 300_000
    assert report["by_site_status"]["decommissioned"]["sites"] == 1


def test_site_status_does_not_gate_the_finding(run: Runner) -> None:
    # A planned or suspended site over its limit is still over:
    # the limit binds the rated fleet, not the lifecycle label.
    add_site(run, "PLAN-01", "500")
    add_asset(run, "PV-P", "PLAN-01", "600")
    add_site(run, "SUSP-01", "500")
    add_asset(run, "PV-S", "SUSP-01", "600")
    site_status(run, "SUSP-01", "commissioning", "operating", "suspended")
    status, report, _ = headroom(run)
    assert status == 1
    assert entry(report, "PLAN-01")["status"] == "planned"
    assert entry(report, "PLAN-01")["over_limit"] is True
    assert entry(report, "SUSP-01")["status"] == "suspended"
    assert entry(report, "SUSP-01")["over_limit"] is True
    assert report["attention_sites"] == ["PLAN-01", "SUSP-01"]


# -- site filter and errors ---------------------------------------------------


def test_site_filter_scopes_everything(run: Runner) -> None:
    add_site(run, "GOOD-01", "1000")
    add_asset(run, "PV-G", "GOOD-01", "500")
    add_site(run, "OVER-01", "500")
    add_asset(run, "PV-O", "OVER-01", "600")
    status, report, _ = headroom(run, "--site", "GOOD-01")
    assert status == 0
    assert report["site"] == "GOOD-01"
    assert [row["site"] for row in report["sites"]] == ["GOOD-01"]
    assert report["rollup"]["sites"] == 1
    assert report["rollup"]["headroom_w"] == 500_000
    assert report["over_limit_sites"] == []
    assert report["by_site_kind"]["hybrid"]["sites"] == 1
    # The unscoped report still sees the over-limit neighbour.
    status, report, _ = headroom(run)
    assert status == 1
    assert report["rollup"]["sites"] == 2


def test_site_filter_combined_with_warn_bp(run: Runner) -> None:
    add_site(run, "NEAR-01", "1000")
    add_asset(run, "PV-01", "NEAR-01", "950")
    status, _, _ = headroom(run, "--site", "NEAR-01", "--warn-bp", "100")
    assert status == 0
    status, _, _ = headroom(run, "--site", "NEAR-01", "--warn-bp", "600")
    assert status == 1


def test_unknown_site_is_an_error_not_an_empty_report(run: Runner) -> None:
    add_site(run, "REAL-01", "1000")
    status, payload, _ = run("site", "headroom", "--site", "SITE-99")
    assert status == 1
    assert payload["error"] == "site_not_found"  # type: ignore[index]


@pytest.mark.parametrize("code", ["lower-01", "x", "HAS SPACE", ""])
def test_malformed_site_filter_is_a_validation_error(run: Runner, code: str) -> None:
    status, payload, _ = run("site", "headroom", "--site", code)
    assert status == 2
    assert payload["error"] == "bad_code"  # type: ignore[index]


def test_unknown_flag_is_an_argparse_error(run: Runner) -> None:
    with pytest.raises(SystemExit):
        run("site", "headroom", "--bogus")


def test_help_names_the_flags(db_path: object, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["--db", str(db_path), "site", "headroom", "--help"])
    assert excinfo.value.code == 0
    out = capsys.readouterr().out
    assert "--site" in out
    assert "--warn-bp" in out
    assert "1000" in out


# -- rounding and formatting --------------------------------------------------


def test_bp_rounding_is_half_up(run: Runner) -> None:
    add_site(run, "THIRD-01", "3")
    add_asset(run, "PV-01", "THIRD-01", "1")
    _, report, _ = headroom(run, "--site", "THIRD-01")
    row = entry(report, "THIRD-01")
    assert row["headroom_w"] == 2000
    assert row["headroom_bp"] == 6667  # 6666.66... rounds up
    assert row["utilisation_bp"] == 3333
    # An exact half bp rounds away from zero, never banker's.
    add_site(run, "HALF-01", "20")
    add_asset(run, "PV-02", "HALF-01", "19.999")
    _, report, _ = headroom(run, "--site", "HALF-01")
    row = entry(report, "HALF-01")
    assert row["headroom_w"] == 1
    assert row["headroom_bp"] == 1  # 0.5 bp half-up
    assert row["headroom_kw"] == "0.001"


def test_fractional_kw_formatting(run: Runner) -> None:
    add_site(run, "FRAC-01", "10.5")
    add_asset(run, "PV-01", "FRAC-01", "2.25")
    add_asset(run, "PV-02", "FRAC-01", "0.125", status="planned")
    status, report, _ = headroom(run)
    assert status == 0
    row = entry(report, "FRAC-01")
    assert row["grid_limit_w"] == 10_500
    assert row["grid_limit_kw"] == "10.500"
    assert row["operating_rated_kw"] == "2.250"
    assert row["headroom_w"] == 8250
    assert row["headroom_kw"] == "8.250"
    assert row["pipeline_rated_kw"] == "0.125"
    assert row["projected_rated_kw"] == "2.375"


def test_battery_capacity_wh_operating_and_planned(run: Runner) -> None:
    add_site(run, "STO-01", "1000", kind="storage")
    add_asset(run, "BAT-OP", "STO-01", "200", kind="battery", capacity_kwh="800")
    add_asset(run, "BAT-PL", "STO-01", "100", kind="battery", status="planned", capacity_kwh="400")
    status, report, _ = headroom(run)
    assert status == 0
    row = entry(report, "STO-01")
    assert row["operating_capacity_wh"] == 800_000
    assert row["planned_capacity_wh"] == 400_000
    assert row["by_asset_status"]["operating"]["capacity_wh"] == 800_000
    assert row["by_asset_status"]["planned"]["capacity_wh"] == 400_000
    assert row["headroom_bp"] == 8000


# -- text rendering -------------------------------------------------------------


def test_text_rendering_names_the_chase_lists(run: Runner) -> None:
    add_site(run, "OVER-01", "500")
    add_asset(run, "PV-O", "OVER-01", "600")
    add_asset(run, "PV-OP", "OVER-01", "50", status="planned")
    add_site(run, "NEAR-01", "1000")
    add_asset(run, "PV-N", "NEAR-01", "950")
    add_site(run, "NOLIM-01", "0", kind="wind")
    add_asset(run, "WT-01", "NOLIM-01", "10", kind="wind_turbine")
    status, _, text = run("site", "headroom", as_json=False)
    assert status == 1
    assert "fleet grid headroom: 3 sites (2 limited, 1 no limit)" in text
    assert "operating 1560.000 kW" in text
    assert "pipeline 50.000 kW" in text
    assert "1 over limit, 1 near limit (warn below 1000 bp)" in text
    assert "1 pipeline over limit" in text
    assert "OVER-01" in text
    assert "over_limit" in text
    assert (
        "over limit OVER-01: operating 600.000 kW exceeds limit 500.000 kW"
        " by 100000 W (headroom -2000 bp)" in text
    )
    assert "near limit NEAR-01: headroom 50.000 kW (500 bp) below warn 1000 bp" in text
    assert (
        "pipeline over limit OVER-01: projected 650.000 kW vs limit 500.000 kW"
        " (pipeline 50.000 kW)" in text
    )
    assert "no grid limit NOLIM-01: operating 10.000 kW with no recorded limit" in text


def test_text_rendering_empty_fleet(run: Runner) -> None:
    status, _, text = run("site", "headroom", as_json=False)
    assert status == 0
    assert "fleet grid headroom: 0 sites (0 limited, 0 no limit)" in text
    assert "net headroom n/a kW" in text
    assert "(none)" in text
    assert "over limit " not in text.replace("0 over limit", "")


def test_text_rendering_site_scope(seeded: Runner) -> None:
    status, _, text = seeded("site", "headroom", "--site", "SITE-01", as_json=False)
    assert status == 0
    assert "SITE-01 grid headroom: 1 sites (1 limited, 0 no limit)" in text
    assert "operating 750.000 kW" in text
    assert "net headroom 250.000 kW" in text
    assert "SITE-01" in text
    assert "near limit SITE-01" not in text


def test_json_payload_is_under_headroom_key(seeded: Runner) -> None:
    status, payload, _ = seeded("site", "headroom")
    assert status == 0
    assert set(payload) == {"headroom"}  # type: ignore[arg-type]


# -- read-only, scale ---------------------------------------------------------


def test_report_is_read_only_and_repeatable(seeded: Runner) -> None:
    add_asset(seeded, "PV-PL", "SITE-01", "400", status="planned")
    first_status, first, _ = headroom(seeded)
    second_status, second, _ = headroom(seeded)
    assert first_status == second_status == 0
    assert first == second
    status, payload, _ = seeded("site", "list")
    assert status == 0
    assert payload["count"] == 1  # type: ignore[index]
    status, payload, _ = seeded("asset", "list", "--site", "SITE-01")
    assert status == 0
    assert payload["count"] == 3  # type: ignore[index]
    assert "site headroom" not in MUTATING


def test_many_sites_rollup_stays_exact(run: Runner) -> None:
    for index in range(20):
        code = f"FLEET-{index:02d}"
        add_site(run, code, "1000")
        add_asset(run, f"PV-{index:02d}", code, str(100 + index * 10))
    status, report, _ = headroom(run)
    assert status == 0
    rollup = report["rollup"]
    assert rollup["sites"] == 20
    # Operating: 20*100 + 10*(0+...+19) = 2000 + 1900 = 3900 kW.
    assert rollup["operating_rated_w"] == 3_900_000
    assert rollup["grid_limit_w"] == 20_000_000
    assert rollup["headroom_w"] == 16_100_000
    assert rollup["headroom_bp"] == 8050
    assert rollup["tightest_site"]["site"] == "FLEET-19"
    assert rollup["loosest_site"]["site"] == "FLEET-00"
    assert [row["site"] for row in report["sites"][:2]] == ["FLEET-19", "FLEET-18"]


def test_one_over_site_fails_a_large_healthy_fleet(run: Runner) -> None:
    for index in range(10):
        code = f"OK-{index:02d}"
        add_site(run, code, "1000")
        add_asset(run, f"PV-{index:02d}", code, "100")
    add_site(run, "BAD-01", "100")
    add_asset(run, "PV-BAD", "BAD-01", "101")
    status, report, _ = headroom(run)
    assert status == 1
    assert report["attention_sites"] == ["BAD-01"]
    assert report["rollup"]["gross_excess_w"] == 1000
    assert report["rollup"]["headroom_w"] > 0  # net positive, still fails


# -- bands, dynamics, shape ---------------------------------------------------


@pytest.mark.parametrize(
    ("operating_kw", "headroom_bp", "band"),
    [
        ("1000.1", -1, "over_limit"),
        ("1000", 0, "0_1000"),
        ("900.1", 999, "0_1000"),
        ("900", 1000, "1000_2500"),
        ("750.1", 2499, "1000_2500"),
        ("750", 2500, "2500_5000"),
        ("500.1", 4999, "2500_5000"),
        ("500", 5000, "5000_plus"),
        ("0.001", 10000, "5000_plus"),  # 9999.99 bp rounds to 10000
    ],
)
def test_headroom_band_boundaries(
    run: Runner, operating_kw: str, headroom_bp: int, band: str
) -> None:
    add_site(run, "BAND-01", "1000")
    add_asset(run, "PV-01", "BAND-01", operating_kw)
    _, report, _ = headroom(run, "--warn-bp", "0")
    row = entry(report, "BAND-01")
    assert row["headroom_bp"] == headroom_bp
    assert row["band"] == band
    assert report["rollup"]["bands"][band] == 1


@pytest.mark.parametrize(
    "asset_status", ["planned", "installed", "maintenance", "faulted", "curtailed"]
)
def test_each_live_non_operating_status_is_pipeline(run: Runner, asset_status: str) -> None:
    add_site(run, "PIPE-01", "1000")
    add_asset(run, "PV-01", "PIPE-01", "250", status=asset_status)
    status, report, _ = headroom(run)
    assert status == 0
    row = entry(report, "PIPE-01")
    assert row["operating_rated_w"] == 0
    assert row["pipeline_rated_w"] == 250_000
    assert row["projected_rated_w"] == 250_000
    assert row["pipeline_assets"] == 1
    assert row["headroom_bp"] == 10_000
    assert "no_operating_assets" in row["flags"]


def test_headroom_moves_with_asset_lifecycle(run: Runner) -> None:
    add_site(run, "LIVE-01", "1000")
    add_asset(run, "PV-01", "LIVE-01", "950", status="planned")
    status, report, _ = headroom(run)
    assert status == 0
    assert entry(report, "LIVE-01")["pipeline_would_exceed"] is False
    assert entry(report, "LIVE-01")["pipeline_headroom_bp"] == 500
    # Commissioning the array consumes the headroom and trips warn.
    for step in ("installed", "operating"):
        assert run("asset", "status", "PV-01", step)[0] == 0
    status, report, _ = headroom(run)
    assert status == 1
    row = entry(report, "LIVE-01")
    assert row["headroom_bp"] == 500
    assert row["pipeline_rated_w"] == 0
    # Taking it into maintenance frees operating headroom again,
    # but it stays in the pipeline projection.
    assert run("asset", "status", "PV-01", "maintenance")[0] == 0
    status, report, _ = headroom(run)
    assert status == 0
    row = entry(report, "LIVE-01")
    assert row["headroom_bp"] == 10_000
    assert row["pipeline_rated_w"] == 950_000
    assert row["pipeline_headroom_bp"] == 500
    # Decommissioning removes it from the projection entirely.
    assert run("asset", "status", "PV-01", "decommissioned")[0] == 0
    status, report, _ = headroom(run)
    assert status == 0
    row = entry(report, "LIVE-01")
    assert row["pipeline_rated_w"] == 0
    assert row["projected_rated_w"] == 0
    assert row["decommissioned_rated_w"] == 950_000


def test_entry_and_rollup_shape(run: Runner) -> None:
    add_site(run, "SHAPE-01", "1000")
    _, report, _ = headroom(run)
    row = entry(report, "SHAPE-01")
    assert set(row) == {
        "site",
        "name",
        "kind",
        "status",
        "grid_limit_w",
        "grid_limit_kw",
        "operating_rated_w",
        "operating_rated_kw",
        "installed_rated_w",
        "installed_rated_kw",
        "planned_rated_w",
        "planned_rated_kw",
        "installed_not_operating_w",
        "pipeline_rated_w",
        "pipeline_rated_kw",
        "projected_rated_w",
        "projected_rated_kw",
        "decommissioned_rated_w",
        "total_rated_w",
        "headroom_w",
        "headroom_kw",
        "headroom_bp",
        "headroom_percent",
        "utilisation_bp",
        "excess_w",
        "pipeline_headroom_w",
        "pipeline_headroom_kw",
        "pipeline_headroom_bp",
        "projected_utilisation_bp",
        "state",
        "band",
        "over_limit",
        "near_limit",
        "below_warn_headroom",
        "no_grid_limit",
        "pipeline_would_exceed",
        "pipeline_below_warn",
        "assets",
        "operating_assets",
        "planned_assets",
        "pipeline_assets",
        "operating_capacity_wh",
        "planned_capacity_wh",
        "by_asset_status",
        "by_asset_kind",
        "flags",
        "attention_required",
    }
    assert set(row["by_asset_status"]) == {
        "planned",
        "installed",
        "operating",
        "maintenance",
        "faulted",
        "curtailed",
        "decommissioned",
    }
    assert set(row["by_asset_kind"]) == {"solar_array", "wind_turbine", "battery", "inverter"}
    assert {
        "sites",
        "headroom_w",
        "headroom_bp",
        "gross_excess_w",
        "gross_positive_headroom_w",
        "bands",
        "tightest_site",
        "loosest_site",
        "attention_required",
    } <= set(report["rollup"])


@pytest.mark.parametrize(
    ("warn", "percent"), [("1", "0.01%"), ("250", "2.50%"), ("3333", "33.33%")]
)
def test_warn_percent_formatting(run: Runner, warn: str, percent: str) -> None:
    _, report, _ = headroom(run, "--warn-bp", warn)
    assert report["warn_percent"] == percent


def test_negative_fleet_mean_and_median_bp(run: Runner) -> None:
    add_site(run, "OVER-A", "1000")
    add_asset(run, "PV-A", "OVER-A", "1200")  # -2000 bp
    add_site(run, "OVER-B", "1000")
    add_asset(run, "PV-B", "OVER-B", "1100")  # -1000 bp
    status, report, _ = headroom(run)
    assert status == 1
    assert report["rollup"]["mean_headroom_bp"] == -1500
    assert report["rollup"]["median_headroom_bp"] == -1500
    assert report["rollup"]["headroom_bp"] == -1500
    assert report["rollup"]["gross_positive_headroom_w"] == 0
    assert report["rollup"]["gross_excess_w"] == 300_000


def test_repeated_site_flag_last_wins(run: Runner) -> None:
    add_site(run, "ONE-01", "1000")
    add_site(run, "TWO-01", "1000")
    status, report, _ = headroom(run, "--site", "ONE-01", "--site", "TWO-01")
    assert status == 0
    assert report["site"] == "TWO-01"
    assert [row["site"] for row in report["sites"]] == ["TWO-01"]


def test_commissioned_site_metadata_does_not_change_headroom(run: Runner) -> None:
    status, payload, _ = run(
        "site",
        "add",
        "DATED-01",
        "--name",
        "Dated",
        "--kind",
        "solar",
        "--grid-limit-kw",
        "100",
        "--timezone",
        "Africa/Cairo",
        "--commissioned-on",
        "2026-01-15",
    )
    assert status == 0, payload
    add_asset(run, "PV-01", "DATED-01", "40")
    status, report, _ = headroom(run)
    assert status == 0
    assert entry(report, "DATED-01")["headroom_bp"] == 6000


def test_text_table_columns(seeded: Runner) -> None:
    status, _, text = seeded("site", "headroom", as_json=False)
    assert status == 0
    for heading in (
        "site",
        "kind",
        "status",
        "limit kW",
        "operating kW",
        "pipeline kW",
        "headroom kW",
        "headroom bp",
        "util bp",
        "state",
    ):
        assert heading in text
    assert "250.000" in text
    assert "2500" in text
