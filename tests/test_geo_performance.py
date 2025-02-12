"""Geothermal performance report: capacity factor, peers, decline.

Every scenario is seeded and read back through the CLI entry point.
The default plant is rated 1000 kW electric / 8000 kW thermal, so
over the default March window (2026-03-01 to 2026-04-01, 31 days)
nameplate electric energy is 744,000 kWh and each capacity-factor
percent is exactly 7,440 kWh.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import pytest

from solvara import geo_performance
from solvara.store import Store
from tests.conftest import Runner, assert_cli_surface, err, err_status, ok

WINDOW = "--from 2026-03-01 --to 2026-04-01"
MARCH_MAX_KWH = 744_000


def make_plant(
    run: Runner,
    code: str = "GP-01",
    *,
    kind: str = "flash",
    rated_kw: str = "1000",
    thermal_kw: str = "8000",
    site: str = "SITE-01",
    activate: bool = True,
) -> dict:  # type: ignore[type-arg]
    plant = ok(
        run,
        f"geoplant add {code} --site {site} --name Plant{code} --kind {kind}"
        f" --rated-kw {rated_kw} --thermal-capacity-kw {thermal_kw}"
        " --design-flow-kg-s 100 --reinjection-target-percent 95"
        " --min-pressure-bar 20 --max-silica-mg-l 500 --scaling-limit 0.5",
    )["geo_plant"]
    if not activate:
        return plant
    for suffix, well_kind in (("PW", "production"), ("IW", "injection")):
        well = f"{code}-{suffix}"
        ok(
            run,
            f"geowell add {well} --plant {code} --kind {well_kind} --depth-m 2000"
            " --max-flow-kg-s 60 --design-temp-c 250",
        )
        ok(run, f"geowell status {well} drilling --on 2026-01-01")
        ok(run, f"geowell status {well} completed --on 2026-02-01", actor="geo.lead")
    return ok(run, f"geoplant status {code} active")["geo_plant"]


def add_output(
    run: Runner,
    code: str,
    plant: str = "GP-01",
    *,
    start: str = "2026-03-01",
    end: str = "2026-04-01",
    electric_kwh: str = "595200",
    heat_kwh: str = "1190400",
    confirm: bool = True,
) -> dict:  # type: ignore[type-arg]
    output = ok(
        run,
        f"geooutput add {code} --plant {plant} --period-start {start}"
        f" --period-end {end} --electric-kwh {electric_kwh} --heat-kwh {heat_kwh}",
    )["geo_output_record"]
    if confirm:
        output = ok(run, f"geooutput status {code} confirmed", actor="finance.lead")[
            "geo_output_record"
        ]
    return output


def report(run: Runner, extra: str = "") -> tuple[int, dict]:  # type: ignore[type-arg]
    status, payload, _ = run(*f"georeport performance {WINDOW} {extra}".split())
    assert status in (0, 1)
    return status, payload["geo_performance"]  # type: ignore[index]


def entry(payload: dict, code: str = "GP-01") -> dict:  # type: ignore[type-arg]
    matches = [plant for plant in payload["plants"] if plant["plant"] == code]
    assert len(matches) == 1
    return matches[0]


def march_plant_at(run: Runner, code: str, percent: int, **kwargs: str) -> None:
    """One active plant whose March output is exactly ``percent`` CF."""
    make_plant(run, code, **kwargs)
    electric = MARCH_MAX_KWH * percent // 100
    add_output(run, f"OUT-{code}", code, electric_kwh=str(electric), heat_kwh="0")


def test_cli_surface_classification() -> None:
    assert_cli_surface(set(), {"georeport performance"})


def test_empty_fleet_is_clean(run: Runner) -> None:
    status, payload, _ = run(
        "georeport", "performance", "--from", "2026-03-01", "--to", "2026-04-01"
    )
    assert status == 0
    assert payload == {
        "geo_performance": {
            "from": "2026-03-01",
            "to": "2026-04-01",
            "window_days": 31,
            "midpoint": "2026-03-16",
            "site": None,
            "plant": None,
            "min_capacity_factor_bp": 7000,
            "decline_threshold_bp": 1000,
            "proration": "uniform_by_overlapping_days",
            "plant_count": 0,
            "judged_count": 0,
            "not_judged_count": 0,
            "on_target_count": 0,
            "watch_count": 0,
            "shortfall_count": 0,
            "has_shortfall": False,
            "shortfall_plants": [],
            "fleet_capacity_factor_bp": None,
            "fleet_median_capacity_factor_bp": None,
            "best_plant": None,
            "worst_plant": None,
            "plants": [],
        }
    }


def test_on_target_plant_exact_entry(seeded: Runner) -> None:
    make_plant(seeded)
    add_output(seeded, "OUT-01")
    status, payload = report(seeded)
    assert status == 0
    assert payload["plant_count"] == 1
    assert payload["judged_count"] == 1
    assert payload["not_judged_count"] == 0
    assert payload["on_target_count"] == 1
    assert payload["watch_count"] == 0
    assert payload["shortfall_count"] == 0
    assert payload["has_shortfall"] is False
    assert payload["shortfall_plants"] == []
    assert payload["fleet_capacity_factor_bp"] == 8000
    assert payload["fleet_median_capacity_factor_bp"] == 8000
    assert payload["best_plant"] == "GP-01"
    assert payload["worst_plant"] == "GP-01"
    assert entry(payload) == {
        "plant": "GP-01",
        "site": "SITE-01",
        "plant_kind": "flash",
        "status": "active",
        "judged": True,
        "rated_power_w": 1_000_000,
        "thermal_capacity_w": 8_000_000,
        "confirmed_records": 1,
        "draft_overlapping_records": 0,
        "covered_days": 31,
        "coverage_bp": 10_000,
        "electric_wh": 595_200_000,
        "electric_kwh": "595200.000",
        "heat_wh": 1_190_400_000,
        "heat_kwh": "1190400.000",
        "capacity_factor_bp": 8000,
        "covered_capacity_factor_bp": 8000,
        "thermal_factor_bp": 2000,
        "first_half_capacity_factor_bp": 8000,
        "second_half_capacity_factor_bp": 8000,
        "decline_bp": 0,
        "peer_count": 0,
        "peer_median_capacity_factor_bp": None,
        "peer_delta_bp": None,
        "kind_rank": 1,
        "kind_size": 1,
        "classification": "on_target",
        "shortfall": False,
        "shortfall_reasons": [],
    }


def test_below_minimum_capacity_factor_exits_one(seeded: Runner) -> None:
    march_plant_at(seeded, "GP-01", 50)
    status, payload = report(seeded)
    assert status == 1
    plant = entry(payload)
    assert plant["capacity_factor_bp"] == 5000
    assert plant["classification"] == "shortfall"
    assert plant["shortfall"] is True
    assert plant["shortfall_reasons"] == ["capacity_factor_below_minimum"]
    assert payload["has_shortfall"] is True
    assert payload["shortfall_plants"] == ["GP-01"]
    assert payload["shortfall_count"] == 1
    assert payload["fleet_capacity_factor_bp"] == 5000


def test_exactly_at_minimum_is_watch_not_shortfall(seeded: Runner) -> None:
    march_plant_at(seeded, "GP-01", 70)
    status, payload = report(seeded)
    assert status == 0
    plant = entry(payload)
    assert plant["capacity_factor_bp"] == 7000
    assert plant["classification"] == "watch"
    assert plant["shortfall_reasons"] == []


def test_just_below_minimum_after_bp_rounding(seeded: Runner) -> None:
    make_plant(seeded)
    # 520,700 kWh is 6998.65 bp, which rounds to 6999: below 7000.
    add_output(seeded, "OUT-01", electric_kwh="520700", heat_kwh="0")
    status, payload = report(seeded)
    assert status == 1
    assert entry(payload)["capacity_factor_bp"] == 6999
    assert entry(payload)["shortfall_reasons"] == ["capacity_factor_below_minimum"]


def test_bp_rounding_can_reach_the_minimum(seeded: Runner) -> None:
    make_plant(seeded)
    # 520,799 kWh is 6999.99 bp, reported half-up as 7000 and judged so.
    add_output(seeded, "OUT-01", electric_kwh="520799", heat_kwh="0")
    status, payload = report(seeded)
    assert status == 0
    assert entry(payload)["capacity_factor_bp"] == 7000
    assert entry(payload)["classification"] == "watch"


def test_custom_minimum_exact_decimal(seeded: Runner) -> None:
    march_plant_at(seeded, "GP-01", 80)
    status, payload = report(seeded, "--min-capacity-factor-percent 82.5")
    assert status == 1
    assert payload["min_capacity_factor_bp"] == 8250
    assert entry(payload)["shortfall_reasons"] == ["capacity_factor_below_minimum"]
    status, payload = report(seeded, "--min-capacity-factor-percent 80")
    assert status == 0
    assert payload["min_capacity_factor_bp"] == 8000
    assert entry(payload)["classification"] == "watch"


def test_zero_minimum_disables_capacity_shortfall(seeded: Runner) -> None:
    march_plant_at(seeded, "GP-01", 10)
    status, payload = report(seeded, "--min-capacity-factor-percent 0")
    assert status == 0
    assert payload["min_capacity_factor_bp"] == 0
    assert entry(payload)["classification"] == "on_target"
    assert entry(payload)["shortfall_reasons"] == []


def test_hundred_percent_minimum(seeded: Runner) -> None:
    march_plant_at(seeded, "GP-01", 100)
    status, payload = report(seeded, "--min-capacity-factor-percent 100")
    assert status == 0
    assert entry(payload)["capacity_factor_bp"] == 10_000
    assert entry(payload)["classification"] == "watch"


def test_no_confirmed_output_is_shortfall(seeded: Runner) -> None:
    make_plant(seeded)
    status, payload = report(seeded)
    assert status == 1
    plant = entry(payload)
    assert plant["confirmed_records"] == 0
    assert plant["covered_days"] == 0
    assert plant["coverage_bp"] == 0
    assert plant["electric_wh"] == 0
    assert plant["electric_kwh"] == "0.000"
    assert plant["capacity_factor_bp"] == 0
    assert plant["covered_capacity_factor_bp"] is None
    assert plant["thermal_factor_bp"] == 0
    assert plant["first_half_capacity_factor_bp"] == 0
    assert plant["second_half_capacity_factor_bp"] == 0
    assert plant["decline_bp"] is None
    assert plant["classification"] == "shortfall"
    assert plant["shortfall_reasons"] == [
        "no_confirmed_output",
        "capacity_factor_below_minimum",
    ]


def test_draft_output_never_counts_but_is_reported(seeded: Runner) -> None:
    make_plant(seeded)
    add_output(seeded, "OUT-01", confirm=False)
    status, payload = report(seeded)
    assert status == 1
    plant = entry(payload)
    assert plant["confirmed_records"] == 0
    assert plant["draft_overlapping_records"] == 1
    assert plant["capacity_factor_bp"] == 0
    assert "no_confirmed_output" in plant["shortfall_reasons"]
    # Confirming the same record clears the shortfall entirely.
    ok(seeded, "geooutput status OUT-01 confirmed", actor="finance.lead")
    status, payload = report(seeded)
    assert status == 0
    assert entry(payload)["draft_overlapping_records"] == 0
    assert entry(payload)["capacity_factor_bp"] == 8000


def test_void_output_never_counts(seeded: Runner) -> None:
    make_plant(seeded)
    add_output(seeded, "OUT-01", confirm=False)
    ok(seeded, "geooutput status OUT-01 void")
    status, payload = report(seeded)
    assert status == 1
    plant = entry(payload)
    assert plant["confirmed_records"] == 0
    assert plant["draft_overlapping_records"] == 0
    assert plant["capacity_factor_bp"] == 0


def test_draft_plant_is_listed_but_not_judged(seeded: Runner) -> None:
    make_plant(seeded, activate=False)
    status, payload = report(seeded)
    assert status == 0
    plant = entry(payload)
    assert plant["status"] == "draft"
    assert plant["judged"] is False
    assert plant["classification"] == "not_judged"
    assert plant["shortfall"] is False
    assert plant["shortfall_reasons"] == []
    assert plant["kind_rank"] is None
    assert plant["kind_size"] == 0
    assert payload["judged_count"] == 0
    assert payload["not_judged_count"] == 1
    assert payload["fleet_capacity_factor_bp"] is None
    assert payload["best_plant"] is None


def test_suspended_plant_is_not_judged(seeded: Runner) -> None:
    march_plant_at(seeded, "GP-01", 30)
    ok(seeded, "geoplant status GP-01 suspended")
    status, payload = report(seeded)
    assert status == 0
    plant = entry(payload)
    assert plant["status"] == "suspended"
    assert plant["capacity_factor_bp"] == 3000
    assert plant["classification"] == "not_judged"
    assert payload["has_shortfall"] is False


def test_retired_plant_is_not_judged(seeded: Runner) -> None:
    make_plant(seeded, activate=False)
    ok(seeded, "geoplant status GP-01 retired")
    status, payload = report(seeded)
    assert status == 0
    assert entry(payload)["status"] == "retired"
    assert entry(payload)["classification"] == "not_judged"


def halves_plant(run: Runner, code: str, first_percent: int, second_percent: int) -> None:
    """March output split at the midpoint: 15 days, then 16 days."""
    make_plant(run, code)
    add_output(
        run,
        f"OUT-{code}-A",
        code,
        start="2026-03-01",
        end="2026-03-16",
        electric_kwh=str(360_000 * first_percent // 100),
        heat_kwh="0",
    )
    add_output(
        run,
        f"OUT-{code}-B",
        code,
        start="2026-03-16",
        end="2026-04-01",
        electric_kwh=str(384_000 * second_percent // 100),
        heat_kwh="0",
    )


def test_decline_between_halves_is_shortfall(seeded: Runner) -> None:
    halves_plant(seeded, "GP-01", 90, 70)
    status, payload = report(seeded)
    assert status == 1
    plant = entry(payload)
    assert plant["confirmed_records"] == 2
    assert plant["covered_days"] == 31
    assert plant["electric_wh"] == 592_800_000
    assert plant["capacity_factor_bp"] == 7968
    assert plant["first_half_capacity_factor_bp"] == 9000
    assert plant["second_half_capacity_factor_bp"] == 7000
    assert plant["decline_bp"] == 2222
    assert plant["classification"] == "shortfall"
    assert plant["shortfall_reasons"] == ["output_decline_above_threshold"]


def test_decline_threshold_boundary_is_exact(seeded: Runner) -> None:
    halves_plant(seeded, "GP-01", 90, 70)
    # Decline is 2222 bp: a 22.22% threshold is not exceeded...
    status, payload = report(seeded, "--decline-threshold-percent 22.22")
    assert status == 0
    assert payload["decline_threshold_bp"] == 2222
    assert entry(payload)["classification"] == "watch"
    # ...but 22.21% is.
    status, payload = report(seeded, "--decline-threshold-percent 22.21")
    assert status == 1
    assert payload["decline_threshold_bp"] == 2221
    assert entry(payload)["shortfall_reasons"] == ["output_decline_above_threshold"]


def test_generous_decline_threshold_leaves_watch(seeded: Runner) -> None:
    halves_plant(seeded, "GP-01", 90, 70)
    status, payload = report(seeded, "--decline-threshold-percent 25")
    assert status == 0
    assert entry(payload)["classification"] == "watch"
    status, payload = report(seeded, "--decline-threshold-percent 50")
    assert status == 0
    assert entry(payload)["classification"] == "on_target"


def test_improving_output_has_negative_decline(seeded: Runner) -> None:
    halves_plant(seeded, "GP-01", 70, 90)
    status, payload = report(seeded)
    assert status == 0
    plant = entry(payload)
    assert plant["capacity_factor_bp"] == 8032
    assert plant["first_half_capacity_factor_bp"] == 7000
    assert plant["second_half_capacity_factor_bp"] == 9000
    assert plant["decline_bp"] == -2857
    assert plant["classification"] == "on_target"


def test_collapse_to_zero_second_half(seeded: Runner) -> None:
    make_plant(seeded)
    add_output(
        seeded,
        "OUT-01",
        start="2026-03-01",
        end="2026-03-16",
        electric_kwh="360000",
        heat_kwh="0",
    )
    status, payload = report(seeded, "--min-capacity-factor-percent 0")
    assert status == 1
    plant = entry(payload)
    assert plant["second_half_capacity_factor_bp"] == 0
    assert plant["decline_bp"] == 10_000
    assert plant["coverage_bp"] == 4839
    assert plant["covered_capacity_factor_bp"] == 10_000
    assert plant["capacity_factor_bp"] == 4839
    assert plant["shortfall_reasons"] == ["output_decline_above_threshold"]


def test_partial_coverage_alone_is_watch(seeded: Runner) -> None:
    make_plant(seeded)
    add_output(
        seeded,
        "OUT-01",
        start="2026-03-01",
        end="2026-03-16",
        electric_kwh="360000",
        heat_kwh="0",
    )
    status, payload = report(
        seeded,
        "--min-capacity-factor-percent 40 --decline-threshold-percent 100",
    )
    assert status == 0
    plant = entry(payload)
    assert plant["classification"] == "watch"
    assert plant["shortfall_reasons"] == []
    assert plant["coverage_bp"] == 4839


def test_all_shortfall_reasons_together(seeded: Runner) -> None:
    halves_plant(seeded, "GP-01", 60, 30)
    status, payload = report(seeded)
    assert status == 1
    plant = entry(payload)
    assert plant["capacity_factor_bp"] == 4452
    assert plant["decline_bp"] == 5000
    assert plant["shortfall_reasons"] == [
        "capacity_factor_below_minimum",
        "output_decline_above_threshold",
    ]


def test_peer_comparison_within_kind(seeded: Runner) -> None:
    march_plant_at(seeded, "GP-01", 90)
    march_plant_at(seeded, "GP-02", 80)
    march_plant_at(seeded, "GP-03", 70)
    march_plant_at(seeded, "GP-04", 60)
    march_plant_at(seeded, "GP-05", 50, kind="binary")
    status, payload = report(seeded)
    assert status == 1
    assert payload["plant_count"] == 5
    assert payload["judged_count"] == 5
    assert payload["on_target_count"] == 2
    assert payload["watch_count"] == 1
    assert payload["shortfall_count"] == 2
    assert payload["shortfall_plants"] == ["GP-04", "GP-05"]
    assert payload["fleet_capacity_factor_bp"] == 7000
    assert payload["fleet_median_capacity_factor_bp"] == 7000
    assert payload["best_plant"] == "GP-01"
    assert payload["worst_plant"] == "GP-05"
    expected = {
        # code: (peer median, delta, rank, kind size)
        "GP-01": (7000, 2000, 1, 4),
        "GP-02": (7000, 1000, 2, 4),
        "GP-03": (8000, -1000, 3, 4),
        "GP-04": (8000, -2000, 4, 4),
        "GP-05": (None, None, 1, 1),
    }
    for code, (median, delta, rank, size) in expected.items():
        plant = entry(payload, code)
        assert plant["peer_median_capacity_factor_bp"] == median, code
        assert plant["peer_delta_bp"] == delta, code
        assert plant["kind_rank"] == rank, code
        assert plant["kind_size"] == size, code
        assert plant["peer_count"] == size - 1, code


def test_peer_median_even_count_rounds_half_up(seeded: Runner) -> None:
    march_plant_at(seeded, "GP-01", 90)
    make_plant(seeded, "GP-02")
    # 595,274.4 kWh is exactly 8001 bp of the March nameplate.
    add_output(seeded, "OUT-GP-02", "GP-02", electric_kwh="595274.4", heat_kwh="0")
    march_plant_at(seeded, "GP-03", 70)
    status, payload = report(seeded)
    assert status == 0
    assert entry(payload, "GP-02")["capacity_factor_bp"] == 8001
    # GP-01's peers are 8001 and 7000: median 7500.5 rounds to 7501.
    assert entry(payload, "GP-01")["peer_median_capacity_factor_bp"] == 7501
    assert entry(payload, "GP-01")["peer_delta_bp"] == 1499
    assert payload["fleet_median_capacity_factor_bp"] == 8001


def test_peer_ties_share_rank(seeded: Runner) -> None:
    march_plant_at(seeded, "GP-01", 90)
    march_plant_at(seeded, "GP-02", 80)
    march_plant_at(seeded, "GP-03", 80)
    march_plant_at(seeded, "GP-04", 70)
    status, payload = report(seeded)
    assert status == 0
    ranks = {
        code: entry(payload, code)["kind_rank"] for code in ("GP-01", "GP-02", "GP-03", "GP-04")
    }
    assert ranks == {"GP-01": 1, "GP-02": 2, "GP-03": 2, "GP-04": 4}
    assert entry(payload, "GP-02")["peer_median_capacity_factor_bp"] == 8000
    assert entry(payload, "GP-02")["peer_delta_bp"] == 0


def test_unjudged_plants_do_not_pollute_peers(seeded: Runner) -> None:
    march_plant_at(seeded, "GP-01", 80)
    march_plant_at(seeded, "GP-02", 60)
    ok(seeded, "geoplant status GP-02 suspended")
    march_plant_at(seeded, "GP-03", 90)
    status, payload = report(seeded)
    assert status == 0
    plant = entry(payload, "GP-01")
    assert plant["peer_count"] == 1
    assert plant["peer_median_capacity_factor_bp"] == 9000
    assert plant["peer_delta_bp"] == -1000
    assert plant["kind_size"] == 2
    assert plant["kind_rank"] == 2
    suspended = entry(payload, "GP-02")
    assert suspended["peer_count"] == 2
    assert suspended["peer_median_capacity_factor_bp"] == 8500
    assert suspended["kind_rank"] is None
    assert payload["fleet_capacity_factor_bp"] == 8500
    assert payload["worst_plant"] == "GP-01"


def test_fleet_factor_is_capacity_weighted(seeded: Runner) -> None:
    march_plant_at(seeded, "GP-01", 90)
    # A plant three times the size at 60%: fleet is weighted, not averaged.
    make_plant(seeded, "GP-02", rated_kw="3000", thermal_kw="24000")
    add_output(
        seeded,
        "OUT-GP-02",
        "GP-02",
        electric_kwh=str(3 * MARCH_MAX_KWH * 60 // 100),
        heat_kwh="0",
    )
    status, payload = report(seeded)
    assert status == 1
    assert entry(payload, "GP-02")["capacity_factor_bp"] == 6000
    # (0.9 + 3*0.6) / 4 = 67.5%, while the median stays 75%.
    assert payload["fleet_capacity_factor_bp"] == 6750
    assert payload["fleet_median_capacity_factor_bp"] == 7500
    assert payload["best_plant"] == "GP-01"
    assert payload["worst_plant"] == "GP-02"


def test_site_and_plant_filters(seeded: Runner) -> None:
    march_plant_at(seeded, "GP-01", 80)
    ok(seeded, "site add SITE-02 --name SouthField --kind hybrid --grid-limit-kw 1000")
    march_plant_at(seeded, "GP-02", 60, site="SITE-02")
    status, payload = report(seeded, "--site SITE-01")
    assert status == 0
    assert payload["site"] == "SITE-01"
    assert [p["plant"] for p in payload["plants"]] == ["GP-01"]
    status, payload = report(seeded, "--site SITE-02")
    assert status == 1
    assert [p["plant"] for p in payload["plants"]] == ["GP-02"]
    assert entry(payload, "GP-02")["site"] == "SITE-02"
    # Peer comparison is scoped to the filtered fleet.
    assert entry(payload, "GP-02")["peer_count"] == 0
    status, payload = report(seeded, "--plant GP-01")
    assert status == 0
    assert payload["plant"] == "GP-01"
    assert [p["plant"] for p in payload["plants"]] == ["GP-01"]
    status, payload = report(seeded, "--site SITE-01 --plant GP-01")
    assert status == 0
    assert payload["plant_count"] == 1
    # A plant outside the named site filters to an empty, clean report.
    status, payload = report(seeded, "--site SITE-02 --plant GP-01")
    assert status == 0
    assert payload["plant_count"] == 0
    assert payload["plants"] == []
    assert payload["has_shortfall"] is False


def test_unknown_filters_refused(seeded: Runner) -> None:
    march_plant_at(seeded, "GP-01", 80)
    assert err(seeded, f"georeport performance {WINDOW} --site NOPE") == "site_not_found"
    status, code = err_status(seeded, f"georeport performance {WINDOW} --plant GP-99")
    assert (status, code) == (1, "geothermal_plant_not_found")
    assert err(seeded, f"georeport performance {WINDOW} --plant bad") == "bad_code"


def test_window_validation(seeded: Runner) -> None:
    assert err_status(seeded, "georeport performance --from 2026-04-01 --to 2026-04-01") == (
        2,
        "bad_window",
    )
    assert err_status(seeded, "georeport performance --from 2026-04-02 --to 2026-04-01") == (
        2,
        "bad_window",
    )
    assert err_status(seeded, "georeport performance --from 2026/03/01 --to 2026-04-01") == (
        2,
        "bad_date",
    )
    assert err_status(seeded, "georeport performance --from 2026-03-01 --to tomorrow") == (
        2,
        "bad_date",
    )
    with pytest.raises(SystemExit):
        seeded("georeport", "performance", "--to", "2026-04-01")
    with pytest.raises(SystemExit):
        seeded("georeport", "performance", "--from", "2026-03-01")


def test_threshold_validation(seeded: Runner) -> None:
    march_plant_at(seeded, "GP-01", 80)
    for extra in (
        "--min-capacity-factor-percent 100.01",
        "--min-capacity-factor-percent -1",
        "--min-capacity-factor-percent 70.005",
        "--min-capacity-factor-percent lots",
        "--decline-threshold-percent 0",
        "--decline-threshold-percent 100.01",
        "--decline-threshold-percent -5",
        "--decline-threshold-percent 1.234",
    ):
        status, _code = err_status(seeded, f"georeport performance {WINDOW} {extra}")
        assert status == 2, extra
    # Exact decimals at bp precision are accepted.
    status, payload = report(seeded, "--decline-threshold-percent 0.01")
    assert status == 0
    assert payload["decline_threshold_bp"] == 1


def test_prorated_straddling_record(seeded: Runner) -> None:
    make_plant(seeded)
    # 30-day period at 80% CF; only its last 16 days fall in March.
    add_output(
        seeded,
        "OUT-01",
        start="2026-02-15",
        end="2026-03-17",
        electric_kwh="576000",
        heat_kwh="1152000",
    )
    status, payload = report(seeded)
    assert status == 1
    plant = entry(payload)
    assert plant["confirmed_records"] == 1
    assert plant["covered_days"] == 16
    assert plant["coverage_bp"] == 5161
    assert plant["electric_wh"] == 307_200_000
    assert plant["heat_wh"] == 614_400_000
    assert plant["capacity_factor_bp"] == 4129
    assert plant["covered_capacity_factor_bp"] == 8000
    assert plant["thermal_factor_bp"] == 1032
    assert plant["first_half_capacity_factor_bp"] == 8000
    assert plant["second_half_capacity_factor_bp"] == 500
    assert plant["decline_bp"] == 9375
    assert plant["shortfall_reasons"] == [
        "capacity_factor_below_minimum",
        "output_decline_above_threshold",
    ]


def test_proration_rounds_half_up_to_wh(seeded: Runner) -> None:
    make_plant(seeded)
    # 3-day period, 1 kWh electric: one overlapping day is 333.33 Wh.
    add_output(
        seeded,
        "OUT-01",
        start="2026-02-27",
        end="2026-03-02",
        electric_kwh="1",
        heat_kwh="2",
    )
    status, payload = report(seeded, "--min-capacity-factor-percent 0")
    assert status == 0
    plant = entry(payload)
    assert plant["covered_days"] == 1
    assert plant["electric_wh"] == 333
    assert plant["heat_wh"] == 667
    assert plant["electric_kwh"] == "0.333"


def test_records_outside_window_excluded(seeded: Runner) -> None:
    make_plant(seeded)
    # Ends exactly at the window start: half-open, so excluded.
    add_output(
        seeded,
        "OUT-BEFORE",
        start="2026-02-01",
        end="2026-03-01",
        electric_kwh="537600",
        heat_kwh="0",
    )
    # Starts exactly at the window end: excluded.
    add_output(
        seeded,
        "OUT-AFTER",
        start="2026-04-01",
        end="2026-05-01",
        electric_kwh="576000",
        heat_kwh="0",
    )
    status, payload = report(seeded)
    assert status == 1
    plant = entry(payload)
    assert plant["confirmed_records"] == 0
    assert plant["electric_wh"] == 0
    assert "no_confirmed_output" in plant["shortfall_reasons"]


def test_window_inside_one_long_record(seeded: Runner) -> None:
    make_plant(seeded)
    add_output(
        seeded,
        "OUT-01",
        start="2026-01-01",
        end="2027-01-01",
        electric_kwh=str(365 * 24 * 800),
        heat_kwh="0",
    )
    status, payload, _ = run_window(seeded, "2026-06-01", "2026-07-01")
    assert status == 0
    plant = entry(payload)
    assert payload["window_days"] == 30
    assert plant["covered_days"] == 30
    assert plant["coverage_bp"] == 10_000
    assert plant["capacity_factor_bp"] == 8000
    assert plant["decline_bp"] == 0
    assert plant["classification"] == "on_target"


def run_window(run: Runner, start: str, end: str, extra: str = "") -> tuple[int, dict, str]:  # type: ignore[type-arg]
    status, payload, text = run(*f"georeport performance --from {start} --to {end} {extra}".split())
    return status, payload["geo_performance"], text  # type: ignore[index]


def test_multiple_records_sum_with_heat(seeded: Runner) -> None:
    make_plant(seeded)
    add_output(
        seeded,
        "OUT-01",
        start="2026-03-01",
        end="2026-03-11",
        electric_kwh="192000",
        heat_kwh="384000",
    )
    add_output(
        seeded,
        "OUT-02",
        start="2026-03-11",
        end="2026-03-21",
        electric_kwh="192000",
        heat_kwh="384000",
    )
    add_output(
        seeded,
        "OUT-03",
        start="2026-03-21",
        end="2026-04-01",
        electric_kwh="211200",
        heat_kwh="422400",
    )
    status, payload = report(seeded)
    assert status == 0
    plant = entry(payload)
    assert plant["confirmed_records"] == 3
    assert plant["electric_wh"] == 595_200_000
    assert plant["heat_wh"] == 1_190_400_000
    assert plant["capacity_factor_bp"] == 8000
    assert plant["thermal_factor_bp"] == 2000
    assert plant["decline_bp"] == 0


def test_text_rendering(seeded: Runner) -> None:
    march_plant_at(seeded, "GP-01", 50)
    march_plant_at(seeded, "GP-02", 90)
    status, _payload, text = seeded(
        "georeport",
        "performance",
        "--from",
        "2026-03-01",
        "--to",
        "2026-04-01",
        as_json=False,
    )
    assert status == 1
    assert "2026-03-01 to 2026-04-01" in text
    assert "2 judged plants" in text
    assert "1 shortfalls" in text
    assert "GP-01" in text and "GP-02" in text
    assert "shortfall" in text


def test_report_is_read_only(seeded: Runner) -> None:
    march_plant_at(seeded, "GP-01", 50)
    before_plant = ok(seeded, "geoplant show GP-01")
    before_outputs = ok(seeded, "geooutput list")
    first_status, first = report(seeded)
    second_status, second = report(seeded)
    assert first_status == second_status == 1
    assert first == second
    assert ok(seeded, "geoplant show GP-01") == before_plant
    assert ok(seeded, "geooutput list") == before_outputs


def test_queries_are_batched(seeded: Runner, db_path: Path) -> None:
    for index in range(1, 7):
        march_plant_at(seeded, f"GP-0{index}", 60 + index * 5)
    statements: list[str] = []
    with Store(db_path) as store:
        store.conn.set_trace_callback(statements.append)
        try:
            payload = geo_performance.performance_report(
                store, from_on="2026-03-01", to_on="2026-04-01"
            )
        finally:
            store.conn.set_trace_callback(None)
    selects = [s for s in statements if s.lstrip().upper().startswith("SELECT")]
    assert payload["plant_count"] == 6
    # Plants, confirmed output, draft counts: constant in fleet size.
    assert len(selects) <= 3


@pytest.mark.parametrize(
    "percent,classification",
    [
        (0, "shortfall"),
        (1, "shortfall"),
        (10, "shortfall"),
        (25, "shortfall"),
        (40, "shortfall"),
        (55, "shortfall"),
        (60, "shortfall"),
        (65, "shortfall"),
        (69, "shortfall"),
        (70, "watch"),
        (71, "watch"),
        (72, "watch"),
        (73, "watch"),
        (74, "watch"),
        (75, "on_target"),
        (76, "on_target"),
        (80, "on_target"),
        (85, "on_target"),
        (90, "on_target"),
        (95, "on_target"),
        (99, "on_target"),
        (100, "on_target"),
    ],
)
def test_generated_capacity_factor_bands(seeded: Runner, percent: int, classification: str) -> None:
    make_plant(seeded)
    electric = MARCH_MAX_KWH * percent // 100
    # A zero-electric period still needs heat to be a record at all.
    add_output(
        seeded,
        "OUT-01",
        electric_kwh=str(electric),
        heat_kwh="7440" if percent == 0 else "0",
    )
    status, payload = report(seeded)
    plant = entry(payload)
    assert plant["capacity_factor_bp"] == percent * 100
    assert plant["covered_capacity_factor_bp"] == percent * 100
    assert plant["coverage_bp"] == 10_000
    # A zero first half has no decline rate to measure.
    assert plant["decline_bp"] == (None if percent == 0 else 0)
    assert plant["classification"] == classification
    assert plant["shortfall"] is (classification == "shortfall")
    assert status == (1 if classification == "shortfall" else 0)
    if classification == "shortfall":
        assert plant["shortfall_reasons"] == ["capacity_factor_below_minimum"]
    else:
        assert plant["shortfall_reasons"] == []


@pytest.mark.parametrize(
    "first,second",
    [
        (90, 90),
        (90, 85),
        (90, 81),
        (90, 80),
        (80, 72),
        (80, 71),
        (100, 50),
        (100, 99),
        (60, 90),
        (50, 100),
        (75, 60),
        (85, 84),
        (95, 40),
        (40, 40),
    ],
)
def test_generated_decline_pairs(seeded: Runner, first: int, second: int) -> None:
    halves_plant(seeded, "GP-01", first, second)
    status, payload = report(seeded, "--min-capacity-factor-percent 0")
    plant = entry(payload)
    expected = Fraction((first - second) * 10_000, first)
    expected_bp = (
        int(expected + Fraction(1, 2)) if expected >= 0 else -int(-expected + Fraction(1, 2))
    )
    assert plant["first_half_capacity_factor_bp"] == first * 100
    assert plant["second_half_capacity_factor_bp"] == second * 100
    assert plant["decline_bp"] == expected_bp
    if expected_bp > 1000:
        assert plant["classification"] == "shortfall"
        assert plant["shortfall_reasons"] == ["output_decline_above_threshold"]
        assert status == 1
    elif expected_bp > 500:
        assert plant["classification"] == "watch"
        assert status == 0
    else:
        assert plant["classification"] == "on_target"
        assert status == 0


@pytest.mark.parametrize(
    "percents",
    [
        (80,),
        (80, 90),
        (70, 80, 90),
        (60, 70, 80, 90),
        (100, 90, 80, 70, 60),
        (75, 75, 75),
        (85, 85, 70, 70),
        (95, 55, 85, 65, 75, 100),
    ],
)
def test_generated_peer_fleets(seeded: Runner, percents: tuple[int, ...]) -> None:
    codes = []
    for index, percent in enumerate(percents, start=1):
        code = f"GP-{index:02d}"
        codes.append(code)
        march_plant_at(seeded, code, percent)
    _status, payload = report(seeded)
    factors = [percent * 100 for percent in percents]
    for code, factor in zip(codes, factors, strict=True):
        plant = entry(payload, code)
        peers = sorted(f for c, f in zip(codes, factors, strict=True) if c != code)
        if peers:
            middle = len(peers) // 2
            if len(peers) % 2:
                median = peers[middle]
            else:
                median = (peers[middle - 1] + peers[middle] + 1) // 2
            assert plant["peer_median_capacity_factor_bp"] == median, code
            assert plant["peer_delta_bp"] == factor - median, code
        else:
            assert plant["peer_median_capacity_factor_bp"] is None
            assert plant["peer_delta_bp"] is None
        assert plant["peer_count"] == len(peers)
        assert plant["kind_size"] == len(factors)
        assert plant["kind_rank"] == 1 + sum(1 for f in factors if f > factor)
    ordered = sorted(factors)
    middle = len(ordered) // 2
    fleet_median = (
        ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle] + 1) // 2
    )
    assert payload["fleet_median_capacity_factor_bp"] == fleet_median
    assert payload["best_plant"] == codes[factors.index(max(factors))]
    # Ties rank by code, so the worst is the last code at the minimum.
    assert payload["worst_plant"] == codes[len(factors) - 1 - factors[::-1].index(min(factors))]


@pytest.mark.parametrize("days", [1, 2, 3, 7, 14, 28, 30, 31, 60, 90, 180, 365])
def test_generated_window_lengths(seeded: Runner, days: int) -> None:
    make_plant(seeded)
    add_output(
        seeded,
        "OUT-01",
        start="2026-01-01",
        end="2027-01-01",
        electric_kwh=str(365 * 24 * 800),
        heat_kwh="0",
    )
    start = date(2026, 1, 1)
    end = start + timedelta(days=days)
    status, payload, _ = run_window(seeded, start.isoformat(), end.isoformat())
    assert status == 0
    assert payload["window_days"] == days
    assert payload["midpoint"] == (start + timedelta(days=days // 2)).isoformat()
    plant = entry(payload)
    assert plant["covered_days"] == days
    assert plant["coverage_bp"] == 10_000
    assert plant["capacity_factor_bp"] == 8000
    assert plant["electric_wh"] == days * 24 * 800_000
    if days == 1:
        assert plant["first_half_capacity_factor_bp"] is None
        assert plant["second_half_capacity_factor_bp"] == 8000
        assert plant["decline_bp"] is None
    else:
        assert plant["first_half_capacity_factor_bp"] == 8000
        assert plant["second_half_capacity_factor_bp"] == 8000
        assert plant["decline_bp"] == 0
    assert plant["classification"] == "on_target"


def test_every_plant_kind_peers_only_within_kind(seeded: Runner) -> None:
    kinds = ["flash", "binary", "dry_steam", "enhanced"]
    for index, kind in enumerate(kinds, start=1):
        march_plant_at(seeded, f"GP-{index}1", 90, kind=kind)
        march_plant_at(seeded, f"GP-{index}2", 70, kind=kind)
    status, payload = report(seeded)
    assert status == 0
    assert payload["plant_count"] == 8
    for index, kind in enumerate(kinds, start=1):
        high = entry(payload, f"GP-{index}1")
        low = entry(payload, f"GP-{index}2")
        assert high["plant_kind"] == kind
        assert high["peer_count"] == 1
        assert high["peer_median_capacity_factor_bp"] == 7000
        assert high["peer_delta_bp"] == 2000
        assert high["kind_rank"] == 1
        assert low["peer_median_capacity_factor_bp"] == 9000
        assert low["peer_delta_bp"] == -2000
        assert low["kind_rank"] == 2
        assert low["kind_size"] == 2


@pytest.mark.parametrize(
    "minimum,status_expected",
    [
        ("0", 0),
        ("50", 0),
        ("69.99", 0),
        ("70", 0),
        ("79.99", 0),
        ("80", 0),
        ("80.01", 1),
        ("85", 1),
        ("100", 1),
    ],
)
def test_generated_minimum_sweep(seeded: Runner, minimum: str, status_expected: int) -> None:
    march_plant_at(seeded, "GP-01", 80)
    status, payload = report(seeded, f"--min-capacity-factor-percent {minimum}")
    assert status == status_expected
    assert entry(payload)["shortfall"] is bool(status_expected)


@pytest.mark.parametrize(
    "threshold,status_expected",
    [
        ("0.01", 1),
        ("5", 1),
        ("10", 1),
        ("22.21", 1),
        ("22.22", 0),
        ("30", 0),
        ("100", 0),
    ],
)
def test_generated_decline_threshold_sweep(
    seeded: Runner, threshold: str, status_expected: int
) -> None:
    halves_plant(seeded, "GP-01", 90, 70)
    status, _payload = report(seeded, f"--decline-threshold-percent {threshold}")
    assert status == status_expected


def test_large_mixed_fleet_table(seeded: Runner) -> None:
    # (code, kind, March CF percent, classification)
    rows = [
        ("GP-01", "flash", 95, "on_target"),
        ("GP-02", "flash", 88, "on_target"),
        ("GP-03", "flash", 76, "on_target"),
        ("GP-04", "flash", 74, "watch"),
        ("GP-05", "flash", 71, "watch"),
        ("GP-06", "flash", 69, "shortfall"),
        ("GP-07", "binary", 92, "on_target"),
        ("GP-08", "binary", 81, "on_target"),
        ("GP-09", "binary", 73, "watch"),
        ("GP-10", "binary", 66, "shortfall"),
        ("GP-11", "dry_steam", 98, "on_target"),
        ("GP-12", "dry_steam", 84, "on_target"),
        ("GP-13", "dry_steam", 72, "watch"),
        ("GP-14", "dry_steam", 58, "shortfall"),
        ("GP-15", "enhanced", 90, "on_target"),
        ("GP-16", "enhanced", 79, "on_target"),
        ("GP-17", "enhanced", 70, "watch"),
        ("GP-18", "enhanced", 64, "shortfall"),
        ("GP-19", "enhanced", 45, "shortfall"),
        ("GP-20", "flash", 100, "on_target"),
    ]
    for code, kind, percent, _classification in rows:
        march_plant_at(seeded, code, percent, kind=kind)
    status, payload = report(seeded)
    assert status == 1
    assert payload["plant_count"] == 20
    assert payload["judged_count"] == 20
    assert payload["on_target_count"] == 10
    assert payload["watch_count"] == 5
    assert payload["shortfall_count"] == 5
    assert payload["shortfall_plants"] == ["GP-06", "GP-10", "GP-14", "GP-18", "GP-19"]
    assert payload["best_plant"] == "GP-20"
    assert payload["worst_plant"] == "GP-19"
    for code, kind, percent, classification in rows:
        plant = entry(payload, code)
        assert plant["plant_kind"] == kind, code
        assert plant["capacity_factor_bp"] == percent * 100, code
        assert plant["classification"] == classification, code
        assert plant["electric_wh"] == MARCH_MAX_KWH * percent * 10, code
        assert plant["coverage_bp"] == 10_000, code
        assert plant["decline_bp"] == 0, code
        assert plant["shortfall"] is (classification == "shortfall"), code
    # Flash cohort: 100, 95, 88, 76, 74, 71, 69.
    assert entry(payload, "GP-20")["kind_rank"] == 1
    assert entry(payload, "GP-20")["kind_size"] == 7
    assert entry(payload, "GP-20")["peer_median_capacity_factor_bp"] == 7500
    assert entry(payload, "GP-06")["kind_rank"] == 7
    assert entry(payload, "GP-06")["peer_median_capacity_factor_bp"] == 8200
    assert entry(payload, "GP-06")["peer_delta_bp"] == -1300
    # Enhanced cohort: 90, 79, 70, 64, 45.
    assert entry(payload, "GP-15")["peer_median_capacity_factor_bp"] == 6700
    assert entry(payload, "GP-19")["peer_median_capacity_factor_bp"] == 7450
    assert entry(payload, "GP-19")["peer_delta_bp"] == -2950


def test_proration_offset_table(seeded: Runner) -> None:
    # (code, period start, period end, electric kWh at 80% of period)
    rows = [
        ("GP-01", "2026-02-01", "2026-03-03", 576000),
        ("GP-02", "2026-02-08", "2026-03-10", 576000),
        ("GP-03", "2026-02-15", "2026-03-17", 576000),
        ("GP-04", "2026-02-22", "2026-03-24", 576000),
        ("GP-05", "2026-03-01", "2026-03-31", 576000),
        ("GP-06", "2026-03-08", "2026-04-07", 576000),
        ("GP-07", "2026-03-15", "2026-04-14", 576000),
        ("GP-08", "2026-03-22", "2026-04-21", 576000),
        ("GP-09", "2026-03-29", "2026-04-28", 576000),
        ("GP-10", "2026-01-15", "2026-04-15", 1728000),
        ("GP-11", "2026-02-25", "2026-04-05", 748800),
        ("GP-12", "2026-03-01", "2026-04-01", 595200),
    ]
    window_start, window_end = date(2026, 3, 1), date(2026, 4, 1)
    for code, start, end, electric in rows:
        make_plant(seeded, code)
        add_output(
            seeded,
            f"OUT-{code}",
            code,
            start=start,
            end=end,
            electric_kwh=str(electric),
            heat_kwh="0",
        )
    _status, payload = report(seeded, "--min-capacity-factor-percent 0")
    for code, start, end, electric in rows:
        rec_start, rec_end = date.fromisoformat(start), date.fromisoformat(end)
        period_days = (rec_end - rec_start).days
        overlap = (min(rec_end, window_end) - max(rec_start, window_start)).days
        plant = entry(payload, code)
        assert plant["covered_days"] == overlap, code
        expected_wh = Fraction(electric * 1000 * overlap, period_days)
        assert plant["electric_wh"] == int(expected_wh + Fraction(1, 2)), code
        # Every record ran at 80% while covered, whatever the overlap.
        assert plant["covered_capacity_factor_bp"] == 8000, code
        expected_cf = Fraction(8000 * overlap, 31)
        assert plant["capacity_factor_bp"] == int(expected_cf + Fraction(1, 2)), code
        expected_coverage = Fraction(overlap * 10_000, 31)
        assert plant["coverage_bp"] == int(expected_coverage + Fraction(1, 2)), code


def test_rated_size_table(seeded: Runner) -> None:
    # (code, rated kW, thermal kW, March electric kWh at 80%)
    rows = [
        ("GP-01", "100", "800", 59520),
        ("GP-02", "250", "2000", 148800),
        ("GP-03", "500", "4000", 297600),
        ("GP-04", "1000", "8000", 595200),
        ("GP-05", "2000", "16000", 1190400),
        ("GP-06", "5000", "40000", 2976000),
        ("GP-07", "10000", "80000", 5952000),
        ("GP-08", "333", "2664", 198201.6),
    ]
    for code, rated, thermal, electric in rows:
        make_plant(seeded, code, rated_kw=rated, thermal_kw=thermal)
        add_output(
            seeded,
            f"OUT-{code}",
            code,
            electric_kwh=str(electric),
            heat_kwh=str(electric),
        )
    status, payload = report(seeded)
    assert status == 0
    for code, rated, thermal, _electric in rows:
        plant = entry(payload, code)
        assert plant["rated_power_w"] == int(rated) * 1000, code
        assert plant["thermal_capacity_w"] == int(thermal) * 1000, code
        assert plant["capacity_factor_bp"] == 8000, code
        # Heat equal to electric against 8x thermal capacity: 10%.
        assert plant["thermal_factor_bp"] == 1000, code
        assert plant["classification"] == "on_target", code
        assert plant["peer_delta_bp"] == 0, code
    assert payload["fleet_capacity_factor_bp"] == 8000
    assert payload["fleet_median_capacity_factor_bp"] == 8000


def test_heat_factor_table(seeded: Runner) -> None:
    # (code, heat kWh, expected thermal factor bp); electric fixed 80%.
    rows = [
        ("GP-01", "0", 0),
        ("GP-02", "595200", 1000),
        ("GP-03", "1190400", 2000),
        ("GP-04", "1785600", 3000),
        ("GP-05", "2976000", 5000),
        ("GP-06", "4166400", 7000),
        ("GP-07", "5952000", 10000),
        ("GP-08", "297600", 500),
    ]
    for code, heat, _factor in rows:
        make_plant(seeded, code)
        add_output(seeded, f"OUT-{code}", code, electric_kwh="595200", heat_kwh=heat)
    status, payload = report(seeded)
    assert status == 0
    for code, heat, factor in rows:
        plant = entry(payload, code)
        assert plant["heat_wh"] == int(heat) * 1000, code
        assert plant["thermal_factor_bp"] == factor, code
        assert plant["capacity_factor_bp"] == 8000, code
        # Heat never rescues or sinks the electric judgement.
        assert plant["classification"] == "on_target", code


def test_threshold_combination_table(seeded: Runner) -> None:
    halves_plant(seeded, "GP-01", 90, 70)  # CF 7968 bp, decline 2222 bp
    # (minimum percent, decline threshold percent, expected status)
    rows = [
        ("0", "100", 0),
        ("0", "22.22", 0),
        ("0", "22.21", 1),
        ("50", "30", 0),
        ("70", "30", 0),
        ("79.68", "30", 0),
        ("79.69", "30", 1),
        ("80", "30", 1),
        ("80", "10", 1),
        ("70", "10", 1),
        ("90", "100", 1),
        ("100", "100", 1),
        ("79.68", "22.22", 0),
        ("79.68", "22.21", 1),
        ("79.69", "22.22", 1),
        ("60", "25", 0),
        ("60", "20", 1),
        ("75", "23", 0),
        ("75", "22", 1),
        ("10", "1", 1),
    ]
    for minimum, threshold, expected in rows:
        status, payload = report(
            seeded,
            f"--min-capacity-factor-percent {minimum}" f" --decline-threshold-percent {threshold}",
        )
        assert status == expected, (minimum, threshold)
        plant = entry(payload)
        assert plant["capacity_factor_bp"] == 7968
        assert plant["decline_bp"] == 2222
        assert plant["shortfall"] is bool(expected)
        reasons = plant["shortfall_reasons"]
        assert ("capacity_factor_below_minimum" in reasons) is (
            Decimal(minimum) > Decimal("79.68")
        ), (minimum, threshold)
        assert ("output_decline_above_threshold" in reasons) is (
            Decimal(threshold) < Decimal("22.22")
        ), (minimum, threshold)


def test_window_sweep_table(seeded: Runner) -> None:
    make_plant(seeded)
    add_output(
        seeded,
        "OUT-01",
        start="2026-01-01",
        end="2027-01-01",
        electric_kwh=str(365 * 24 * 800),
        heat_kwh=str(365 * 24 * 1600),
    )
    # (from, to, window days)
    rows = [
        ("2026-01-01", "2026-02-01", 31),
        ("2026-02-01", "2026-03-01", 28),
        ("2026-03-01", "2026-04-01", 31),
        ("2026-04-01", "2026-05-01", 30),
        ("2026-05-01", "2026-06-01", 31),
        ("2026-06-01", "2026-07-01", 30),
        ("2026-07-01", "2026-08-01", 31),
        ("2026-08-01", "2026-09-01", 31),
        ("2026-09-01", "2026-10-01", 30),
        ("2026-10-01", "2026-11-01", 31),
        ("2026-11-01", "2026-12-01", 30),
        ("2026-12-01", "2027-01-01", 31),
        ("2026-01-01", "2026-04-01", 90),
        ("2026-04-01", "2026-07-01", 91),
        ("2026-07-01", "2026-10-01", 92),
        ("2026-10-01", "2027-01-01", 92),
        ("2026-01-01", "2026-07-01", 181),
        ("2026-07-01", "2027-01-01", 184),
        ("2026-01-01", "2027-01-01", 365),
        ("2026-06-15", "2026-06-16", 1),
        ("2026-06-15", "2026-06-17", 2),
        ("2026-06-15", "2026-06-22", 7),
    ]
    for start, end, days in rows:
        status, payload, _ = run_window(seeded, start, end)
        assert status == 0, (start, end)
        assert payload["from"] == start
        assert payload["to"] == end
        assert payload["window_days"] == days
        plant = entry(payload)
        assert plant["capacity_factor_bp"] == 8000, (start, end)
        assert plant["thermal_factor_bp"] == 2000, (start, end)
        assert plant["covered_days"] == days, (start, end)
        assert plant["electric_wh"] == days * 24 * 800_000, (start, end)
        assert plant["heat_wh"] == days * 24 * 1_600_000, (start, end)
        assert plant["classification"] == "on_target", (start, end)


def test_status_table(seeded: Runner) -> None:
    # (code, March CF percent, final status, judged, classification)
    rows = [
        ("GP-01", 90, "active", True, "on_target"),
        ("GP-02", 50, "active", True, "shortfall"),
        ("GP-03", 50, "suspended", False, "not_judged"),
        ("GP-04", 90, "suspended", False, "not_judged"),
    ]
    for code, percent, final, _judged, _classification in rows:
        march_plant_at(seeded, code, percent)
        if final != "active":
            ok(seeded, f"geoplant status {code} {final}")
    make_plant(seeded, "GP-05", activate=False)
    status, payload = report(seeded)
    assert status == 1
    assert payload["plant_count"] == 5
    assert payload["judged_count"] == 2
    assert payload["not_judged_count"] == 3
    assert payload["shortfall_plants"] == ["GP-02"]
    for code, percent, final, judged, classification in rows:
        plant = entry(payload, code)
        assert plant["status"] == final, code
        assert plant["judged"] is judged, code
        assert plant["capacity_factor_bp"] == percent * 100, code
        assert plant["classification"] == classification, code
        assert plant["kind_size"] == 2, code
    draft = entry(payload, "GP-05")
    assert draft["status"] == "draft"
    assert draft["judged"] is False
    assert draft["classification"] == "not_judged"
    assert draft["capacity_factor_bp"] == 0
    # Fleet figures cover judged plants only: (90 + 50) / 2.
    assert payload["fleet_capacity_factor_bp"] == 7000
    assert payload["fleet_median_capacity_factor_bp"] == 7000
    assert payload["best_plant"] == "GP-01"
    assert payload["worst_plant"] == "GP-02"


def test_site_fleet_table(seeded: Runner) -> None:
    # (site, code, March CF percent)
    rows = [
        ("SITE-01", "GP-01", 90),
        ("SITE-01", "GP-02", 80),
        ("SITE-02", "GP-03", 70),
        ("SITE-02", "GP-04", 60),
        ("SITE-03", "GP-05", 85),
        ("SITE-03", "GP-06", 75),
        ("SITE-03", "GP-07", 65),
    ]
    for site in ("SITE-02", "SITE-03"):
        ok(seeded, f"site add {site} --name Field{site} --kind hybrid --grid-limit-kw 1000")
    for site, code, percent in rows:
        march_plant_at(seeded, code, percent, site=site)
    status, payload = report(seeded)
    assert status == 1
    assert payload["plant_count"] == 7
    assert payload["shortfall_plants"] == ["GP-04", "GP-07"]
    expected_by_site = {
        "SITE-01": (["GP-01", "GP-02"], 0, 8500),
        "SITE-02": (["GP-03", "GP-04"], 1, 6500),
        "SITE-03": (["GP-05", "GP-06", "GP-07"], 1, 7500),
    }
    for site, (codes, expected_status, fleet_cf) in expected_by_site.items():
        site_status, site_payload = report(seeded, f"--site {site}")
        assert site_status == expected_status, site
        assert [p["plant"] for p in site_payload["plants"]] == codes, site
        assert site_payload["fleet_capacity_factor_bp"] == fleet_cf, site
        assert all(p["site"] == site for p in site_payload["plants"]), site
    for site, code, percent in rows:
        plant = entry(payload, code)
        assert plant["site"] == site, code
        assert plant["capacity_factor_bp"] == percent * 100, code
        # Unfiltered, every flash plant peers against the whole fleet.
        assert plant["peer_count"] == 6, code
        assert plant["kind_size"] == 7, code


def test_decline_and_coverage_combination_table(seeded: Runner) -> None:
    # (code, first-half percent, second-half percent or None for no record)
    rows = [
        ("GP-01", 90, 90),
        ("GP-02", 90, 80),
        ("GP-03", 90, 70),
        ("GP-04", 90, None),
        ("GP-05", 70, 90),
        ("GP-06", 80, 80),
        ("GP-07", 100, 100),
        ("GP-08", 100, 60),
        ("GP-09", 60, 60),
        ("GP-10", 85, 75),
    ]
    for code, first, second in rows:
        make_plant(seeded, code)
        add_output(
            seeded,
            f"OUT-{code}-A",
            code,
            start="2026-03-01",
            end="2026-03-16",
            electric_kwh=str(360_000 * first // 100),
            heat_kwh="0",
        )
        if second is not None:
            add_output(
                seeded,
                f"OUT-{code}-B",
                code,
                start="2026-03-16",
                end="2026-04-01",
                electric_kwh=str(384_000 * second // 100),
                heat_kwh="0",
            )
    _status, payload = report(seeded)
    expected = {
        # code: (capacity factor bp, decline bp, coverage bp, classification)
        "GP-01": (9000, 0, 10000, "on_target"),
        "GP-02": (8484, 1111, 10000, "shortfall"),
        "GP-03": (7968, 2222, 10000, "shortfall"),
        "GP-04": (4355, 10000, 4839, "shortfall"),
        "GP-05": (8032, -2857, 10000, "on_target"),
        "GP-06": (8000, 0, 10000, "on_target"),
        "GP-07": (10000, 0, 10000, "on_target"),
        "GP-08": (7935, 4000, 10000, "shortfall"),
        "GP-09": (6000, 0, 10000, "shortfall"),
        "GP-10": (7984, 1176, 10000, "shortfall"),
    }
    for code, (cf, decline, coverage, classification) in expected.items():
        plant = entry(payload, code)
        assert plant["capacity_factor_bp"] == cf, code
        assert plant["decline_bp"] == decline, code
        assert plant["coverage_bp"] == coverage, code
        assert plant["classification"] == classification, code
    assert payload["shortfall_count"] == 6
    assert payload["on_target_count"] == 4
    assert entry(payload, "GP-04")["confirmed_records"] == 1
    assert entry(payload, "GP-04")["covered_capacity_factor_bp"] == 9000
    assert entry(payload, "GP-09")["shortfall_reasons"] == ["capacity_factor_below_minimum"]
    assert entry(payload, "GP-02")["shortfall_reasons"] == ["output_decline_above_threshold"]


def test_draft_and_void_mix_table(seeded: Runner) -> None:
    make_plant(seeded, "GP-01")
    add_output(seeded, "OUT-01", "GP-01")  # confirmed, 80%
    add_output(
        seeded,
        "OUT-02",
        "GP-01",
        start="2026-04-01",
        end="2026-05-01",
        electric_kwh="576000",
        heat_kwh="0",
        confirm=False,
    )
    make_plant(seeded, "GP-02")
    add_output(seeded, "OUT-03", "GP-02", confirm=False)  # draft in window
    make_plant(seeded, "GP-03")
    add_output(seeded, "OUT-04", "GP-03", confirm=False)
    ok(seeded, "geooutput status OUT-04 void")
    make_plant(seeded, "GP-04")
    add_output(
        seeded,
        "OUT-05",
        "GP-04",
        start="2026-02-01",
        end="2026-03-01",
        electric_kwh="537600",
        heat_kwh="0",
        confirm=False,
    )
    status, payload = report(seeded)
    assert status == 1
    expected = {
        # code: (confirmed, drafts overlapping, capacity factor bp)
        "GP-01": (1, 0, 8000),
        "GP-02": (0, 1, 0),
        "GP-03": (0, 0, 0),
        "GP-04": (0, 0, 0),
    }
    for code, (confirmed, drafts, cf) in expected.items():
        plant = entry(payload, code)
        assert plant["confirmed_records"] == confirmed, code
        assert plant["draft_overlapping_records"] == drafts, code
        assert plant["capacity_factor_bp"] == cf, code
    assert payload["shortfall_plants"] == ["GP-02", "GP-03", "GP-04"]
    assert entry(payload, "GP-01")["classification"] == "on_target"


def test_exact_decimal_energy_inputs(seeded: Runner) -> None:
    make_plant(seeded)
    add_output(seeded, "OUT-01", electric_kwh="595200.001", heat_kwh="1190400.999")
    status, payload = report(seeded)
    assert status == 0
    plant = entry(payload)
    assert plant["electric_wh"] == 595_200_001
    assert plant["heat_wh"] == 1_190_400_999
    assert plant["electric_kwh"] == "595200.001"
    assert plant["heat_kwh"] == "1190400.999"
    assert plant["capacity_factor_bp"] == 8000
    assert plant["thermal_factor_bp"] == 2000


def test_leap_year_february_window(seeded: Runner) -> None:
    make_plant(seeded)
    # 2028 is a leap year: February has 29 days, nameplate 696,000 kWh.
    add_output(
        seeded,
        "OUT-01",
        start="2028-02-01",
        end="2028-03-01",
        electric_kwh=str(29 * 24 * 800),
        heat_kwh="0",
    )
    status, payload, _ = run_window(seeded, "2028-02-01", "2028-03-01")
    assert status == 0
    assert payload["window_days"] == 29
    assert payload["midpoint"] == "2028-02-15"
    plant = entry(payload)
    assert plant["capacity_factor_bp"] == 8000
    assert plant["covered_days"] == 29
    assert plant["decline_bp"] == 0


def test_window_across_year_boundary(seeded: Runner) -> None:
    make_plant(seeded)
    add_output(
        seeded,
        "OUT-01",
        start="2026-12-15",
        end="2027-01-15",
        electric_kwh=str(31 * 24 * 800),
        heat_kwh="0",
    )
    status, payload, _ = run_window(seeded, "2026-12-01", "2027-02-01")
    assert status == 1
    assert payload["window_days"] == 62
    assert payload["midpoint"] == "2027-01-01"
    plant = entry(payload)
    assert plant["covered_days"] == 31
    assert plant["coverage_bp"] == 5000
    assert plant["capacity_factor_bp"] == 4000
    assert plant["covered_capacity_factor_bp"] == 8000
    assert plant["first_half_capacity_factor_bp"] == 4387
    assert plant["second_half_capacity_factor_bp"] == 3613
    assert plant["decline_bp"] == 1764


def test_single_day_window(seeded: Runner) -> None:
    make_plant(seeded)
    add_output(
        seeded,
        "OUT-01",
        start="2026-03-10",
        end="2026-03-11",
        electric_kwh="19200",
        heat_kwh="38400",
    )
    status, payload, _ = run_window(seeded, "2026-03-10", "2026-03-11")
    assert status == 0
    assert payload["window_days"] == 1
    assert payload["midpoint"] == "2026-03-10"
    plant = entry(payload)
    assert plant["capacity_factor_bp"] == 8000
    assert plant["thermal_factor_bp"] == 2000
    assert plant["first_half_capacity_factor_bp"] is None
    assert plant["second_half_capacity_factor_bp"] == 8000
    assert plant["decline_bp"] is None
    assert plant["classification"] == "on_target"


def test_two_day_window_decline(seeded: Runner) -> None:
    make_plant(seeded)
    add_output(
        seeded,
        "OUT-01",
        start="2026-03-10",
        end="2026-03-11",
        electric_kwh="21600",
        heat_kwh="0",
    )
    add_output(
        seeded,
        "OUT-02",
        start="2026-03-11",
        end="2026-03-12",
        electric_kwh="16800",
        heat_kwh="0",
    )
    status, payload, _ = run_window(seeded, "2026-03-10", "2026-03-12")
    assert status == 1
    assert payload["midpoint"] == "2026-03-11"
    plant = entry(payload)
    assert plant["first_half_capacity_factor_bp"] == 9000
    assert plant["second_half_capacity_factor_bp"] == 7000
    assert plant["decline_bp"] == 2222
    assert plant["capacity_factor_bp"] == 8000
    assert plant["shortfall_reasons"] == ["output_decline_above_threshold"]


def test_help_names_the_leaf(seeded: Runner) -> None:
    with pytest.raises(SystemExit) as excinfo:
        seeded("georeport", "performance", "--help")
    assert excinfo.value.code == 0


def test_monthly_year_table(seeded: Runner) -> None:
    make_plant(seeded)
    # (month start, next month, days, capacity factor percent)
    rows = [
        ("2026-01-01", "2026-02-01", 31, 92),
        ("2026-02-01", "2026-03-01", 28, 90),
        ("2026-03-01", "2026-04-01", 31, 88),
        ("2026-04-01", "2026-05-01", 30, 85),
        ("2026-05-01", "2026-06-01", 31, 82),
        ("2026-06-01", "2026-07-01", 30, 78),
        ("2026-07-01", "2026-08-01", 31, 74),
        ("2026-08-01", "2026-09-01", 31, 71),
        ("2026-09-01", "2026-10-01", 30, 68),
        ("2026-10-01", "2026-11-01", 31, 65),
        ("2026-11-01", "2026-12-01", 30, 62),
        ("2026-12-01", "2027-01-01", 31, 60),
    ]
    for index, (start, end, days, percent) in enumerate(rows, start=1):
        electric = days * 24 * 10 * percent  # kWh at percent of 1000 kW
        add_output(
            seeded,
            f"OUT-{index:02d}",
            start=start,
            end=end,
            electric_kwh=str(electric),
            heat_kwh=str(electric * 2),
        )
    for start, end, days, percent in rows:
        status, payload, _ = run_window(seeded, start, end)
        plant = entry(payload)
        assert payload["window_days"] == days, start
        assert plant["confirmed_records"] == 1, start
        assert plant["capacity_factor_bp"] == percent * 100, start
        assert plant["covered_capacity_factor_bp"] == percent * 100, start
        assert plant["thermal_factor_bp"] == percent * 25, start
        assert plant["coverage_bp"] == 10_000, start
        assert plant["decline_bp"] == 0, start
        assert plant["electric_wh"] == days * 24 * percent * 10_000, start
        if percent < 70:
            assert status == 1, start
            assert plant["classification"] == "shortfall", start
        elif percent < 75:
            assert status == 0, start
            assert plant["classification"] == "watch", start
        else:
            assert status == 0, start
            assert plant["classification"] == "on_target", start
    # The whole year: steady decline from 92% to 60% across halves.
    status, payload, _ = run_window(seeded, "2026-01-01", "2027-01-01")
    assert status == 1
    assert payload["window_days"] == 365
    assert payload["midpoint"] == "2026-07-02"
    plant = entry(payload)
    assert plant["confirmed_records"] == 12
    assert plant["covered_days"] == 365
    assert plant["coverage_bp"] == 10_000
    total_percent_days = sum(days * percent for _s, _e, days, percent in rows)
    expected_cf = Fraction(total_percent_days * 100, 365)
    assert plant["capacity_factor_bp"] == int(expected_cf + Fraction(1, 2))
    assert plant["decline_bp"] is not None
    assert plant["decline_bp"] > 1000
    assert plant["shortfall_reasons"] == ["output_decline_above_threshold"]
    # Quarters decline monotonically too.
    quarters = [
        ("2026-01-01", "2026-04-01"),
        ("2026-04-01", "2026-07-01"),
        ("2026-07-01", "2026-10-01"),
        ("2026-10-01", "2027-01-01"),
    ]
    quarter_factors = []
    for start, end in quarters:
        _status, payload, _ = run_window(seeded, start, end)
        quarter_factors.append(entry(payload)["capacity_factor_bp"])
    assert quarter_factors == sorted(quarter_factors, reverse=True)
    assert len(set(quarter_factors)) == 4


def test_peer_rank_ladder_table(seeded: Runner) -> None:
    # Twelve flash plants, CF from 100% down in 3-point steps.
    rows = [(f"GP-{index:02d}", 103 - 3 * index) for index in range(1, 13)]
    for code, percent in rows:
        march_plant_at(seeded, code, percent)
    status, payload = report(seeded)
    assert status == 1
    assert payload["plant_count"] == 12
    assert payload["best_plant"] == "GP-01"
    assert payload["worst_plant"] == "GP-12"
    for index, (code, percent) in enumerate(rows, start=1):
        plant = entry(payload, code)
        assert plant["capacity_factor_bp"] == percent * 100, code
        assert plant["kind_rank"] == index, code
        assert plant["kind_size"] == 12, code
        assert plant["peer_count"] == 11, code
        peers = sorted(p * 100 for c, p in rows if c != code)
        assert plant["peer_median_capacity_factor_bp"] == peers[5], code
        assert plant["peer_delta_bp"] == percent * 100 - peers[5], code
    # Median of 100,97,...,67 is the mean of 85 and 82.
    assert payload["fleet_median_capacity_factor_bp"] == 8350
    assert payload["fleet_capacity_factor_bp"] == 8350
    assert payload["shortfall_plants"] == ["GP-12"]
    assert payload["watch_count"] == 2
    assert payload["on_target_count"] == 9


def test_filter_combination_table(seeded: Runner) -> None:
    march_plant_at(seeded, "GP-01", 90)
    march_plant_at(seeded, "GP-02", 60)
    ok(seeded, "site add SITE-02 --name SouthField --kind hybrid --grid-limit-kw 1000")
    march_plant_at(seeded, "GP-03", 80, site="SITE-02", kind="binary")
    march_plant_at(seeded, "GP-04", 50, site="SITE-02", kind="binary")
    # (extra flags, expected plants, expected status)
    rows = [
        ("", ["GP-01", "GP-02", "GP-03", "GP-04"], 1),
        ("--site SITE-01", ["GP-01", "GP-02"], 1),
        ("--site SITE-02", ["GP-03", "GP-04"], 1),
        ("--plant GP-01", ["GP-01"], 0),
        ("--plant GP-02", ["GP-02"], 1),
        ("--plant GP-03", ["GP-03"], 0),
        ("--plant GP-04", ["GP-04"], 1),
        ("--site SITE-01 --plant GP-01", ["GP-01"], 0),
        ("--site SITE-01 --plant GP-02", ["GP-02"], 1),
        ("--site SITE-02 --plant GP-03", ["GP-03"], 0),
        ("--site SITE-02 --plant GP-04", ["GP-04"], 1),
        ("--site SITE-01 --plant GP-03", [], 0),
        ("--site SITE-02 --plant GP-01", [], 0),
        ("--min-capacity-factor-percent 0", ["GP-01", "GP-02", "GP-03", "GP-04"], 0),
        ("--min-capacity-factor-percent 95", ["GP-01", "GP-02", "GP-03", "GP-04"], 1),
        ("--site SITE-01 --min-capacity-factor-percent 0", ["GP-01", "GP-02"], 0),
        ("--site SITE-02 --min-capacity-factor-percent 0", ["GP-03", "GP-04"], 0),
        ("--plant GP-02 --min-capacity-factor-percent 60", ["GP-02"], 0),
        ("--plant GP-02 --min-capacity-factor-percent 60.01", ["GP-02"], 1),
        ("--decline-threshold-percent 0.01", ["GP-01", "GP-02", "GP-03", "GP-04"], 1),
    ]
    for extra, codes, expected_status in rows:
        status, payload = report(seeded, extra)
        assert status == expected_status, extra
        assert [p["plant"] for p in payload["plants"]] == codes, extra
        assert payload["plant_count"] == len(codes), extra
        assert payload["has_shortfall"] is bool(expected_status), extra
        assert payload["shortfall_count"] == len(payload["shortfall_plants"]), extra
    # Kind peers stay inside the filtered fleet.
    _status, payload = report(seeded, "--site SITE-02")
    assert entry(payload, "GP-03")["peer_median_capacity_factor_bp"] == 5000
    assert entry(payload, "GP-04")["peer_median_capacity_factor_bp"] == 8000
    _status, payload = report(seeded)
    assert entry(payload, "GP-03")["peer_median_capacity_factor_bp"] == 5000
    assert entry(payload, "GP-01")["peer_median_capacity_factor_bp"] == 6000


def test_payload_key_sets_are_stable(seeded: Runner) -> None:
    march_plant_at(seeded, "GP-01", 80)
    _status, payload = report(seeded)
    assert set(payload) == {
        "from",
        "to",
        "window_days",
        "midpoint",
        "site",
        "plant",
        "min_capacity_factor_bp",
        "decline_threshold_bp",
        "proration",
        "plant_count",
        "judged_count",
        "not_judged_count",
        "on_target_count",
        "watch_count",
        "shortfall_count",
        "has_shortfall",
        "shortfall_plants",
        "fleet_capacity_factor_bp",
        "fleet_median_capacity_factor_bp",
        "best_plant",
        "worst_plant",
        "plants",
    }
    assert set(entry(payload)) == {
        "plant",
        "site",
        "plant_kind",
        "status",
        "judged",
        "rated_power_w",
        "thermal_capacity_w",
        "confirmed_records",
        "draft_overlapping_records",
        "covered_days",
        "coverage_bp",
        "electric_wh",
        "electric_kwh",
        "heat_wh",
        "heat_kwh",
        "capacity_factor_bp",
        "covered_capacity_factor_bp",
        "thermal_factor_bp",
        "first_half_capacity_factor_bp",
        "second_half_capacity_factor_bp",
        "decline_bp",
        "peer_count",
        "peer_median_capacity_factor_bp",
        "peer_delta_bp",
        "kind_rank",
        "kind_size",
        "classification",
        "shortfall",
        "shortfall_reasons",
    }
    # Counts always partition the fleet.
    assert payload["judged_count"] + payload["not_judged_count"] == payload["plant_count"]
    assert (
        payload["on_target_count"]
        + payload["watch_count"]
        + payload["shortfall_count"]
        + payload["not_judged_count"]
        == payload["plant_count"]
    )


def test_watch_band_edges(seeded: Runner) -> None:
    # Watch is the 500 bp band above the minimum: 70%..74.99% here.
    rows = [
        ("GP-01", "520800", 7000, "watch"),
        ("GP-02", "543120", 7300, "watch"),
        ("GP-03", "557925.6", 7499, "watch"),
        ("GP-04", "558000", 7500, "on_target"),
        ("GP-05", "595200", 8000, "on_target"),
    ]
    for code, electric, _cf, _classification in rows:
        make_plant(seeded, code)
        add_output(seeded, f"OUT-{code}", code, electric_kwh=electric, heat_kwh="0")
    status, payload = report(seeded)
    assert status == 0
    assert payload["watch_count"] == 3
    assert payload["on_target_count"] == 2
    for code, _electric, cf, classification in rows:
        plant = entry(payload, code)
        assert plant["capacity_factor_bp"] == cf, code
        assert plant["classification"] == classification, code
        assert plant["shortfall_reasons"] == [], code
    # Raising the minimum into the band turns watch into shortfall.
    status, payload = report(seeded, "--min-capacity-factor-percent 73")
    assert status == 1
    assert payload["shortfall_plants"] == ["GP-01"]
    assert entry(payload, "GP-02")["classification"] == "watch"
    assert entry(payload, "GP-03")["classification"] == "watch"
    assert entry(payload, "GP-04")["classification"] == "watch"
    assert entry(payload, "GP-05")["classification"] == "on_target"
    status, payload = report(seeded, "--min-capacity-factor-percent 65")
    assert status == 0
    assert payload["watch_count"] == 0
    assert payload["on_target_count"] == 5
