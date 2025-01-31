"""Battery arbitrage value: charge cost versus discharge revenue.

Everything is seeded through the CLI entry point (sites, batteries,
import/export tariffs, dispatch plans completed, scheduled or
cancelled), apart from overlapping/invalid tariff rows ``tariff
add`` refuses, placed directly to pin the unpriced handling.  No
metered dispatch energy is stored, so these tests pin the honest
derivation: completed charge plans buy planned grid energy at the
site import tariff, completed discharge plans sell it at the export
tariff, each plan window cut at tariff-validity boundaries and
rounded half-up to whole cents once per plan.  Unpriced energy is
counted, never valued at a guessed rate, and makes the net unknown;
exit 1 is reserved for a battery whose fully priced net is
negative, however profitable the fleet around it.

The default battery is 1000 kWh nameplate / 250 kW.  The canonical
cycle charges 100 kW for 2 h at 90% efficiency (200 kWh bought,
180 kWh stored, SoC 20% -> 38%) and discharges 81 kW for 2 h at
90% (162 kWh sold, 180 kWh drawn, SoC back to 20%): round-trip
efficiency is exactly 81.00%, equivalent cycles 18.00% of a full
cycle, and at 5c/kWh import / 20c/kWh export the net is exactly
3240 - 1000 = 2240 cents, 12444 cents per equivalent cycle.
"""

from __future__ import annotations

import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path

import pytest

from solvara.cli_mutating import MUTATING
from tests.conftest import Runner

FROM, TO = "2026-06-01", "2026-06-30"

_STATUS_PATHS = {
    "planned": (),
    "installed": ("installed",),
    "operating": ("installed", "operating"),
    "maintenance": ("installed", "operating", "maintenance"),
    "faulted": ("installed", "operating", "faulted"),
    "curtailed": ("installed", "operating", "curtailed"),
    "decommissioned": ("installed", "operating", "decommissioned"),
}


def arbitrage(
    run: Runner, from_on: str = FROM, to_on: str = TO, *extra: str
) -> tuple[int, dict, str]:  # type: ignore[type-arg]
    status, payload, text = run("battery", "arbitrage", "--from", from_on, "--to", to_on, *extra)
    report = (
        payload["battery_arbitrage"]
        if isinstance(payload, dict) and "battery_arbitrage" in payload
        else {}
    )
    return status, report, text


def item(report: dict, asset: str = "BAT-01") -> dict:  # type: ignore[type-arg]
    return next(entry for entry in report["batteries"] if entry["asset"] == asset)


def site_row(report: dict, code: str = "SITE-01") -> dict:  # type: ignore[type-arg]
    return next(entry for entry in report["sites"] if entry["site"] == code)


def direction_row(report: dict, direction: str) -> dict:  # type: ignore[type-arg]
    return next(entry for entry in report["by_direction"] if entry["direction"] == direction)


def plan_row(report: dict, code: str) -> dict:  # type: ignore[type-arg]
    return next(entry for entry in report["plans"] if entry["code"] == code)


def add_site(run: Runner, code: str = "SITE-01", *, kind: str = "hybrid") -> None:
    status, payload, _ = run(
        "site", "add", code, "--name", code, "--kind", kind, "--grid-limit-kw", "1000"
    )
    assert status == 0, payload


def add_battery(
    run: Runner,
    code: str = "BAT-01",
    *,
    site: str = "SITE-01",
    rated_kw: str = "250",
    capacity_kwh: str = "1000",
    status: str = "operating",
) -> None:
    rc, payload, _ = run(
        "asset",
        "add",
        code,
        "--site",
        site,
        "--kind",
        "battery",
        "--name",
        code,
        "--rated-kw",
        rated_kw,
        "--capacity-kwh",
        capacity_kwh,
    )
    assert rc == 0, payload
    for step in _STATUS_PATHS[status]:
        assert run("asset", "status", code, step)[0] == 0


def tariff(
    run: Runner,
    code: str,
    *,
    kind: str,
    price: str,
    site: str = "SITE-01",
    valid_from: str = "2026-01-01T00:00:00Z",
    valid_to: str | None = None,
) -> None:
    argv = ["tariff", "add", code, "--site", site, "--kind", kind]
    argv += ["--price-usd-per-kwh", price, "--valid-from", valid_from]
    if valid_to is not None:
        argv += ["--valid-to", valid_to]
    status, payload, _ = run(*argv)
    assert status == 0, payload


def tariffs(
    run: Runner,
    *,
    import_price: str | None = "0.05",
    export_price: str | None = "0.20",
    site: str = "SITE-01",
    prefix: str = "T",
) -> None:
    if import_price is not None:
        tariff(run, f"{prefix}-IMP", kind="import", price=import_price, site=site)
    if export_price is not None:
        tariff(run, f"{prefix}-EXP", kind="export", price=export_price, site=site)


def dispatch(
    run: Runner,
    code: str,
    *,
    asset: str = "BAT-01",
    direction: str = "charge",
    day: str = "2026-06-01",
    hour: int = 0,
    hours: int = 2,
    power_kw: str = "100",
    initial: str = "20",
    final: str | None = "38",
    efficiency: str | None = "90",
    reset: bool = False,
    cancel: bool = False,
) -> dict:  # type: ignore[type-arg]
    """One dispatch plan; completed with ``final``, cancelled, or scheduled."""
    start_day = date.fromisoformat(day)
    end_day = start_day + timedelta(days=(hour + hours) // 24)
    argv = [
        "battery",
        "plan",
        code,
        "--asset",
        asset,
        "--direction",
        direction,
        "--starts-at",
        f"{day}T{hour:02d}:00:00Z",
        "--ends-at",
        f"{end_day.isoformat()}T{(hour + hours) % 24:02d}:00:00Z",
        "--power-kw",
        power_kw,
        "--initial-soc-percent",
        initial,
    ]
    if efficiency is not None:
        argv += ["--efficiency-percent", efficiency]
    if reset:
        argv += ["--soc-reset", "--note", "BMS recalibrated"]
    status, payload, _ = run(*argv)
    assert status == 0, payload
    plan = payload["dispatch_plan"]  # type: ignore[index]
    if cancel:
        assert run("battery", "cancel", code)[0] == 0
    elif final is not None:
        status, payload, _ = run("battery", "complete", code, "--final-soc-percent", final)
        assert status == 0, payload
    return plan  # type: ignore[return-value]


def cycle(
    run: Runner,
    prefix: str = "DP",
    *,
    asset: str = "BAT-01",
    day: str = "2026-06-01",
    scale: int = 1,
) -> None:
    """The canonical 200 kWh in / 162 kWh out cycle, optionally scaled."""
    dispatch(
        run,
        f"{prefix}-C",
        asset=asset,
        direction="charge",
        day=day,
        hour=0,
        power_kw=str(100 * scale),
        initial="20",
        final="38",
    )
    dispatch(
        run,
        f"{prefix}-D",
        asset=asset,
        direction="discharge",
        day=day,
        hour=12,
        power_kw=str(81 * scale),
        initial="38",
        final="20",
    )


def seeded(run: Runner, **tariff_kwargs: object) -> None:
    add_site(run)
    add_battery(run)
    tariffs(run, **tariff_kwargs)  # type: ignore[arg-type]


def insert_tariff(
    db_path: Path,
    code: str,
    *,
    kind: str = "export",
    price_micro: int = 10_000_000,
    valid_from: str = "2026-01-01T00:00:00Z",
    valid_to: str | None = None,
    site: str = "SITE-01",
) -> None:
    """Place a tariff row ``tariff add`` would refuse (overlap/invalid)."""
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA ignore_check_constraints = ON")
        conn.execute(
            "INSERT INTO tariffs(code, site_id, kind, price_micro_cents_per_kwh,"
            " valid_from, valid_to, created_at)"
            " SELECT ?, id, ?, ?, ?, ?, '2026-01-01T00:00:00Z'"
            " FROM sites WHERE code = ?",
            (code, kind, price_micro, valid_from, valid_to, site),
        )


# ---------------------------------------------------------------------------
# The exact cycle: every figure reconciles, nothing is flagged
# ---------------------------------------------------------------------------


def test_exact_cycle_passes_with_full_reconciliation(run: Runner) -> None:
    seeded(run)
    cycle(run)
    status, report, _ = arbitrage(run)
    assert status == 0
    assert report["from"] == FROM
    assert report["to"] == TO
    assert report["site"] is None
    assert report["compliant"] is True
    assert report["attention_required"] is False
    assert report["invalid_tariffs"] == []
    assert report["overlapping_tariffs"] == []
    assert report["losing_batteries"] == []
    assert report["unpriced_plans"] == []
    charge = plan_row(report, "DP-C")
    assert charge["asset"] == "BAT-01"
    assert charge["site"] == "SITE-01"
    assert charge["direction"] == "charge"
    assert charge["status"] == "completed"
    assert charge["starts_at"] == "2026-06-01T00:00:00Z"
    assert charge["ends_at"] == "2026-06-01T02:00:00Z"
    assert charge["duration_seconds"] == 7200
    assert charge["power_w"] == 100_000
    assert charge["power_kw"] == "100.000"
    assert charge["efficiency_bp"] == 9000
    assert charge["efficiency"] == "90.00%"
    assert charge["capacity_wh"] == 1_000_000
    assert charge["energy_wh"] == 200_000
    assert charge["energy_kwh"] == "200.000"
    assert charge["stored_wh"] == 180_000
    assert charge["tariff_kind"] == "import"
    assert charge["tariffs"] == ["T-IMP"]
    assert charge["overlapping_tariffs"] == []
    assert charge["priced_wh"] == 200_000
    assert charge["unpriced_wh"] == 0
    assert charge["fully_priced"] is True
    assert charge["partially_priced"] is False
    assert charge["unpriced"] is False
    assert charge["pricing"] == "fully_priced"
    assert charge["average_price_micro_cents_per_kwh"] == 5_000_000
    assert charge["average_price_usd_per_kwh"] == "0.05"
    assert charge["charge_cost_cents"] == 1000
    assert charge["discharge_revenue_cents"] == 0
    assert charge["net_cents"] == -1000
    assert charge["segments"] == [
        {
            "tariff": "T-IMP",
            "from": "2026-06-01T00:00:00Z",
            "to": "2026-06-01T02:00:00Z",
            "seconds": 7200,
            "watt_seconds": 720_000_000,
            "price_micro_cents_per_kwh": 5_000_000,
            "price_usd_per_kwh": "0.05",
            "priced": True,
            "reason": None,
        }
    ]
    discharge = plan_row(report, "DP-D")
    assert discharge["energy_wh"] == 162_000
    assert discharge["stored_wh"] == -180_000
    assert discharge["tariff_kind"] == "export"
    assert discharge["tariffs"] == ["T-EXP"]
    assert discharge["average_price_micro_cents_per_kwh"] == 20_000_000
    assert discharge["charge_cost_cents"] == 0
    assert discharge["discharge_revenue_cents"] == 3240
    assert discharge["net_cents"] == 3240
    entry = item(report)
    assert entry["site"] == "SITE-01"
    assert entry["status"] == "operating"
    assert entry["capacity_wh"] == 1_000_000
    assert entry["capacity_kwh"] == "1000.000"
    assert entry["rated_power_w"] == 250_000
    assert entry["rated_kw"] == "250.000"
    assert entry["plans"] == entry["completed_plans"] == 2
    assert entry["scheduled_plans"] == entry["cancelled_plans"] == 0
    assert entry["completed_charge_plans"] == 1
    assert entry["completed_discharge_plans"] == 1
    assert entry["charge_wh"] == 200_000
    assert entry["charge_kwh"] == "200.000"
    assert entry["discharge_wh"] == 162_000
    assert entry["discharge_kwh"] == "162.000"
    assert entry["stored_in_wh"] == 180_000
    assert entry["stored_out_wh"] == 180_000
    assert entry["net_stored_wh"] == 0
    assert entry["charge_cost_cents"] == 1000
    assert entry["charge_cost_usd"] == "10.00"
    assert entry["discharge_revenue_cents"] == 3240
    assert entry["discharge_revenue_usd"] == "32.40"
    assert entry["net_cents"] == 2240
    assert entry["net_usd"] == "22.40"
    assert entry["margin_bp"] == 22_400
    assert entry["margin"] == "224.00%"
    assert entry["revenue_cost_ratio_bp"] == 32_400
    assert entry["average_charge_price_micro_cents_per_kwh"] == 5_000_000
    assert entry["average_charge_price_usd_per_kwh"] == "0.05"
    assert entry["average_discharge_price_micro_cents_per_kwh"] == 20_000_000
    assert entry["average_discharge_price_usd_per_kwh"] == "0.2"
    assert entry["price_spread_micro_cents_per_kwh"] == 15_000_000
    assert entry["breakeven_discharge_price_micro_cents_per_kwh"] == 6_172_840
    assert entry["round_trip_efficiency_bp"] == 8100
    assert entry["round_trip_efficiency"] == "81.00%"
    assert entry["charge_efficiency_bp"] == 9000
    assert entry["discharge_efficiency_bp"] == 9000
    assert entry["weighted_plan_efficiency_bp"] == 9000
    assert entry["equivalent_cycles_bp"] == 1800
    assert entry["net_cents_per_cycle"] == 12_444
    assert entry["net_milli_cents_per_discharge_kwh"] == 13_827
    assert entry["fully_priced_plans"] == 2
    assert entry["partially_priced_plans"] == 0
    assert entry["unpriced_plans"] == 0
    assert entry["unpriced_wh"] == 0
    assert entry["completed_duration_seconds"] == 14_400
    assert entry["mean_plan_net_cents"] == 1120
    assert entry["median_plan_net_cents"] == 1120
    assert entry["scheduled_net_cents"] == 0
    assert entry["cancelled_energy_wh"] == 0
    assert entry["assessed"] is True
    assert entry["net_known"] is True
    assert entry["priced_net_negative"] is False
    assert entry["negative_net"] is False
    assert entry["break_even"] is False
    assert entry["inventory_build"] is False
    assert entry["inventory_draw"] is False
    assert entry["attention_required"] is False
    assert entry["flags"] == []
    assert entry["plan_codes"] == ["DP-C", "DP-D"]
    site = site_row(report)
    assert site["site_kind"] == "hybrid"
    assert site["batteries"] == 1
    assert site["capacity_wh"] == 1_000_000
    assert site["net_cents"] == 2240
    assert site["equivalent_cycles_bp"] == 1800
    assert site["net_cents_per_cycle"] == 12_444
    assert site["negative_assets"] == []
    assert site["assets"] == ["BAT-01"]
    charge_dir = direction_row(report, "charge")
    assert charge_dir["completed_plans"] == 1
    assert charge_dir["charge_cost_cents"] == 1000
    assert charge_dir["net_cents"] == -1000
    assert charge_dir["negative_net"] is False  # charge is negative by construction
    assert charge_dir["attention_required"] is False
    assert charge_dir["equivalent_cycles_bp"] is None
    assert charge_dir["net_cents_per_cycle"] is None
    discharge_dir = direction_row(report, "discharge")
    assert discharge_dir["discharge_revenue_cents"] == 3240
    assert discharge_dir["net_cents"] == 3240
    rollup = report["rollup"]
    assert rollup["batteries"] == 1
    assert rollup["sites"] == 1
    assert rollup["batteries_assessed"] == 1
    assert rollup["batteries_negative_net"] == 0
    assert rollup["sites_negative_net"] == 0
    assert rollup["worst_battery"] == "BAT-01"
    assert rollup["worst_battery_net_cents"] == 2240
    assert rollup["best_battery"] == "BAT-01"
    assert rollup["best_battery_net_cents"] == 2240
    assert rollup["net_cents"] == 2240
    assert rollup["attention_required"] is False
    tariff_rows = {row["tariff"]: row for row in report["tariffs"]}
    assert tariff_rows["T-IMP"]["kind"] == "import"
    assert tariff_rows["T-IMP"]["price_usd_per_kwh"] == "0.05"
    assert tariff_rows["T-IMP"]["invalid"] is False
    assert tariff_rows["T-IMP"]["used_plans"] == 1
    assert tariff_rows["T-IMP"]["used_watt_seconds"] == 720_000_000
    assert tariff_rows["T-EXP"]["used_watt_seconds"] == 81_000 * 7200
    assert "fails_on" in report["rules"]
    assert "unpriced" in report["rules"]


def test_no_private_intermediates_leak_into_payload(run: Runner) -> None:
    seeded(run)
    cycle(run)
    _status, report, _ = arbitrage(run)

    def walk(value: object) -> None:
        if isinstance(value, dict):
            assert not any(key.startswith("_") for key in value)
            for nested in value.values():
                walk(nested)
        elif isinstance(value, list):
            for nested in value:
                walk(nested)

    walk(report)


# ---------------------------------------------------------------------------
# Negative net: the gate, dilution, break-even, inventory imbalance
# ---------------------------------------------------------------------------


def test_negative_net_exits_one_and_names_the_battery(run: Runner) -> None:
    seeded(run, import_price="0.20", export_price="0.05")
    cycle(run)
    status, report, _text = arbitrage(run)
    assert status == 1
    assert report["compliant"] is False
    assert report["attention_required"] is True
    entry = item(report)
    assert entry["charge_cost_cents"] == 4000
    assert entry["discharge_revenue_cents"] == 810
    assert entry["net_cents"] == -3190
    assert entry["net_usd"] == "-31.90"
    assert entry["margin_bp"] == -7975
    assert entry["net_cents_per_cycle"] == -17_722
    assert entry["negative_net"] is True
    assert entry["attention_required"] is True
    assert "negative_net" in entry["flags"]
    assert [row["asset"] for row in report["losing_batteries"]] == ["BAT-01"]
    assert report["losing_batteries"][0]["net_cents"] == -3190
    assert report["rollup"]["batteries_negative_net"] == 1
    assert report["rollup"]["sites_negative_net"] == 1
    assert site_row(report)["negative_assets"] == ["BAT-01"]
    assert site_row(report)["negative_net"] is True
    # Text rendering is checked through the non-JSON entry point.
    status, _payload, text = run("battery", "arbitrage", "--from", FROM, "--to", TO, as_json=False)
    assert status == 1
    assert "losing BAT-01 at SITE-01" in text
    assert "ATTENTION REQUIRED" in text
    assert "-31.90" in text


def test_profitable_fleet_cannot_dilute_a_losing_battery(run: Runner) -> None:
    seeded(run)  # SITE-01 / BAT-01: the profitable canonical cycle
    cycle(run)
    add_site(run, "SITE-02", kind="storage")
    add_battery(run, "BAT-02", site="SITE-02")
    tariffs(run, import_price="0.20", export_price="0.05", site="SITE-02", prefix="U")
    cycle(run, "DQ", asset="BAT-02")
    status, report, _ = arbitrage(run)
    assert status == 1
    assert report["rollup"]["net_cents"] == 2240 - 3190
    assert report["rollup"]["attention_required"] is True
    assert item(report, "BAT-01")["negative_net"] is False
    assert item(report, "BAT-02")["negative_net"] is True
    assert report["rollup"]["worst_battery"] == "BAT-02"
    assert report["rollup"]["best_battery"] == "BAT-01"
    # Scoped to the profitable site alone, the same fleet passes.
    status, report, _ = arbitrage(run, FROM, TO, "--site", "SITE-01")
    assert status == 0
    assert report["site"] == "SITE-01"
    assert [row["asset"] for row in report["batteries"]] == ["BAT-01"]
    assert report["rollup"]["net_cents"] == 2240


def test_losing_battery_inside_profitable_fleet_still_fails(run: Runner) -> None:
    seeded(run)
    cycle(run, scale=1)
    cycle(run, "DQ", day="2026-06-02")
    add_site(run, "SITE-02", kind="storage")
    add_battery(run, "BAT-02", site="SITE-02")
    tariffs(run, import_price="0.20", export_price="0.05", site="SITE-02", prefix="U")
    cycle(run, "DR", asset="BAT-02")
    status, report, _ = arbitrage(run)
    assert report["rollup"]["net_cents"] == 4480 - 3190
    assert report["rollup"]["net_cents"] > 0
    assert status == 1


def test_exact_break_even_passes(run: Runner) -> None:
    # 200 kWh at 8.1c = 162 kWh at 10c = 1620 cents exactly.
    seeded(run, import_price="0.081", export_price="0.10")
    cycle(run)
    status, report, _ = arbitrage(run)
    assert status == 0
    entry = item(report)
    assert entry["charge_cost_cents"] == 1620
    assert entry["discharge_revenue_cents"] == 1620
    assert entry["net_cents"] == 0
    assert entry["break_even"] is True
    assert entry["negative_net"] is False
    assert entry["margin_bp"] == 0
    assert entry["net_cents_per_cycle"] == 0
    assert "break_even" in entry["flags"]
    assert report["losing_batteries"] == []


def test_charge_only_window_is_inventory_build_and_negative(run: Runner) -> None:
    seeded(run)
    dispatch(run, "DP-C")
    status, report, _ = arbitrage(run)
    assert status == 1
    entry = item(report)
    assert entry["net_cents"] == -1000
    assert entry["net_stored_wh"] == 180_000
    assert entry["inventory_build"] is True
    assert entry["round_trip_efficiency_bp"] is None
    assert entry["round_trip_efficiency"] == "n/a"
    assert entry["equivalent_cycles_bp"] == 0
    assert entry["net_cents_per_cycle"] is None
    assert entry["net_milli_cents_per_discharge_kwh"] is None
    assert entry["average_discharge_price_micro_cents_per_kwh"] is None
    assert entry["price_spread_micro_cents_per_kwh"] is None
    assert entry["breakeven_discharge_price_micro_cents_per_kwh"] is None
    assert "no_discharge_plans" in entry["flags"]
    assert "inventory_build" in entry["flags"]


def test_discharge_only_window_is_inventory_draw(run: Runner) -> None:
    seeded(run)
    dispatch(
        run,
        "DP-D",
        direction="discharge",
        power_kw="81",
        initial="38",
        final="20",
    )
    status, report, _ = arbitrage(run)
    assert status == 0
    entry = item(report)
    assert entry["net_cents"] == 3240
    assert entry["net_stored_wh"] == -180_000
    assert entry["inventory_draw"] is True
    assert entry["round_trip_efficiency_bp"] is None
    assert entry["margin_bp"] is None
    assert entry["revenue_cost_ratio_bp"] is None
    assert entry["equivalent_cycles_bp"] == 1800
    assert entry["net_cents_per_cycle"] == 18_000
    assert "no_charge_plans" in entry["flags"]
    assert "inventory_draw" in entry["flags"]


def test_partial_discharge_moves_window_efficiency_not_losses(run: Runner) -> None:
    seeded(run)
    dispatch(run, "DP-C")
    # Discharge half the stored energy: 40.5 kW x 2 h = 81 kWh out.
    dispatch(
        run,
        "DP-D",
        direction="discharge",
        hour=12,
        power_kw="40.5",
        initial="38",
        final="29",
    )
    status, report, _ = arbitrage(run)
    assert status == 0
    entry = item(report)
    assert entry["discharge_wh"] == 81_000
    assert entry["stored_out_wh"] == 90_000
    assert entry["net_stored_wh"] == 90_000
    assert entry["round_trip_efficiency_bp"] == 4050
    assert entry["charge_efficiency_bp"] == 9000
    assert entry["discharge_efficiency_bp"] == 9000
    assert entry["inventory_build"] is True
    assert entry["discharge_revenue_cents"] == 1620
    assert entry["net_cents"] == 620


def test_zero_price_tariffs_break_even_at_zero(run: Runner) -> None:
    seeded(run, import_price="0", export_price="0")
    cycle(run)
    status, report, _ = arbitrage(run)
    assert status == 0
    entry = item(report)
    assert entry["charge_cost_cents"] == 0
    assert entry["discharge_revenue_cents"] == 0
    assert entry["net_cents"] == 0
    assert entry["net_known"] is True
    assert entry["break_even"] is True
    assert entry["average_charge_price_micro_cents_per_kwh"] == 0
    assert entry["price_spread_micro_cents_per_kwh"] == 0
    assert entry["margin_bp"] is None


def test_hundred_percent_efficiency_round_trip(run: Runner) -> None:
    seeded(run)
    dispatch(run, "DP-C", efficiency="100", initial="20", final="40")
    dispatch(
        run,
        "DP-D",
        direction="discharge",
        hour=12,
        efficiency="100",
        initial="40",
        final="20",
    )
    status, report, _ = arbitrage(run)
    assert status == 0
    entry = item(report)
    assert entry["round_trip_efficiency_bp"] == 10_000
    assert entry["weighted_plan_efficiency_bp"] == 10_000
    assert entry["equivalent_cycles_bp"] == 2000
    assert entry["net_cents"] == 4000 - 1000


# ---------------------------------------------------------------------------
# Unpriced energy: unknown net warns, never fails, never guessed
# ---------------------------------------------------------------------------


def test_no_tariffs_at_all_is_unknown_not_zero_value(run: Runner) -> None:
    seeded(run, import_price=None, export_price=None)
    cycle(run)
    status, report, _ = arbitrage(run)
    assert status == 0
    entry = item(report)
    assert entry["charge_cost_cents"] == 0
    assert entry["discharge_revenue_cents"] == 0
    assert entry["net_cents"] == 0
    assert entry["net_known"] is False
    assert entry["negative_net"] is False
    assert entry["break_even"] is False
    assert entry["unpriced_plans"] == 2
    assert entry["unpriced_charge_wh"] == 200_000
    assert entry["unpriced_discharge_wh"] == 162_000
    assert entry["unpriced_wh"] == 362_000
    assert entry["average_charge_price_micro_cents_per_kwh"] is None
    assert "unpriced_plans" in entry["flags"]
    assert [row["code"] for row in report["unpriced_plans"]] == ["DP-C", "DP-D"]
    charge = plan_row(report, "DP-C")
    assert charge["pricing"] == "unpriced"
    assert charge["unpriced"] is True
    assert charge["net_cents"] is None
    assert charge["tariffs"] == []
    assert charge["segments"][0]["reason"] == "no_tariff"
    assert charge["segments"][0]["priced"] is False
    assert report["tariffs"] == []
    assert report["rollup"]["worst_battery"] is None
    assert report["rollup"]["best_battery"] is None


def test_missing_export_tariff_priced_negative_still_warns(run: Runner) -> None:
    seeded(run, export_price=None)
    cycle(run)
    status, report, _ = arbitrage(run)
    assert status == 0
    entry = item(report)
    assert entry["charge_cost_cents"] == 1000
    assert entry["discharge_revenue_cents"] == 0
    assert entry["net_cents"] == -1000
    assert entry["priced_net_negative"] is True
    assert entry["net_known"] is False
    assert entry["negative_net"] is False
    assert "priced_net_negative_unpriced" in entry["flags"]
    assert report["losing_batteries"] == []
    assert [row["code"] for row in report["unpriced_plans"]] == ["DP-D"]


def test_import_tariff_never_prices_a_discharge(run: Runner) -> None:
    seeded(run, export_price=None)
    dispatch(run, "DP-D", direction="discharge", power_kw="81", initial="38", final="20")
    _status, report, _ = arbitrage(run)
    assert plan_row(report, "DP-D")["pricing"] == "unpriced"
    assert item(report)["discharge_revenue_cents"] == 0


def test_tariff_at_another_site_never_prices(run: Runner) -> None:
    add_site(run)
    add_battery(run)
    add_site(run, "SITE-02", kind="storage")
    tariffs(run, site="SITE-02", prefix="U")
    cycle(run)
    status, report, _ = arbitrage(run)
    assert status == 0
    assert item(report)["unpriced_wh"] == 362_000
    assert site_row(report, "SITE-02")["completed_plans"] == 0


def test_partial_validity_prices_only_the_covered_segment(run: Runner) -> None:
    add_site(run)
    add_battery(run)
    # Import tariff starts halfway through the 00:00-02:00 charge.
    tariff(
        run,
        "T-IMP",
        kind="import",
        price="0.05",
        valid_from="2026-06-01T01:00:00Z",
    )
    tariff(run, "T-EXP", kind="export", price="0.20")
    cycle(run)
    status, report, _ = arbitrage(run)
    assert status == 0
    charge = plan_row(report, "DP-C")
    assert charge["pricing"] == "partially_priced"
    assert charge["partially_priced"] is True
    assert charge["priced_wh"] == 100_000
    assert charge["unpriced_wh"] == 100_000
    assert charge["charge_cost_cents"] == 500
    assert [segment["reason"] for segment in charge["segments"]] == ["no_tariff", None]
    assert charge["segments"][0]["to"] == "2026-06-01T01:00:00Z"
    assert charge["segments"][1]["from"] == "2026-06-01T01:00:00Z"
    entry = item(report)
    assert entry["partially_priced_plans"] == 1
    assert entry["net_cents"] == 3240 - 500
    assert entry["net_known"] is False
    assert "partially_priced_plans" in entry["flags"]
    assert [row["code"] for row in report["unpriced_plans"]] == ["DP-C"]


def test_tariff_expiring_mid_plan_leaves_the_tail_unpriced(run: Runner) -> None:
    add_site(run)
    add_battery(run)
    tariff(
        run,
        "T-IMP",
        kind="import",
        price="0.05",
        valid_to="2026-06-01T01:00:00Z",
    )
    tariff(run, "T-EXP", kind="export", price="0.20")
    cycle(run)
    _status, report, _ = arbitrage(run)
    charge = plan_row(report, "DP-C")
    assert [segment["reason"] for segment in charge["segments"]] == [None, "no_tariff"]
    assert charge["charge_cost_cents"] == 500
    assert charge["unpriced_wh"] == 100_000


def test_overlapping_tariffs_are_unpriced_and_named(run: Runner, db_path: Path) -> None:
    seeded(run)
    insert_tariff(db_path, "T-EXP-OVERLAP", kind="export", price_micro=30_000_000)
    cycle(run)
    status, report, _ = arbitrage(run)
    assert status == 0
    discharge = plan_row(report, "DP-D")
    assert discharge["pricing"] == "unpriced"
    assert discharge["segments"][0]["reason"] == "overlap"
    assert discharge["overlapping_tariffs"] == ["T-EXP", "T-EXP-OVERLAP"]
    assert report["overlapping_tariffs"] == ["T-EXP", "T-EXP-OVERLAP"]
    assert item(report)["discharge_revenue_cents"] == 0
    assert item(report)["net_known"] is False
    status, _payload, text = run("battery", "arbitrage", "--from", FROM, "--to", TO, as_json=False)
    assert status == 0
    assert "overlapping tariffs: T-EXP, T-EXP-OVERLAP" in text
    assert "unpriced DP-D" in text


def test_invalid_tariff_is_named_and_ignored(run: Runner, db_path: Path) -> None:
    seeded(run)
    insert_tariff(
        db_path,
        "T-EXP-INVALID",
        kind="export",
        valid_from="2026-06-01T12:00:00Z",
        valid_to="2026-06-01T06:00:00Z",
    )
    cycle(run)
    status, report, _ = arbitrage(run)
    assert status == 0
    assert report["invalid_tariffs"] == ["T-EXP-INVALID"]
    assert item(report)["net_cents"] == 2240
    rows = {row["tariff"]: row for row in report["tariffs"]}
    assert rows["T-EXP-INVALID"]["invalid"] is True
    assert rows["T-EXP-INVALID"]["used_plans"] == 0
    status, _payload, text = run("battery", "arbitrage", "--from", FROM, "--to", TO, as_json=False)
    assert "invalid tariffs: T-EXP-INVALID" in text


# ---------------------------------------------------------------------------
# Tariff boundaries inside a plan window
# ---------------------------------------------------------------------------


def test_tariff_change_mid_plan_prices_each_side(run: Runner) -> None:
    add_site(run)
    add_battery(run)
    tariff(
        run,
        "T-IMP-A",
        kind="import",
        price="0.04",
        valid_to="2026-06-01T01:00:00Z",
    )
    tariff(
        run,
        "T-IMP-B",
        kind="import",
        price="0.08",
        valid_from="2026-06-01T01:00:00Z",
    )
    tariff(run, "T-EXP", kind="export", price="0.20")
    cycle(run)
    status, report, _ = arbitrage(run)
    assert status == 0
    charge = plan_row(report, "DP-C")
    assert charge["tariffs"] == ["T-IMP-A", "T-IMP-B"]
    assert [segment["tariff"] for segment in charge["segments"]] == [
        "T-IMP-A",
        "T-IMP-B",
    ]
    # 100 kWh at 4c plus 100 kWh at 8c.
    assert charge["charge_cost_cents"] == 1200
    assert charge["average_price_micro_cents_per_kwh"] == 6_000_000
    assert charge["average_price_usd_per_kwh"] == "0.06"
    assert item(report)["net_cents"] == 3240 - 1200
    rows = {row["tariff"]: row for row in report["tariffs"]}
    assert rows["T-IMP-A"]["used_watt_seconds"] == 100_000 * 3600
    assert rows["T-IMP-B"]["used_watt_seconds"] == 100_000 * 3600


def test_tariff_boundary_exactly_at_plan_edges(run: Runner) -> None:
    add_site(run)
    add_battery(run)
    # Abutting tariffs: one ends as the charge starts, the covering
    # one ends exactly as the charge ends.  Neither edge is a gap
    # or an overlap (validity is half-open).
    tariff(
        run,
        "T-IMP-BEFORE",
        kind="import",
        price="0.99",
        valid_to="2026-06-01T00:00:00Z",
    )
    tariff(
        run,
        "T-IMP",
        kind="import",
        price="0.05",
        valid_from="2026-06-01T00:00:00Z",
        valid_to="2026-06-01T02:00:00Z",
    )
    tariff(run, "T-EXP", kind="export", price="0.20")
    cycle(run)
    _status, report, _ = arbitrage(run)
    charge = plan_row(report, "DP-C")
    assert charge["fully_priced"] is True
    assert charge["tariffs"] == ["T-IMP"]
    assert charge["charge_cost_cents"] == 1000
    assert len(charge["segments"]) == 1


def test_segment_rounding_is_once_per_plan_not_per_segment(run: Runner) -> None:
    add_site(run)
    add_battery(run)
    # 1 kW for 2 h; each hour is 1 kWh at 0.25c = a quarter cent.
    # Per-segment rounding would lose both quarters (0 + 0); the
    # plan total is exactly half a cent and rounds half-up to 1.
    tariff(
        run,
        "T-IMP-A",
        kind="import",
        price="0.0025",
        valid_to="2026-06-01T01:00:00Z",
    )
    tariff(
        run,
        "T-IMP-B",
        kind="import",
        price="0.0025",
        valid_from="2026-06-01T01:00:00Z",
    )
    dispatch(
        run,
        "DP-C",
        power_kw="1",
        efficiency="100",
        initial="20",
        final="20.2",
    )
    status, report, _ = arbitrage(run)
    assert status == 1  # charge-only: the 1-cent cost is the net
    assert plan_row(report, "DP-C")["charge_cost_cents"] == 1
    assert len(plan_row(report, "DP-C")["segments"]) == 2


def test_half_cent_plan_rounds_half_up_per_plan(run: Runner) -> None:
    seeded(run, import_price="0.005", export_price=None)
    # Two 1 kWh charges at half a cent each: each plan rounds to
    # 1 cent, so the battery pays 2, not the aggregate-exact 1.
    dispatch(
        run,
        "DP-A",
        hours=1,
        power_kw="1",
        efficiency="100",
        initial="20",
        final="20.1",
    )
    dispatch(
        run,
        "DP-B",
        hour=2,
        hours=1,
        power_kw="1",
        efficiency="100",
        initial="20.1",
        final="20.2",
    )
    _status, report, _ = arbitrage(run)
    assert plan_row(report, "DP-A")["charge_cost_cents"] == 1
    assert plan_row(report, "DP-B")["charge_cost_cents"] == 1
    assert item(report)["charge_cost_cents"] == 2


# ---------------------------------------------------------------------------
# Scheduled pipeline and cancelled plans never enter the realised net
# ---------------------------------------------------------------------------


def test_scheduled_pipeline_priced_separately_and_never_gates(run: Runner) -> None:
    seeded(run, import_price="0.20", export_price="0.05")
    # A scheduled losing cycle: priced as pipeline, exit stays 0.
    dispatch(run, "DP-C", final=None)
    dispatch(
        run,
        "DP-D",
        direction="discharge",
        hour=12,
        power_kw="81",
        initial="38",
        final=None,
    )
    status, report, _ = arbitrage(run)
    assert status == 0
    entry = item(report)
    assert entry["completed_plans"] == 0
    assert entry["scheduled_plans"] == 2
    assert entry["net_cents"] == 0
    assert entry["assessed"] is False
    assert entry["scheduled_charge_wh"] == 200_000
    assert entry["scheduled_discharge_wh"] == 162_000
    assert entry["scheduled_charge_cost_cents"] == 4000
    assert entry["scheduled_discharge_revenue_cents"] == 810
    assert entry["scheduled_net_cents"] == -3190
    assert entry["scheduled_unpriced_wh"] == 0
    assert "scheduled_pipeline" in entry["flags"]
    assert "no_completed_plans" in entry["flags"]
    assert [row["code"] for row in report["scheduled_plans"]] == ["DP-C", "DP-D"]
    assert report["scheduled_plans"][0]["net_cents"] == -4000
    assert [row["asset"] for row in report["no_completed_plans"]] == ["BAT-01"]
    status, _payload, text = run("battery", "arbitrage", "--from", FROM, "--to", TO, as_json=False)
    assert status == 0
    assert "scheduled DP-C" in text
    assert "no completed plans BAT-01" in text


def test_scheduled_unpriced_pipeline_counts_unpriced_wh(run: Runner) -> None:
    seeded(run, import_price=None, export_price=None)
    dispatch(run, "DP-C", final=None)
    _status, report, _ = arbitrage(run)
    entry = item(report)
    assert entry["scheduled_unpriced_wh"] == 200_000
    assert entry["scheduled_net_cents"] == 0
    assert entry["unpriced_wh"] == 0  # realised unpriced only
    assert report["unpriced_plans"] == []


def test_cancelled_plans_counted_not_priced(run: Runner) -> None:
    seeded(run)
    cycle(run)
    dispatch(
        run,
        "DP-X",
        day="2026-06-02",
        direction="charge",
        initial="20",
        final=None,
        cancel=True,
    )
    status, report, _ = arbitrage(run)
    assert status == 0
    entry = item(report)
    assert entry["cancelled_plans"] == 1
    assert entry["cancelled_energy_wh"] == 200_000
    assert entry["net_cents"] == 2240
    assert "cancelled_plans" in entry["flags"]
    cancelled = plan_row(report, "DP-X")
    assert cancelled["pricing"] == "cancelled"
    assert cancelled["segments"] == []
    assert cancelled["net_cents"] is None
    assert cancelled["fully_priced"] is False
    assert cancelled["unpriced"] is False
    assert [row["code"] for row in report["cancelled_plans"]] == ["DP-X"]
    status, _payload, text = run("battery", "arbitrage", "--from", FROM, "--to", TO, as_json=False)
    assert "cancelled DP-X" in text


def test_completed_plus_scheduled_net_is_realised_only(run: Runner) -> None:
    seeded(run)
    cycle(run)
    dispatch(run, "DP-S", day="2026-06-02", final=None)
    _status, report, _ = arbitrage(run)
    entry = item(report)
    assert entry["net_cents"] == 2240
    assert entry["scheduled_net_cents"] == -1000
    assert report["rollup"]["net_cents"] == 2240
    assert report["rollup"]["scheduled_net_cents"] == -1000


# ---------------------------------------------------------------------------
# Window attribution and scope
# ---------------------------------------------------------------------------


def test_window_attributes_by_start_and_prices_whole_plan(run: Runner) -> None:
    seeded(run)
    # Starts before the window: excluded even though it ends inside.
    dispatch(run, "DP-BEFORE", day="2026-05-31", hour=23, final="38")
    # Starts on the last window day, ends after it: included whole.
    dispatch(
        run,
        "DP-LAST",
        day="2026-06-30",
        hour=23,
        direction="discharge",
        power_kw="81",
        initial="38",
        final="20",
    )
    # Starts after the window: excluded.
    dispatch(run, "DP-AFTER", day="2026-07-01", hour=2, initial="20", final="38")
    status, report, _ = arbitrage(run)
    assert status == 0
    assert [row["code"] for row in report["plans"]] == ["DP-LAST"]
    assert item(report)["discharge_wh"] == 162_000
    assert item(report)["net_cents"] == 3240


def test_single_day_window(run: Runner) -> None:
    seeded(run)
    cycle(run, day="2026-06-15")
    status, report, _ = arbitrage(run, "2026-06-15", "2026-06-15")
    assert status == 0
    assert report["rollup"]["completed_plans"] == 2
    status, report, _ = arbitrage(run, "2026-06-16", "2026-06-16")
    assert status == 0
    assert report["rollup"]["completed_plans"] == 0
    assert report["plans"] == []


def test_plan_crossing_midnight_and_month(run: Runner) -> None:
    seeded(run)
    dispatch(run, "DP-C", day="2026-06-30", hour=23, final="38")
    status, report, _ = arbitrage(run, "2026-06-01", "2026-06-30")
    assert [row["code"] for row in report["plans"]] == ["DP-C"]
    assert plan_row(report, "DP-C")["ends_at"] == "2026-07-01T01:00:00Z"
    assert plan_row(report, "DP-C")["charge_cost_cents"] == 1000
    assert status == 1


def test_empty_database_rolls_up_to_zero(run: Runner) -> None:
    status, report, _ = arbitrage(run)
    assert status == 0
    assert report["plans"] == []
    assert report["batteries"] == []
    assert report["sites"] == []
    assert report["tariffs"] == []
    assert [row["direction"] for row in report["by_direction"]] == [
        "charge",
        "discharge",
    ]
    rollup = report["rollup"]
    assert rollup["batteries"] == 0
    assert rollup["net_cents"] == 0
    assert rollup["net_known"] is False
    assert rollup["round_trip_efficiency_bp"] is None
    assert rollup["equivalent_cycles_bp"] is None
    assert rollup["worst_battery"] is None
    assert report["compliant"] is True
    status, _payload, text = run("battery", "arbitrage", "--from", FROM, "--to", TO, as_json=False)
    assert status == 0
    assert "fleet battery arbitrage" in text
    assert "(none)" in text


def test_empty_site_and_planless_battery_are_included(run: Runner) -> None:
    seeded(run)
    cycle(run)
    add_site(run, "SITE-EMPTY", kind="wind")
    add_battery(run, "BAT-IDLE", capacity_kwh="500", status="installed")
    status, report, _ = arbitrage(run)
    assert status == 0
    empty = site_row(report, "SITE-EMPTY")
    assert empty["batteries"] == 0
    assert empty["capacity_wh"] == 0
    assert empty["net_cents"] == 0
    assert empty["equivalent_cycles_bp"] is None
    idle = item(report, "BAT-IDLE")
    assert idle["status"] == "installed"
    assert idle["plans"] == 0
    assert idle["assessed"] is False
    assert "no_plans" in idle["flags"]
    assert [row["asset"] for row in report["no_completed_plans"]] == ["BAT-IDLE"]
    # Fleet cycles divide by summed nameplate, idle battery included.
    assert report["rollup"]["equivalent_cycles_bp"] == 1200
    assert report["rollup"]["net_cents_per_cycle"] == 18_667


def test_zero_capacity_battery_cycles_are_null(run: Runner, db_path: Path) -> None:
    add_site(run)
    add_battery(run)
    tariffs(run)
    # ``asset add`` refuses a capacity-less battery; zero nameplate
    # is reachable only by direct writes and must not divide by it.
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE assets SET capacity_wh = 0 WHERE code = 'BAT-01'")
    status, report, _ = arbitrage(run)
    assert status == 0
    entry = item(report)
    assert entry["capacity_wh"] == 0
    assert entry["equivalent_cycles_bp"] is None
    assert entry["net_cents_per_cycle"] is None


def test_battery_status_snapshot_is_reported_not_filtered(run: Runner) -> None:
    seeded(run)
    cycle(run)
    assert run("asset", "status", "BAT-01", "maintenance")[0] == 0
    status, report, _ = arbitrage(run)
    assert status == 0
    assert item(report)["status"] == "maintenance"
    assert item(report)["net_cents"] == 2240


def test_site_filter_scopes_plans_tariffs_and_rollups(run: Runner) -> None:
    seeded(run)
    cycle(run)
    add_site(run, "SITE-02", kind="storage")
    add_battery(run, "BAT-02", site="SITE-02")
    tariffs(run, site="SITE-02", prefix="U")
    cycle(run, "DQ", asset="BAT-02")
    status, report, _ = arbitrage(run, FROM, TO, "--site", "SITE-02")
    assert status == 0
    assert [row["site"] for row in report["sites"]] == ["SITE-02"]
    assert [row["code"] for row in report["plans"]] == ["DQ-C", "DQ-D"]
    assert {row["tariff"] for row in report["tariffs"]} == {"U-IMP", "U-EXP"}
    assert report["rollup"]["batteries"] == 1
    assert report["rollup"]["sites"] == 1


def test_unknown_site_is_an_error_not_an_empty_report(run: Runner) -> None:
    seeded(run)
    status, payload, _ = run(
        "battery", "arbitrage", "--from", FROM, "--to", TO, "--site", "SITE-99"
    )
    assert status == 1
    assert payload["error"] == "site_not_found"  # type: ignore[index]


@pytest.mark.parametrize(
    ("argv", "code"),
    [
        (("--from", "2026-06-30", "--to", "2026-06-01"), "bad_period"),
        (("--from", "June", "--to", TO), "bad_date"),
        (("--from", FROM, "--to", "2026-13-01"), "bad_date"),
        (("--from", FROM, "--to", TO, "--site", "site 01"), "bad_code"),
    ],
)
def test_validation_errors(run: Runner, argv: tuple[str, ...], code: str) -> None:
    seeded(run)
    status, payload, _ = run("battery", "arbitrage", *argv)
    assert status == 2
    assert payload["error"] == code  # type: ignore[index]


def test_missing_window_arguments_are_refused(run: Runner) -> None:
    seeded(run)
    for argv in ((), ("--from", FROM), ("--to", TO)):
        with pytest.raises(SystemExit) as excinfo:
            run("battery", "arbitrage", *argv)
        assert excinfo.value.code == 2


def test_last_representable_day_window(run: Runner) -> None:
    seeded(run)
    status, report, _ = arbitrage(run, "9999-12-31", "9999-12-31")
    assert status == 0
    assert report["to"] == "9999-12-31"
    assert report["plans"] == []


# ---------------------------------------------------------------------------
# Multi-battery / multi-site rollups, ties, text, read-only
# ---------------------------------------------------------------------------


def test_rollups_reconcile_across_batteries_sites_directions(run: Runner) -> None:
    seeded(run)
    cycle(run)
    add_battery(run, "BAT-02", capacity_kwh="2000", rated_kw="500")
    cycle(run, "DQ", asset="BAT-02", scale=2)
    add_site(run, "SITE-02", kind="storage")
    add_battery(run, "BAT-03", site="SITE-02")
    tariffs(run, import_price="0.10", export_price="0.10", site="SITE-02", prefix="U")
    cycle(run, "DR", asset="BAT-03")
    status, report, _ = arbitrage(run)
    assert status == 1  # BAT-03 loses 380 cents inside a profitable fleet
    # BAT-01 +2240, BAT-02 doubled +4480, BAT-03 1620-2000 = -380.
    assert item(report, "BAT-02")["net_cents"] == 4480
    assert item(report, "BAT-02")["equivalent_cycles_bp"] == 1800
    assert item(report, "BAT-03")["net_cents"] == -380
    assert item(report, "BAT-03")["negative_net"] is True
    batteries = report["batteries"]
    for key in (
        "charge_wh",
        "discharge_wh",
        "charge_cost_cents",
        "discharge_revenue_cents",
        "net_cents",
        "unpriced_wh",
    ):
        assert report["rollup"][key] == sum(row[key] for row in batteries)
        assert report["rollup"][key] == sum(row[key] for row in report["sites"])
    assert (
        direction_row(report, "charge")["net_cents"]
        + direction_row(report, "discharge")["net_cents"]
        == report["rollup"]["net_cents"]
    )
    assert site_row(report, "SITE-01")["net_cents"] == 2240 + 4480
    assert site_row(report, "SITE-01")["capacity_wh"] == 3_000_000
    assert site_row(report, "SITE-01")["equivalent_cycles_bp"] == 1800
    assert report["rollup"]["worst_battery"] == "BAT-03"
    assert report["rollup"]["best_battery"] == "BAT-02"
    assert report["rollup"]["batteries_assessed"] == 3


def test_best_worst_ties_break_by_asset_code(run: Runner) -> None:
    seeded(run)
    add_battery(run, "BAT-02")
    cycle(run, "DQ", asset="BAT-02")
    cycle(run)
    _status, report, _ = arbitrage(run)
    assert report["rollup"]["worst_battery"] == "BAT-01"
    assert report["rollup"]["best_battery"] == "BAT-01"
    assert report["rollup"]["worst_battery_net_cents"] == 2240


def test_repeated_cycles_accumulate(run: Runner) -> None:
    seeded(run)
    for index, day in enumerate(("2026-06-01", "2026-06-02", "2026-06-03")):
        cycle(run, f"D{index}", day=day)
    status, report, _ = arbitrage(run)
    assert status == 0
    entry = item(report)
    assert entry["completed_plans"] == 6
    assert entry["net_cents"] == 3 * 2240
    assert entry["equivalent_cycles_bp"] == 3 * 1800
    assert entry["net_cents_per_cycle"] == 12_444
    assert entry["round_trip_efficiency_bp"] == 8100
    assert entry["mean_plan_net_cents"] == 1120


def test_text_output_headline_and_tables(run: Runner) -> None:
    seeded(run)
    cycle(run)
    status, _payload, text = run("battery", "arbitrage", "--from", FROM, "--to", TO, as_json=False)
    assert status == 0
    assert "fleet battery arbitrage 2026-06-01..2026-06-30" in text
    assert "charge 200000 Wh cost 10.00 USD at 0.05 USD/kWh" in text
    assert "discharge 162000 Wh revenue 32.40 USD at 0.2 USD/kWh" in text
    assert "net 22.40 USD (fully priced)" in text
    assert "round-trip 81.00%" in text
    assert "net per cycle 124.44 USD" in text
    assert "BAT-01" in text
    assert "SITE-01" in text
    assert "charge" in text
    assert "discharge" in text
    assert "ATTENTION REQUIRED" not in text
    status, _payload, text = run(
        "battery",
        "arbitrage",
        "--from",
        FROM,
        "--to",
        TO,
        "--site",
        "SITE-01",
        as_json=False,
    )
    assert text.startswith("SITE-01 battery arbitrage")


def test_text_output_labels_priced_only_net(run: Runner) -> None:
    seeded(run, export_price=None)
    cycle(run)
    status, _payload, text = run("battery", "arbitrage", "--from", FROM, "--to", TO, as_json=False)
    assert status == 0
    assert "priced only, 162000 Wh unpriced" in text
    assert "unpriced DP-D" in text


def test_report_is_read_only_and_not_mutating(run: Runner, db_path: Path) -> None:
    seeded(run)
    cycle(run)
    assert "battery arbitrage" not in MUTATING

    def snapshot() -> tuple[int, int, int]:
        with sqlite3.connect(db_path) as conn:
            return tuple(
                conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: S608
                for table in ("audit_log", "dispatch_plans", "tariffs")
            )  # type: ignore[return-value]

    before = snapshot()
    status, _report, _ = arbitrage(run)
    assert status == 0
    status, _payload, _text = run("battery", "arbitrage", "--from", FROM, "--to", TO, as_json=False)
    assert status == 0
    assert snapshot() == before


def test_viewer_actor_can_read_the_report(run: Runner) -> None:
    seeded(run)
    cycle(run)
    status, payload, _ = run(
        "battery",
        "arbitrage",
        "--from",
        FROM,
        "--to",
        TO,
        actor="auditor.readonly",
    )
    assert status == 0, payload
    assert payload["battery_arbitrage"]["rollup"]["net_cents"] == 2240  # type: ignore[index]


# ---------------------------------------------------------------------------
# Generated fleets: independent recomputation and reconciliation
# ---------------------------------------------------------------------------

_PRICE_MICRO = {
    "0.03": 3_000_000,
    "0.05": 5_000_000,
    "0.081": 8_100_000,
    "0.10": 10_000_000,
    "0.175": 17_500_000,
    "0.20": 20_000_000,
    "0.333": 33_300_000,
}


def _expected_cents(energy_wh: int, price: str) -> int:
    """Half-up cents for whole-Wh energy at one tariff price."""
    return (energy_wh * _PRICE_MICRO[price] + 500_000_000) // 1_000_000_000


def _complete_at_projection(run: Runner, code: str, plan: dict) -> None:  # type: ignore[type-arg]
    bp = int(plan["projected_soc_bp"])
    status, payload, _ = run(
        "battery",
        "complete",
        code,
        "--final-soc-percent",
        f"{bp // 100}.{bp % 100:02d}",
    )
    assert status == 0, payload


@pytest.mark.parametrize("seed", [7, 42, 2026])
def test_generated_fleet_reconciles_and_gates(run: Runner, seed: int) -> None:
    rng = random.Random(seed)
    prices = sorted(_PRICE_MICRO)
    expected: dict[str, dict[str, int]] = {}
    site_of: dict[str, str] = {}
    for site_index in range(3):
        site = f"SITE-0{site_index + 1}"
        add_site(run, site, kind="storage")
        import_price = rng.choice([*prices, None])
        export_price = rng.choice([*prices, None])
        tariffs(
            run,
            import_price=import_price,
            export_price=export_price,
            site=site,
            prefix=f"T{site_index}",
        )
        for battery_index in range(2):
            asset = f"BAT-{site_index}{battery_index}"
            add_battery(run, asset, site=site)
            site_of[asset] = site
            totals = {
                "charge_wh": 0,
                "discharge_wh": 0,
                "cost": 0,
                "revenue": 0,
                "unpriced_wh": 0,
                "completed": 0,
            }
            day = 1
            for plan_index in range(rng.randint(0, 6)):
                direction = rng.choice(["charge", "discharge"])
                power = rng.choice([25, 40, 50, 81, 100, 125])
                hours = rng.choice([1, 2, 3])
                efficiency = rng.choice(["80", "90", "95", "100"])
                code = f"P{site_index}{battery_index}-{plan_index}"
                plan = dispatch(
                    run,
                    code,
                    asset=asset,
                    direction=direction,
                    day=f"2026-06-{day:02d}",
                    hour=plan_index * 3,
                    hours=hours,
                    power_kw=str(power),
                    initial="20" if direction == "charge" else "80",
                    final=None,
                    efficiency=efficiency,
                    reset=True,
                )
                _complete_at_projection(run, code, plan)
                day += 1
                energy_wh = power * hours * 1000
                totals["completed"] += 1
                price = import_price if direction == "charge" else export_price
                if direction == "charge":
                    totals["charge_wh"] += energy_wh
                    if price is None:
                        totals["unpriced_wh"] += energy_wh
                    else:
                        totals["cost"] += _expected_cents(energy_wh, price)
                else:
                    totals["discharge_wh"] += energy_wh
                    if price is None:
                        totals["unpriced_wh"] += energy_wh
                    else:
                        totals["revenue"] += _expected_cents(energy_wh, price)
            expected[asset] = totals
    status, report, _ = arbitrage(run)
    any_losing = False
    for asset, totals in expected.items():
        entry = item(report, asset)
        assert entry["site"] == site_of[asset]
        assert entry["completed_plans"] == totals["completed"]
        assert entry["charge_wh"] == totals["charge_wh"]
        assert entry["discharge_wh"] == totals["discharge_wh"]
        assert entry["charge_cost_cents"] == totals["cost"]
        assert entry["discharge_revenue_cents"] == totals["revenue"]
        assert entry["net_cents"] == totals["revenue"] - totals["cost"]
        assert entry["unpriced_wh"] == totals["unpriced_wh"]
        known = totals["completed"] > 0 and totals["unpriced_wh"] == 0
        assert entry["net_known"] is known
        assert entry["negative_net"] is (known and entry["net_cents"] < 0)
        any_losing = any_losing or entry["negative_net"]
        if totals["charge_wh"] and totals["discharge_wh"]:
            expected_rte = (totals["discharge_wh"] * 10_000 * 2 + totals["charge_wh"]) // (
                2 * totals["charge_wh"]
            )
            assert entry["round_trip_efficiency_bp"] == expected_rte
        else:
            assert entry["round_trip_efficiency_bp"] is None
    assert status == (1 if any_losing else 0)
    assert report["attention_required"] is any_losing
    for key in (
        "charge_wh",
        "discharge_wh",
        "charge_cost_cents",
        "discharge_revenue_cents",
        "net_cents",
        "unpriced_wh",
    ):
        assert report["rollup"][key] == sum(row[key] for row in report["batteries"])
        assert report["rollup"][key] == sum(row[key] for row in report["sites"])
    assert (
        sum(row["net_cents"] for row in report["plans"] if row["net_cents"] is not None)
        == report["rollup"]["net_cents"]
    )


@pytest.mark.parametrize("seed", [3, 99])
def test_generated_tariff_segmentation_matches_brute_force(run: Runner, seed: int) -> None:
    """Daily import price steps inside a 3 h charge, priced by segment."""
    rng = random.Random(seed)
    add_site(run)
    add_battery(run)
    tariff(run, "T-EXP", kind="export", price="0.20")
    prices = ["0.03", "0.05", "0.10", "0.175", "0.20"]
    expected_cost = 0
    for day in range(1, 13):
        first, second = rng.choice(prices), rng.choice(prices)
        boundary_hour = rng.choice([1, 2])
        tariff(
            run,
            f"T-IMP-{day:02d}A",
            kind="import",
            price=first,
            valid_from=f"2026-06-{day:02d}T00:00:00Z",
            valid_to=f"2026-06-{day:02d}T{boundary_hour:02d}:00:00Z",
        )
        tariff(
            run,
            f"T-IMP-{day:02d}B",
            kind="import",
            price=second,
            valid_from=f"2026-06-{day:02d}T{boundary_hour:02d}:00:00Z",
            valid_to=f"2026-06-{day + 1:02d}T00:00:00Z",
        )
        plan = dispatch(
            run,
            f"DP-{day:02d}",
            day=f"2026-06-{day:02d}",
            hours=3,
            power_kw="100",
            efficiency="100",
            initial="20",
            final=None,
            reset=True,
        )
        _complete_at_projection(run, f"DP-{day:02d}", plan)
        # Brute force: each hour at the price covering it.
        hourly = [first] * boundary_hour + [second] * (3 - boundary_hour)
        expected_cost += sum(_expected_cents(100_000, price) for price in hourly)
    status, report, _ = arbitrage(run)
    assert status == 1  # charge-only window
    entry = item(report)
    assert entry["completed_charge_plans"] == 12
    assert entry["charge_wh"] == 12 * 300_000
    # Per-plan rounding of exact segment sums: every hourly figure
    # here is whole cents, so brute force and report agree exactly.
    assert entry["charge_cost_cents"] == expected_cost
    assert entry["unpriced_wh"] == 0
    for row in report["plans"]:
        assert row["fully_priced"] is True
        assert sum(segment["seconds"] for segment in row["segments"]) == 3 * 3600
        assert (
            sum(segment["watt_seconds"] for segment in row["segments"]) == row["energy_wh"] * 3600
        )


def test_generated_scheduled_and_cancelled_never_move_realised_net(
    run: Runner,
) -> None:
    rng = random.Random(11)
    seeded(run)
    cycle(run)
    for index in range(8):
        direction = rng.choice(["charge", "discharge"])
        dispatch(
            run,
            f"DP-X{index}",
            day=f"2026-06-{index + 2:02d}",
            direction=direction,
            power_kw=str(rng.choice([50, 100, 150])),
            initial="50",
            final=None,
            efficiency="90",
            reset=True,
            cancel=index % 2 == 0,
        )
    status, report, _ = arbitrage(run)
    assert status == 0
    entry = item(report)
    assert entry["completed_plans"] == 2
    assert entry["scheduled_plans"] == 4
    assert entry["cancelled_plans"] == 4
    assert entry["net_cents"] == 2240
    assert report["rollup"]["net_cents"] == 2240
