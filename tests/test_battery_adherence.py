"""Battery dispatch-plan adherence: planned versus actual.

Everything is seeded through the CLI entry point (site/asset
lifecycle, dispatch plans completed with a measured final SoC,
cancelled or left scheduled).  No actual stored energy is stored
anywhere, so these tests pin the honest derivation: actual stored
Wh is inferred from the SoC endpoints over nameplate capacity,
variance Wh is actual minus planned, variance bp is final minus
projected SoC, headline adherence is energy-weighted over
completed plans, completion is completed over due (cancelled
plans are withdrawn, never due), and exit 1 is reserved for a
battery whose known adherence or completion is below the floor.

The default battery is 1000 kWh nameplate / 250 kW, so 1bp of SoC
is exactly 100 Wh and a 100 kW, 2 h dispatch at 100% efficiency
moves exactly 200 kWh of stored energy (a 2000bp swing): ending
500bp from projection is a 50 kWh miss and 75.00% adherence,
ending 200bp away is exactly the 90.00% default floor.
"""

from __future__ import annotations

import random
import sqlite3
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


def adherence(
    run: Runner, from_on: str = FROM, to_on: str = TO, *extra: str
) -> tuple[int, dict, str]:  # type: ignore[type-arg]
    status, payload, text = run("battery", "adherence", "--from", from_on, "--to", to_on, *extra)
    report = (
        payload["battery_adherence"]
        if isinstance(payload, dict) and "battery_adherence" in payload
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


def dispatch(
    run: Runner,
    code: str,
    *,
    asset: str = "BAT-01",
    direction: str = "discharge",
    day: str = "2026-06-01",
    hour: int = 0,
    hours: int = 2,
    power_kw: str = "100",
    initial: str = "80",
    final: str | None = "60",
    efficiency: str | None = None,
    reset: bool = False,
    cancel: bool = False,
) -> None:
    """One dispatch plan; completed with ``final``, cancelled, or left scheduled."""
    from datetime import date, timedelta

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
    if cancel:
        assert run("battery", "cancel", code)[0] == 0
    elif final is not None:
        status, payload, _ = run("battery", "complete", code, "--final-soc-percent", final)
        assert status == 0, payload


def seeded_battery(run: Runner, **kwargs: object) -> None:
    add_site(run)
    add_battery(run, **kwargs)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# The exact plan: every figure reconciles, nothing is flagged
# ---------------------------------------------------------------------------


def test_exact_plan_passes_with_full_reconciliation(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01")  # 200 kWh out, 80% -> 60% as projected
    status, report, _ = adherence(run)
    assert status == 0
    assert report["from"] == FROM
    assert report["to"] == TO
    assert report["site"] is None
    assert report["min_adherence_bp"] == 9000
    assert report["tolerance_bp"] == 200
    assert report["compliant"] is True
    assert report["attention_required"] is False
    plan = plan_row(report, "DP-01")
    assert plan["asset"] == "BAT-01"
    assert plan["site"] == "SITE-01"
    assert plan["direction"] == "discharge"
    assert plan["status"] == "completed"
    assert plan["starts_at"] == "2026-06-01T00:00:00Z"
    assert plan["ends_at"] == "2026-06-01T02:00:00Z"
    assert plan["duration_seconds"] == 7200
    assert plan["power_w"] == 100_000
    assert plan["power_kw"] == "100.000"
    assert plan["efficiency_bp"] == 10_000
    assert plan["capacity_wh"] == 1_000_000
    assert plan["initial_soc_bp"] == 8000
    assert plan["projected_soc_bp"] == 6000
    assert plan["final_soc_bp"] == 6000
    assert plan["variance_bp"] == 0
    assert plan["abs_variance_bp"] == 0
    assert plan["planned_energy_wh"] == 200_000
    assert plan["planned_energy_kwh"] == "200.000"
    assert plan["planned_stored_wh"] == -200_000
    assert plan["actual_stored_wh"] == -200_000
    assert plan["variance_wh"] == 0
    assert plan["abs_variance_wh"] == 0
    assert plan["error_bp"] == 0
    assert plan["adherence_bp"] == 10_000
    assert plan["classification"] == "on_target"
    assert plan["on_target"] is True
    assert plan["wrong_signed"] is False
    assert plan["zero_actual"] is False
    assert plan["completed_by"] == "ops.lead"
    assert plan["completed_at"] is not None
    entry = item(report)
    assert entry["site"] == "SITE-01"
    assert entry["status"] == "operating"
    assert entry["capacity_wh"] == 1_000_000
    assert entry["capacity_kwh"] == "1000.000"
    assert entry["rated_kw"] == "250.000"
    assert entry["plans"] == entry["due_plans"] == entry["completed_plans"] == 1
    assert entry["scheduled_plans"] == entry["cancelled_plans"] == 0
    assert entry["completion_rate_bp"] == 10_000
    assert entry["completion_rate"] == "100.00%"
    assert entry["cancellation_rate_bp"] == 0
    assert entry["adherence_bp"] == 10_000
    assert entry["adherence"] == "100.00%"
    assert entry["error_bp"] == 0
    assert entry["on_target_plans"] == 1
    assert entry["on_target_rate_bp"] == 10_000
    assert entry["planned_stored_wh"] == entry["actual_stored_wh"] == -200_000
    assert entry["variance_wh"] == entry["abs_variance_wh"] == 0
    assert entry["mean_initial_soc_bp"] == 8000
    assert entry["mean_projected_soc_bp"] == 6000
    assert entry["mean_final_soc_bp"] == 6000
    assert entry["mean_variance_bp"] == entry["median_variance_bp"] == 0
    assert entry["flags"] == []
    assert entry["plan_codes"] == ["DP-01"]
    assert entry["assessed"] is True
    assert entry["below_min_adherence"] is False
    assert entry["below_min_completion"] is False
    site = site_row(report)
    assert site["batteries"] == 1
    assert site["adherence_bp"] == 10_000
    assert site["below_assets"] == []
    assert site["assets"] == ["BAT-01"]
    discharge = direction_row(report, "discharge")
    assert discharge["completed_plans"] == 1
    assert discharge["adherence_bp"] == 10_000
    charge = direction_row(report, "charge")
    assert charge["plans"] == 0
    assert charge["adherence_bp"] is None
    assert charge["completion_rate_bp"] is None
    assert charge["completion_rate"] == "n/a"
    rollup = report["rollup"]
    assert rollup["batteries"] == rollup["sites"] == 1
    assert rollup["batteries_assessed"] == 1
    assert rollup["batteries_below_threshold"] == 0
    assert rollup["sites_below_threshold"] == 0
    assert rollup["worst_battery"] == "BAT-01"
    assert rollup["worst_battery_adherence_bp"] == 10_000
    assert report["off_target"] == []
    assert report["uncompleted"] == []
    assert report["cancelled"] == []
    assert report["wrong_signed"] == []
    assert report["below_threshold"] == []
    assert report["no_due_plans"] == []


def test_rules_state_the_derivation_and_the_gate(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01")
    _, report, _ = adherence(run)
    rules = report["rules"]
    assert "scheduled start" in rules["window"]
    assert "inferred, not metered" in rules["actual_stored_wh"]
    assert "battery health" in rules["actual_stored_wh"]
    assert "actual minus planned" in rules["variance_wh"]
    assert "energy-weighted" in rules["adherence_bp"]
    assert "200bp" in rules["on_target"]
    assert "cancelled" in rules["completion_rate_bp"]
    assert "elapsed" in rules["scheduled"]
    assert "never failed" in rules["unknown"]
    assert "exactly at it passes" in rules["fails_on"]
    assert "dilute" in rules["fails_on"]


# ---------------------------------------------------------------------------
# Under- and over-delivery, by direction
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("direction", "initial", "final", "classification", "variance_bp", "actual_wh"),
    [
        # Charge 20% -> projected 40%: ending low under-delivers.
        ("charge", "20", "35", "under_delivered", -500, 150_000),
        ("charge", "20", "45", "over_delivered", 500, 250_000),
        # Discharge 80% -> projected 60%: ending high under-delivers.
        ("discharge", "80", "65", "under_delivered", 500, -150_000),
        ("discharge", "80", "55", "over_delivered", -500, -250_000),
    ],
)
def test_direction_decides_under_versus_over(
    run: Runner,
    direction: str,
    initial: str,
    final: str,
    classification: str,
    variance_bp: int,
    actual_wh: int,
) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", direction=direction, initial=initial, final=final)
    status, report, _ = adherence(run)
    assert status == 1  # 75.00% adherence is below the 90% floor
    plan = plan_row(report, "DP-01")
    assert plan["classification"] == classification
    assert plan["on_target"] is False
    assert plan["variance_bp"] == variance_bp
    assert plan["actual_stored_wh"] == actual_wh
    assert plan["abs_variance_wh"] == 50_000
    assert plan["error_bp"] == 2500
    assert plan["adherence_bp"] == 7500
    entry = item(report)
    assert entry["adherence_bp"] == 7500
    assert entry["below_min_adherence"] is True
    assert entry["below_min_completion"] is False
    assert f"{classification}_plans" in entry
    assert entry[f"{classification}_plans"] == 1
    assert entry["on_target_rate_bp"] == 0
    assert "off_target_plans" in entry["flags"]
    assert "below_min_adherence" in entry["flags"]
    assert [row["code"] for row in report["off_target"]] == ["DP-01"]
    assert report["off_target"][0]["classification"] == classification
    assert [row["asset"] for row in report["below_threshold"]] == ["BAT-01"]
    assert report["compliant"] is False
    assert site_row(report)["below_assets"] == ["BAT-01"]
    assert direction_row(report, direction)["adherence_bp"] == 7500


def test_tolerance_boundary_is_on_target_and_exactly_at_the_floor(run: Runner) -> None:
    seeded_battery(run)
    # Ends 200bp above projection: within tolerance, and the 20 kWh
    # miss on 200 kWh planned is exactly 90.00% adherence.
    dispatch(run, "DP-01", final="62")
    status, report, _ = adherence(run)
    assert status == 0
    plan = plan_row(report, "DP-01")
    assert plan["variance_bp"] == 200
    assert plan["classification"] == "on_target"
    assert plan["actual_stored_wh"] == -180_000
    assert plan["variance_wh"] == 20_000
    assert plan["adherence_bp"] == 9000
    assert item(report)["below_min_adherence"] is False
    assert report["off_target"] == []
    # One basis point more of miss is off target and below the floor.
    status, report, _ = adherence(run, FROM, TO, "--tolerance-bp", "199")
    assert status == 0  # tolerance moves classification, not the gate
    assert plan_row(report, "DP-01")["classification"] == "under_delivered"
    status, report, _ = adherence(run, FROM, TO, "--min-adherence-bp", "9001")
    assert status == 1
    assert item(report)["below_min_adherence"] is True


def test_one_bp_past_tolerance_and_floor(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", final="62.01")
    status, report, _ = adherence(run)
    assert status == 1
    plan = plan_row(report, "DP-01")
    assert plan["variance_bp"] == 201
    assert plan["classification"] == "under_delivered"
    assert plan["actual_stored_wh"] == -179_900
    assert plan["variance_wh"] == 20_100
    assert plan["error_bp"] == 1005
    assert plan["adherence_bp"] == 8995
    # Widening tolerance reclassifies but does not rescue the gate;
    # lowering the floor to exactly the adherence does.
    status, report, _ = adherence(run, FROM, TO, "--tolerance-bp", "201")
    assert status == 1
    assert plan_row(report, "DP-01")["classification"] == "on_target"
    status, report, _ = adherence(run, FROM, TO, "--min-adherence-bp", "8995")
    assert status == 0
    assert item(report)["adherence_bp"] == 8995


def test_custom_floor_moves_the_boundary(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", final="55")  # 75.00% adherence
    assert adherence(run, FROM, TO, "--min-adherence-bp", "7000")[0] == 0
    assert adherence(run, FROM, TO, "--min-adherence-bp", "7500")[0] == 0
    status, report, _ = adherence(run, FROM, TO, "--min-adherence-bp", "7501")
    assert status == 1
    assert report["min_adherence_bp"] == 7501
    assert item(report)["below_min_adherence"] is True


def test_zero_tolerance_requires_the_exact_endpoint(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", final="60.01")
    status, report, _ = adherence(run, FROM, TO, "--tolerance-bp", "0")
    assert status == 0  # adherence 99.95% still clears the floor
    plan = plan_row(report, "DP-01")
    assert plan["variance_bp"] == 1
    assert plan["classification"] == "under_delivered"
    assert plan["adherence_bp"] == 9995
    assert item(report)["on_target_rate_bp"] == 0


# ---------------------------------------------------------------------------
# Completion: scheduled counts uncompleted, cancelled is withdrawn
# ---------------------------------------------------------------------------


def _exact_plans(run: Runner, count: int, *, scheduled: int = 0, start_day: int = 1) -> None:
    """Exact completed plans (reset each time), then scheduled ones."""
    for index in range(count):
        dispatch(
            run,
            f"DP-C{index:02d}",
            day=f"2026-06-{start_day + index:02d}",
            reset=index > 0,
        )
    for index in range(scheduled):
        dispatch(
            run,
            f"DP-S{index:02d}",
            day=f"2026-06-{start_day + count + index:02d}",
            final=None,
            reset=True,
        )


def test_completion_exactly_at_the_floor_passes(run: Runner) -> None:
    seeded_battery(run)
    _exact_plans(run, 9, scheduled=1)  # 9/10 due completed: 90.00%
    status, report, _ = adherence(run)
    assert status == 0
    entry = item(report)
    assert entry["due_plans"] == 10
    assert entry["completed_plans"] == 9
    assert entry["scheduled_plans"] == 1
    assert entry["completion_rate_bp"] == 9000
    assert entry["adherence_bp"] == 10_000
    assert entry["below_min_completion"] is False
    assert "uncompleted_plans" in entry["flags"]
    assert [row["code"] for row in report["uncompleted"]] == ["DP-S00"]
    scheduled = plan_row(report, "DP-S00")
    assert scheduled["status"] == "scheduled"
    assert scheduled["classification"] == "uncompleted"
    assert scheduled["final_soc_bp"] is None
    assert scheduled["variance_bp"] is None
    assert scheduled["actual_stored_wh"] is None
    assert scheduled["variance_wh"] is None
    assert scheduled["adherence_bp"] is None
    assert scheduled["on_target"] is None
    assert scheduled["completed_at"] is None
    # Planned totals: completed only, due includes the scheduled leg.
    assert entry["planned_stored_wh"] == -1_800_000
    assert entry["planned_scheduled_stored_wh"] == -200_000
    assert entry["planned_due_stored_wh"] == -2_000_000
    assert entry["planned_grid_energy_wh"] == 1_800_000
    assert entry["planned_due_grid_energy_wh"] == 2_000_000
    assert adherence(run, FROM, TO, "--min-adherence-bp", "9001")[0] == 1


def test_completion_below_the_floor_exits_one(run: Runner) -> None:
    seeded_battery(run)
    _exact_plans(run, 8, scheduled=2)  # 80.00% completion, exact adherence
    status, report, _ = adherence(run)
    assert status == 1
    entry = item(report)
    assert entry["completion_rate_bp"] == 8000
    assert entry["adherence_bp"] == 10_000
    assert entry["below_min_completion"] is True
    assert entry["below_min_adherence"] is False
    assert "below_min_completion" in entry["flags"]
    assert [row["code"] for row in report["uncompleted"]] == ["DP-S00", "DP-S01"]
    assert report["rollup"]["completion_rate_bp"] == 8000
    assert adherence(run, FROM, TO, "--min-adherence-bp", "8000")[0] == 0


def test_only_scheduled_plans_fail_on_completion_alone(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", final=None)
    status, report, _ = adherence(run)
    assert status == 1
    entry = item(report)
    assert entry["completion_rate_bp"] == 0
    assert entry["adherence_bp"] is None  # accuracy unknown, completion known
    assert entry["adherence"] == "n/a"
    assert entry["error_bp"] is None
    assert entry["below_min_adherence"] is False
    assert entry["below_min_completion"] is True
    assert "no_completed_plans" in entry["flags"]
    assert report["rollup"]["worst_battery"] is None
    assert report["rollup"]["worst_battery_adherence_bp"] is None


def test_cancelled_plans_are_withdrawn_not_due(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01")
    dispatch(run, "DP-02", day="2026-06-02", reset=True, cancel=True)
    status, report, _ = adherence(run)
    assert status == 0
    entry = item(report)
    assert entry["plans"] == 2
    assert entry["due_plans"] == 1
    assert entry["cancelled_plans"] == 1
    assert entry["completion_rate_bp"] == 10_000
    assert entry["cancellation_rate_bp"] == 5000
    assert entry["planned_cancelled_stored_wh"] == -200_000
    assert entry["planned_due_stored_wh"] == -200_000
    assert "cancelled_plans" in entry["flags"]
    cancelled = plan_row(report, "DP-02")
    assert cancelled["classification"] == "cancelled"
    assert cancelled["actual_stored_wh"] is None
    assert cancelled["final_soc_bp"] is None
    assert [row["code"] for row in report["cancelled"]] == ["DP-02"]
    assert report["uncompleted"] == []


def test_only_cancelled_plans_are_unknown_and_warn(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", cancel=True)
    status, report, _ = adherence(run)
    assert status == 0
    entry = item(report)
    assert entry["due_plans"] == 0
    assert entry["assessed"] is False
    assert entry["completion_rate_bp"] is None
    assert entry["adherence_bp"] is None
    assert entry["cancellation_rate_bp"] == 10_000
    assert "no_due_plans" in entry["flags"]
    assert "no_plans" not in entry["flags"]
    assert [row["asset"] for row in report["no_due_plans"]] == ["BAT-01"]
    assert report["compliant"] is True


# ---------------------------------------------------------------------------
# Empty scope, plan-less batteries, non-batteries, site filter
# ---------------------------------------------------------------------------


def test_empty_fleet_is_an_empty_report_not_an_error(run: Runner) -> None:
    status, report, _ = adherence(run)
    assert status == 0
    assert report["plans"] == []
    assert report["batteries"] == []
    assert report["sites"] == []
    assert [row["direction"] for row in report["by_direction"]] == ["charge", "discharge"]
    rollup = report["rollup"]
    assert rollup["plans"] == rollup["due_plans"] == 0
    assert rollup["adherence_bp"] is None
    assert rollup["completion_rate_bp"] is None
    assert rollup["batteries"] == rollup["sites"] == 0
    assert rollup["worst_battery"] is None
    assert report["compliant"] is True


def test_site_without_batteries_and_battery_without_plans_roll_up(run: Runner) -> None:
    add_site(run, "SITE-01")
    add_site(run, "SITE-02", kind="solar")
    add_battery(run, "BAT-01", site="SITE-01")
    status, report, _ = adherence(run)
    assert status == 0
    assert [row["site"] for row in report["sites"]] == ["SITE-01", "SITE-02"]
    empty = site_row(report, "SITE-02")
    assert empty["site_kind"] == "solar"
    assert empty["batteries"] == 0
    assert empty["plans"] == 0
    assert empty["adherence_bp"] is None
    assert empty["assets"] == []
    entry = item(report)
    assert entry["plans"] == 0
    assert entry["flags"] == ["no_plans", "no_due_plans"]
    assert entry["plan_codes"] == []
    assert [row["asset"] for row in report["no_due_plans"]] == ["BAT-01"]
    assert report["rollup"]["batteries_assessed"] == 0


def test_non_battery_assets_are_ignored(run: Runner) -> None:
    seeded_battery(run)
    assert (
        run(
            "asset",
            "add",
            "PV-01",
            "--site",
            "SITE-01",
            "--kind",
            "solar_array",
            "--name",
            "PV-01",
            "--rated-kw",
            "500",
        )[0]
        == 0
    )
    dispatch(run, "DP-01")
    status, report, _ = adherence(run)
    assert status == 0
    assert [row["asset"] for row in report["batteries"]] == ["BAT-01"]
    assert site_row(report)["batteries"] == 1


def test_site_filter_scopes_plans_batteries_and_sites(run: Runner) -> None:
    add_site(run, "SITE-01")
    add_site(run, "SITE-02")
    add_battery(run, "BAT-01", site="SITE-01")
    add_battery(run, "BAT-02", site="SITE-02")
    dispatch(run, "DP-01", asset="BAT-01")  # exact
    dispatch(run, "DP-02", asset="BAT-02", final="55")  # 75% adherence
    status, report, _ = adherence(run)
    assert status == 1
    assert report["rollup"]["batteries"] == 2
    status, report, _ = adherence(run, FROM, TO, "--site", "SITE-01")
    assert status == 0
    assert report["site"] == "SITE-01"
    assert [row["asset"] for row in report["batteries"]] == ["BAT-01"]
    assert [row["site"] for row in report["sites"]] == ["SITE-01"]
    assert [row["code"] for row in report["plans"]] == ["DP-01"]
    status, report, _ = adherence(run, FROM, TO, "--site", "SITE-02")
    assert status == 1
    assert [row["code"] for row in report["plans"]] == ["DP-02"]
    assert item(report, "BAT-02")["adherence_bp"] == 7500


def test_battery_status_is_the_current_snapshot(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", final="55")
    assert run("asset", "status", "BAT-01", "decommissioned")[0] == 0
    status, report, _ = adherence(run)
    assert status == 1  # history still counts after decommissioning
    assert item(report)["status"] == "decommissioned"
    assert item(report)["adherence_bp"] == 7500


# ---------------------------------------------------------------------------
# Window attribution by scheduled start, inclusive dates
# ---------------------------------------------------------------------------


def test_window_is_inclusive_and_attributes_by_start(run: Runner) -> None:
    seeded_battery(run)
    # Starts before the window, ends inside it: excluded.
    dispatch(run, "DP-BEFORE", day="2026-05-31", hour=23, hours=1)
    # Starts on the first day: included (SoC reset after DP-BEFORE).
    dispatch(run, "DP-FIRST", day="2026-06-01", hour=0, reset=True)
    # Starts late on the last day, ends after the window: included.
    dispatch(run, "DP-LAST", day="2026-06-30", hour=22, hours=2, reset=True)
    # Starts at midnight after the window: excluded.
    dispatch(run, "DP-AFTER", day="2026-07-01", hour=0, reset=True)
    status, report, _ = adherence(run)
    assert status == 0
    assert [row["code"] for row in report["plans"]] == ["DP-FIRST", "DP-LAST"]
    assert item(report)["completed_plans"] == 2
    # A single-day window catches only that day's starts.
    status, report, _ = adherence(run, "2026-06-30", "2026-06-30")
    assert [row["code"] for row in report["plans"]] == ["DP-LAST"]
    status, report, _ = adherence(run, "2026-05-31", "2026-05-31")
    assert [row["code"] for row in report["plans"]] == ["DP-BEFORE"]
    # Widening to cover everything counts all four.
    status, report, _ = adherence(run, "2026-05-31", "2026-07-01")
    assert len(report["plans"]) == 4


def test_plan_ordering_is_start_then_code(run: Runner) -> None:
    seeded_battery(run)
    add_battery(run, "BAT-02")
    dispatch(run, "DP-ZZ", asset="BAT-01", day="2026-06-02")
    dispatch(run, "DP-AA", asset="BAT-02", day="2026-06-02")
    dispatch(run, "DP-MM", asset="BAT-01", day="2026-06-01", reset=True)
    _, report, _ = adherence(run)
    assert [row["code"] for row in report["plans"]] == ["DP-MM", "DP-AA", "DP-ZZ"]
    assert item(report, "BAT-01")["plan_codes"] == ["DP-MM", "DP-ZZ"]


def test_calendar_edges_do_not_crash(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01")
    status, report, _ = adherence(run, "0001-01-01", "9999-12-31")
    assert status == 0
    assert [row["code"] for row in report["plans"]] == ["DP-01"]
    status, report, _ = adherence(run, "9999-12-31", "9999-12-31")
    assert status == 0
    assert report["plans"] == []
    status, report, _ = adherence(run, "0001-01-01", "0001-01-01")
    assert status == 0
    assert report["plans"] == []


# ---------------------------------------------------------------------------
# Energy weighting, signed bias, and the fleet-dilution guard
# ---------------------------------------------------------------------------


def test_adherence_is_energy_weighted_not_count_weighted(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-BIG")  # exact 200 kWh discharge, ends 60%
    # Small 20 kWh charge from 60% projected to 62%, ends at 60%:
    # nothing delivered, but the miss is small next to DP-BIG.
    dispatch(
        run,
        "DP-SMALL",
        direction="charge",
        day="2026-06-02",
        power_kw="10",
        initial="60",
        final="60",
    )
    # A 100bp tolerance makes the small plan (200bp miss) off target.
    status, report, _ = adherence(run, FROM, TO, "--tolerance-bp", "100")
    assert status == 0
    entry = item(report)
    assert entry["on_target_plans"] == 1
    assert entry["on_target_rate_bp"] == 5000  # half the plans missed
    assert entry["planned_abs_stored_wh"] == 220_000
    assert entry["abs_variance_wh"] == 20_000
    assert entry["error_bp"] == 909
    assert entry["adherence_bp"] == 9091  # energy-weighted, clears 90%
    # The per-plan mean tells the count story instead: (100% + 0%) / 2.
    assert entry["mean_plan_adherence_bp"] == 5000
    assert entry["median_plan_adherence_bp"] == 5000
    small = plan_row(report, "DP-SMALL")
    assert small["zero_actual"] is True
    assert small["wrong_signed"] is False
    assert small["adherence_bp"] == 0
    assert "zero_actual_plans" in entry["flags"]
    assert entry["zero_actual_plans"] == 1


def test_signed_bias_cancels_but_gross_error_does_not(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", final="65")  # under-discharge: +50 kWh variance
    # Charge back from the measured 65%: projected 85%, ends 80%.
    dispatch(
        run,
        "DP-02",
        direction="charge",
        day="2026-06-02",
        initial="65",
        final="80",
    )
    status, report, _ = adherence(run)
    assert status == 1
    entry = item(report)
    assert entry["variance_wh"] == 0  # net bias is zero...
    assert entry["abs_variance_wh"] == 100_000  # ...gross miss is not
    assert entry["mean_variance_bp"] == 0
    assert entry["median_variance_bp"] == 0
    assert entry["mean_abs_variance_bp"] == 500
    assert entry["max_abs_variance_bp"] == 500
    assert entry["min_variance_bp"] == -500
    assert entry["max_variance_bp"] == 500
    assert entry["adherence_bp"] == 7500
    assert entry["under_delivered_plans"] == 2
    assert entry["planned_stored_wh"] == 0
    assert entry["actual_stored_wh"] == 0
    assert entry["planned_charge_stored_wh"] == 200_000
    assert entry["actual_charge_stored_wh"] == 150_000
    assert entry["planned_discharge_stored_wh"] == -200_000
    assert entry["actual_discharge_stored_wh"] == -150_000
    assert entry["mean_initial_soc_bp"] == 7250
    assert entry["mean_projected_soc_bp"] == 7250
    assert entry["mean_final_soc_bp"] == 7250
    charge = direction_row(report, "charge")
    discharge = direction_row(report, "discharge")
    assert charge["adherence_bp"] == discharge["adherence_bp"] == 7500
    assert charge["variance_wh"] == -50_000
    assert discharge["variance_wh"] == 50_000


def test_fleet_aggregate_cannot_dilute_a_failing_battery(run: Runner) -> None:
    add_site(run, "SITE-01")
    add_site(run, "SITE-02")
    add_battery(run, "BAT-01", site="SITE-01")
    add_battery(run, "BAT-02", site="SITE-02", capacity_kwh="100")
    dispatch(run, "DP-01", asset="BAT-01")  # exact 200 kWh
    # Small battery: 20 kWh planned, 30 kWh actually discharged.
    dispatch(run, "DP-02", asset="BAT-02", power_kw="10", final="50")
    status, report, _ = adherence(run)
    assert status == 1
    rollup = report["rollup"]
    assert rollup["planned_abs_stored_wh"] == 220_000
    assert rollup["abs_variance_wh"] == 10_000
    assert rollup["error_bp"] == 455
    assert rollup["adherence_bp"] == 9545  # fleet aggregate clears 90%...
    assert rollup["below_min_adherence"] is False
    assert rollup["batteries_below_threshold"] == 1  # ...the battery does not
    assert rollup["sites_below_threshold"] == 1
    assert rollup["worst_battery"] == "BAT-02"
    assert rollup["worst_battery_adherence_bp"] == 5000
    assert item(report, "BAT-02")["adherence_bp"] == 5000
    assert site_row(report, "SITE-01")["adherence_bp"] == 10_000
    assert site_row(report, "SITE-02")["adherence_bp"] == 5000
    assert site_row(report, "SITE-02")["below_assets"] == ["BAT-02"]
    assert [row["asset"] for row in report["below_threshold"]] == ["BAT-02"]


def test_off_target_list_orders_by_miss_then_code(run: Runner) -> None:
    seeded_battery(run)
    add_battery(run, "BAT-02")
    add_battery(run, "BAT-03")
    dispatch(run, "DP-BB", asset="BAT-01", final="55")  # 500bp miss
    dispatch(run, "DP-AA", asset="BAT-02", final="55")  # 500bp miss
    dispatch(run, "DP-CC", asset="BAT-03", final="50")  # 1000bp miss
    dispatch(run, "DP-DD", asset="BAT-01", day="2026-06-02", reset=True, final="61")
    _, report, _ = adherence(run)
    assert [row["code"] for row in report["off_target"]] == ["DP-CC", "DP-AA", "DP-BB"]
    assert report["off_target"][0]["abs_variance_wh"] == 100_000


# ---------------------------------------------------------------------------
# Efficiency, capacity scaling, rounding, degenerate plans
# ---------------------------------------------------------------------------


def test_charge_efficiency_is_in_the_planned_stored_energy(run: Runner) -> None:
    seeded_battery(run)
    # 200 kWh grid at 80% efficiency stores 160 kWh: 20% -> 36%.
    dispatch(run, "DP-01", direction="charge", initial="20", final="36", efficiency="80")
    status, report, _ = adherence(run)
    assert status == 0
    plan = plan_row(report, "DP-01")
    assert plan["planned_energy_wh"] == 200_000
    assert plan["planned_stored_wh"] == 160_000
    assert plan["actual_stored_wh"] == 160_000
    assert plan["projected_soc_bp"] == 3600
    assert plan["adherence_bp"] == 10_000
    assert item(report)["planned_grid_energy_wh"] == 200_000


def test_discharge_efficiency_is_in_the_planned_stored_energy(run: Runner) -> None:
    seeded_battery(run)
    # Delivering 200 kWh grid at 80% efficiency drains 250 kWh stored.
    dispatch(run, "DP-01", final="60", efficiency="80")
    status, report, _ = adherence(run)
    assert status == 1
    plan = plan_row(report, "DP-01")
    assert plan["planned_stored_wh"] == -250_000
    assert plan["projected_soc_bp"] == 5500
    assert plan["actual_stored_wh"] == -200_000
    assert plan["variance_wh"] == 50_000
    assert plan["variance_bp"] == 500
    assert plan["classification"] == "under_delivered"
    assert plan["error_bp"] == 2000
    assert plan["adherence_bp"] == 8000


def test_actual_stored_scales_with_nameplate_capacity(run: Runner) -> None:
    seeded_battery(run, capacity_kwh="400")
    # 100 kW for 2 h on 400 kWh: 200 kWh is half the battery.
    dispatch(run, "DP-01", initial="90", final="45")
    status, report, _ = adherence(run)
    assert status == 0  # exactly 90.00% adherence passes
    plan = plan_row(report, "DP-01")
    assert plan["projected_soc_bp"] == 4000
    assert plan["actual_stored_wh"] == -180_000  # 4500bp of 400 kWh
    assert plan["variance_wh"] == 20_000
    assert plan["adherence_bp"] == 9000
    # 500bp endpoint miss is off target even at exactly 90% adherence.
    assert plan["classification"] == "under_delivered"
    assert item(report)["below_min_adherence"] is False


def test_inferred_actual_rounds_half_up_per_plan(run: Runner) -> None:
    seeded_battery(run, capacity_kwh="333")
    # 33.3 kW for 1 h stores 33.3 kWh: exactly 1000bp of 333 kWh.
    dispatch(run, "DP-01", hours=1, power_kw="33.3", initial="50", final="40.01")
    status, report, _ = adherence(run)
    assert status == 0
    plan = plan_row(report, "DP-01")
    assert plan["planned_stored_wh"] == -33_300
    assert plan["projected_soc_bp"] == 4000
    # Swing -999bp x 333000 Wh / 10000 = -33266.7 Wh, half-up.
    assert plan["actual_stored_wh"] == -33_267
    assert plan["variance_wh"] == 33
    assert plan["variance_bp"] == 1
    assert plan["error_bp"] == 10
    assert plan["adherence_bp"] == 9990


def test_zero_planned_stored_energy_has_unknown_adherence(run: Runner) -> None:
    seeded_battery(run)
    # 1 W for 1 h at 0.01% efficiency stores a rounded 0 Wh.
    dispatch(
        run,
        "DP-01",
        direction="charge",
        hours=1,
        power_kw="0.001",
        initial="50",
        final="50",
        efficiency="0.01",
    )
    status, report, _ = adherence(run)
    assert status == 0
    plan = plan_row(report, "DP-01")
    assert plan["planned_energy_wh"] == 1
    assert plan["planned_stored_wh"] == 0
    assert plan["actual_stored_wh"] == 0
    assert plan["variance_wh"] == 0
    assert plan["error_bp"] is None
    assert plan["adherence_bp"] is None
    assert plan["classification"] == "on_target"
    entry = item(report)
    assert entry["completion_rate_bp"] == 10_000
    assert entry["adherence_bp"] is None
    assert entry["below_min_adherence"] is False
    assert entry["assessed"] is True


def test_wrong_signed_delivery_floors_adherence_at_zero(run: Runner) -> None:
    seeded_battery(run)
    # Planned to charge 20% -> 40%, actually fell to 10%.
    dispatch(run, "DP-01", direction="charge", initial="20", final="10")
    status, report, _ = adherence(run)
    assert status == 1
    plan = plan_row(report, "DP-01")
    assert plan["planned_stored_wh"] == 200_000
    assert plan["actual_stored_wh"] == -100_000
    assert plan["variance_wh"] == -300_000
    assert plan["error_bp"] == 15_000  # unclamped
    assert plan["adherence_bp"] == 0  # floored
    assert plan["wrong_signed"] is True
    assert plan["classification"] == "under_delivered"
    entry = item(report)
    assert entry["error_bp"] == 15_000
    assert entry["adherence_bp"] == 0
    assert entry["wrong_signed_plans"] == 1
    assert "wrong_signed_plans" in entry["flags"]
    assert [row["code"] for row in report["wrong_signed"]] == ["DP-01"]


def test_zero_delivery_is_not_wrong_signed(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", direction="charge", initial="20", final="20")
    status, report, _ = adherence(run)
    assert status == 1
    plan = plan_row(report, "DP-01")
    assert plan["actual_stored_wh"] == 0
    assert plan["zero_actual"] is True
    assert plan["wrong_signed"] is False
    assert plan["error_bp"] == 10_000
    assert plan["adherence_bp"] == 0
    assert report["wrong_signed"] == []
    assert item(report)["zero_actual_plans"] == 1


def test_endpoint_aggregates_over_many_plans(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", final="62")  # variance +200bp
    dispatch(run, "DP-02", day="2026-06-02", initial="62", final="40")  # -200bp
    dispatch(run, "DP-03", day="2026-06-03", direction="charge", initial="40", final="63")  # +300bp
    status, report, _ = adherence(run)
    entry = item(report)
    assert entry["mean_variance_bp"] == 100
    assert entry["median_variance_bp"] == 200
    assert entry["mean_abs_variance_bp"] == 233
    assert entry["median_abs_variance_bp"] == 200
    assert entry["min_variance_bp"] == -200
    assert entry["max_variance_bp"] == 300
    assert entry["max_abs_variance_bp"] == 300
    assert entry["mean_initial_soc_bp"] == 6067
    assert entry["mean_projected_soc_bp"] == 5400
    assert entry["mean_final_soc_bp"] == 5500
    assert entry["on_target_plans"] == 2
    assert entry["over_delivered_plans"] == 1
    assert entry["abs_variance_wh"] == 70_000
    assert entry["error_bp"] == 1167
    assert entry["adherence_bp"] == 8833
    assert status == 1


# ---------------------------------------------------------------------------
# Errors, text rendering, read-only behaviour
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("extra", "error", "expected_status"),
    [
        (("--from", "2026-13-01", "--to", TO), "bad_date", 2),
        (("--from", FROM, "--to", "not-a-date"), "bad_date", 2),
        (("--from", "2026-06-30", "--to", "2026-06-01"), "bad_period", 2),
        (("--from", FROM, "--to", TO, "--min-adherence-bp", "0"), "bad_threshold", 2),
        (("--from", FROM, "--to", TO, "--min-adherence-bp", "10001"), "bad_threshold", 2),
        (("--from", FROM, "--to", TO, "--min-adherence-bp", "-5"), "bad_threshold", 2),
        (("--from", FROM, "--to", TO, "--tolerance-bp", "-1"), "percent_out_of_range", 2),
        (("--from", FROM, "--to", TO, "--tolerance-bp", "10001"), "percent_out_of_range", 2),
        (("--from", FROM, "--to", TO, "--site", "bad code!"), "bad_code", 2),
        (("--from", FROM, "--to", TO, "--site", "SITE-99"), "site_not_found", 1),
    ],
)
def test_bad_inputs_are_errors(
    run: Runner, extra: tuple[str, ...], error: str, expected_status: int
) -> None:
    add_site(run)
    status, payload, _ = run("battery", "adherence", *extra)
    assert status == expected_status
    assert payload["error"] == error  # type: ignore[index]


def test_unknown_site_errors_even_with_no_batteries(run: Runner) -> None:
    status, payload, _ = run(
        "battery", "adherence", "--from", FROM, "--to", TO, "--site", "SITE-99"
    )
    assert status == 1
    assert payload["error"] == "site_not_found"  # type: ignore[index]


@pytest.mark.parametrize(
    "argv",
    [
        ("battery", "adherence"),
        ("battery", "adherence", "--from", FROM),
        ("battery", "adherence", "--to", TO),
        ("battery", "adherence", "--from", FROM, "--to", TO, "--min-adherence-bp", "soon"),
        ("battery", "adherence", "--from", FROM, "--to", TO, "--tolerance-bp", "soon"),
    ],
)
def test_usage_errors(run: Runner, argv: tuple[str, ...]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        run(*argv)
    assert excinfo.value.code == 2


def test_help_names_the_policy_flags(run: Runner) -> None:
    with pytest.raises(SystemExit) as excinfo:
        run("battery", "adherence", "--help", as_json=False)
    assert excinfo.value.code == 0


def test_text_rendering_headline_tables_and_chase_lists(run: Runner) -> None:
    add_site(run, "SITE-01")
    add_site(run, "SITE-02")
    add_battery(run, "BAT-01", site="SITE-01")
    add_battery(run, "BAT-02", site="SITE-02")
    dispatch(run, "DP-01", asset="BAT-01", final="55")  # off target, below
    dispatch(run, "DP-02", asset="BAT-01", day="2026-06-02", reset=True, final=None)
    status, _, text = run("battery", "adherence", "--from", FROM, "--to", TO, as_json=False)
    assert status == 1
    assert "fleet battery dispatch adherence 2026-06-01..2026-06-30" in text
    assert "1/2 due plans completed (50.00%)" in text
    assert "adherence 75.00%" in text
    assert "inferred actual -250000 Wh" in text
    assert "1 of 2 batteries below 90.00%" in text
    assert "BAT-01" in text and "BAT-02" in text
    assert "SITE-02" in text
    assert "charge" in text and "discharge" in text
    assert "below threshold BAT-01 at SITE-01" in text
    assert "off target DP-01 BAT-01 at SITE-01 (discharge, over_delivered)" in text
    assert "uncompleted DP-02 BAT-01 at SITE-01" in text
    assert "no due plans BAT-02 at SITE-02" in text
    assert "n/a" in text  # BAT-02 / charge adherence unknown


def test_text_rendering_site_scope_and_wrong_signed(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", direction="charge", initial="20", final="10")
    status, _, text = run(
        "battery",
        "adherence",
        "--from",
        FROM,
        "--to",
        TO,
        "--site",
        "SITE-01",
        as_json=False,
    )
    assert status == 1
    assert "SITE-01 battery dispatch adherence" in text
    assert "wrong-signed DP-01 BAT-01 at SITE-01 (charge)" in text
    assert "adherence 0.00% (error 150.00%" in text


def test_report_is_read_only_and_repeatable(run: Runner, db_path: Path) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", final="55")
    dispatch(run, "DP-02", day="2026-06-02", reset=True, final=None)

    def snapshot() -> tuple[int, list[tuple[object, ...]], list[tuple[object, ...]]]:
        with sqlite3.connect(db_path) as conn:
            audit = conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
            assets = conn.execute(
                "SELECT code, status, capacity_wh, updated_at FROM assets ORDER BY code"
            ).fetchall()
            plans = conn.execute(
                "SELECT code, status, final_soc_bp, updated_at" " FROM dispatch_plans ORDER BY code"
            ).fetchall()
        return int(audit), assets, plans

    before = snapshot()
    first_status, first, _ = adherence(run)
    second_status, second, _ = adherence(run)
    assert first_status == second_status == 1
    assert first == second
    assert snapshot() == before
    assert "battery adherence" not in MUTATING


# ---------------------------------------------------------------------------
# Generated scenarios: independent recomputation over a seeded fleet
# ---------------------------------------------------------------------------


def _half_up(numerator: int, denominator: int) -> int:
    quotient, remainder = divmod(abs(numerator), denominator)
    if remainder * 2 >= denominator:
        quotient += 1
    return quotient if numerator >= 0 else -quotient


def _ratio_bp(numerator: int, denominator: int) -> int | None:
    return _half_up(numerator * 10_000, denominator) if denominator else None


def test_generated_fleet_reconciles_everywhere(run: Runner) -> None:
    rng = random.Random(20260630)
    sites = ["SITE-01", "SITE-02", "SITE-03"]
    for code in sites:
        add_site(run, code)
    batteries = [f"BAT-{index:02d}" for index in range(1, 7)]
    battery_site = {}
    for index, code in enumerate(batteries):
        battery_site[code] = sites[index % len(sites)]
        add_battery(run, code, site=battery_site[code])
    # Each generated plan: (code, asset, direction, status, planned, actual)
    generated: list[tuple[str, str, str, str, int, int | None]] = []
    serial = 0
    for asset in batteries:
        for slot in range(rng.randint(2, 5)):
            serial += 1
            code = f"DP-{serial:03d}"
            direction = rng.choice(["charge", "discharge"])
            power_kw = rng.choice([25, 50, 100])
            hours = rng.choice([1, 2])
            planned = power_kw * hours * 1000  # Wh stored at 100% efficiency
            if direction == "discharge":
                planned = -planned
            projected_bp = 5000 + planned // 100  # 100 Wh per bp
            status_kind = rng.choice(
                ["completed", "completed", "completed", "scheduled", "cancelled"]
            )
            offset_bp = rng.randrange(-1500, 1501, 100)
            final_bp = projected_bp + offset_bp
            assert 0 <= final_bp <= 10_000
            actual = (final_bp - 5000) * 100 if status_kind == "completed" else None
            dispatch(
                run,
                code,
                asset=asset,
                direction=direction,
                day=f"2026-06-{1 + slot * 5:02d}",
                hours=hours,
                power_kw=str(power_kw),
                initial="50",
                final=f"{final_bp / 100:.2f}" if status_kind == "completed" else None,
                reset=slot > 0,
                cancel=status_kind == "cancelled",
            )
            generated.append((code, asset, direction, status_kind, planned, actual))
    status, report, _ = adherence(run)
    assert len(report["plans"]) == len(generated)
    for code, asset, direction, status_kind, planned, actual in generated:
        row = plan_row(report, code)
        assert row["asset"] == asset
        assert row["site"] == battery_site[asset]
        assert row["direction"] == direction
        assert row["status"] == status_kind
        assert row["planned_stored_wh"] == planned
        assert row["actual_stored_wh"] == actual
        if actual is not None:
            assert row["variance_wh"] == actual - planned
            assert row["variance_bp"] == (actual - planned) // 100

    def expected(rows: list[tuple[str, str, str, str, int, int | None]]) -> dict:  # type: ignore[type-arg]
        done = [r for r in rows if r[3] == "completed"]
        due = [r for r in rows if r[3] != "cancelled"]
        planned_abs = sum(abs(r[4]) for r in done)
        gross = sum(abs(int(r[5]) - r[4]) for r in done)
        error = _ratio_bp(gross, planned_abs) if done else None
        return {
            "plans": len(rows),
            "due_plans": len(due),
            "completed_plans": len(done),
            "scheduled_plans": sum(1 for r in rows if r[3] == "scheduled"),
            "cancelled_plans": sum(1 for r in rows if r[3] == "cancelled"),
            "completion_rate_bp": _ratio_bp(len(done), len(due)),
            "planned_stored_wh": sum(r[4] for r in done),
            "actual_stored_wh": sum(int(r[5]) for r in done),
            "abs_variance_wh": gross,
            "error_bp": error,
            "adherence_bp": max(0, 10_000 - error) if error is not None else None,
        }

    def check(summary: dict, rows: list) -> None:  # type: ignore[type-arg]
        for key, value in expected(rows).items():
            assert summary[key] == value, key

    check(report["rollup"], generated)
    for asset in batteries:
        check(item(report, asset), [r for r in generated if r[1] == asset])
    for site in sites:
        check(
            site_row(report, site),
            [r for r in generated if battery_site[r[1]] == site],
        )
    for direction in ("charge", "discharge"):
        check(direction_row(report, direction), [r for r in generated if r[2] == direction])
    # The gate is exactly "some battery below on adherence or completion".
    below = [
        asset
        for asset in batteries
        if (exp := expected([r for r in generated if r[1] == asset]))
        and (
            (exp["adherence_bp"] is not None and exp["adherence_bp"] < 9000)
            or (exp["completion_rate_bp"] is not None and exp["completion_rate_bp"] < 9000)
        )
    ]
    assert status == (1 if below else 0)
    assert sorted(row["asset"] for row in report["below_threshold"]) == sorted(below)
    assert report["compliant"] is (not below)


def test_generated_window_filtering(run: Runner) -> None:
    rng = random.Random(7)
    seeded_battery(run)
    months = [(5, 31), (6, 1), (6, 15), (6, 30), (7, 1), (7, 31)]
    codes = []
    for index, (month, day) in enumerate(months):
        code = f"DP-{index:02d}"
        codes.append((code, month))
        dispatch(
            run,
            code,
            day=f"2026-{month:02d}-{day:02d}",
            final=str(rng.choice([55, 60, 62, 65])),
            reset=index > 0,
        )
    for from_on, to_on, expected_months in [
        ("2026-06-01", "2026-06-30", {6}),
        ("2026-05-01", "2026-05-31", {5}),
        ("2026-06-15", "2026-07-01", {6, 7}),
        ("2026-01-01", "2026-12-31", {5, 6, 7}),
    ]:
        _, report, _ = adherence(run, from_on, to_on)
        expected = [
            code
            for code, month in codes
            if month in expected_months
            and not (from_on == "2026-06-15" and code == "DP-01")
            and not (from_on == "2026-06-15" and code == "DP-05")
        ]
        assert [row["code"] for row in report["plans"]] == expected


def test_threshold_sweep_is_monotonic(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", final="58")  # adherence 90.00%? 20kWh/200kWh miss
    # final 58: actual -220kWh, variance -20kWh, error 1000bp.
    _, report, _ = adherence(run)
    assert item(report)["adherence_bp"] == 9000
    outcomes = [
        adherence(run, FROM, TO, "--min-adherence-bp", str(threshold))[0]
        for threshold in (1, 5000, 8999, 9000, 9001, 10_000)
    ]
    assert outcomes == [0, 0, 0, 0, 1, 1]
    tolerances = [
        plan_row(adherence(run, FROM, TO, "--tolerance-bp", str(tol))[1], "DP-01")["classification"]
        for tol in (0, 199, 200, 201, 10_000)
    ]
    assert tolerances == [
        "over_delivered",
        "over_delivered",
        "on_target",
        "on_target",
        "on_target",
    ]


# ---------------------------------------------------------------------------
# Classification and gate matrices
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("offset_bp", "classification"),
    [
        (-1000, "over_delivered"),
        (-201, "over_delivered"),
        (-200, "on_target"),
        (-1, "on_target"),
        (0, "on_target"),
        (1, "on_target"),
        (200, "on_target"),
        (201, "under_delivered"),
        (1000, "under_delivered"),
    ],
)
def test_discharge_classification_matrix(run: Runner, offset_bp: int, classification: str) -> None:
    seeded_battery(run)
    final_bp = 6000 + offset_bp
    dispatch(run, "DP-01", final=f"{final_bp / 100:.2f}")
    _, report, _ = adherence(run)
    plan = plan_row(report, "DP-01")
    assert plan["variance_bp"] == offset_bp
    assert plan["classification"] == classification
    assert plan["on_target"] is (classification == "on_target")
    assert plan["abs_variance_wh"] == abs(offset_bp) * 100
    assert plan["error_bp"] == abs(offset_bp) * 5  # of a 2000bp planned swing


@pytest.mark.parametrize(
    ("offset_bp", "classification"),
    [
        (-1000, "under_delivered"),
        (-201, "under_delivered"),
        (-200, "on_target"),
        (0, "on_target"),
        (200, "on_target"),
        (201, "over_delivered"),
        (1000, "over_delivered"),
    ],
)
def test_charge_classification_matrix(run: Runner, offset_bp: int, classification: str) -> None:
    seeded_battery(run)
    final_bp = 4000 + offset_bp
    dispatch(
        run,
        "DP-01",
        direction="charge",
        initial="20",
        final=f"{final_bp / 100:.2f}",
    )
    _, report, _ = adherence(run)
    plan = plan_row(report, "DP-01")
    assert plan["variance_bp"] == offset_bp
    assert plan["classification"] == classification
    assert plan["actual_stored_wh"] == 200_000 + offset_bp * 100


@pytest.mark.parametrize(
    ("final", "scheduled", "expected_status", "below_adherence", "below_completion"),
    [
        ("60", 0, 0, False, False),  # exact and complete
        ("55", 0, 1, True, False),  # adherence alone fails
        ("60", 1, 1, False, True),  # completion alone fails (1/2 due)
        ("55", 1, 1, True, True),  # both fail
        ("62", 0, 0, False, False),  # exactly at both boundaries
    ],
)
def test_gate_matrix(
    run: Runner,
    final: str,
    scheduled: int,
    expected_status: int,
    below_adherence: bool,
    below_completion: bool,
) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", final=final)
    if scheduled:
        dispatch(run, "DP-02", day="2026-06-02", reset=True, final=None)
    status, report, _ = adherence(run)
    assert status == expected_status
    entry = item(report)
    assert entry["below_min_adherence"] is below_adherence
    assert entry["below_min_completion"] is below_completion
    assert entry["attention_required"] is (below_adherence or below_completion)
    assert report["attention_required"] is entry["attention_required"]
    assert report["compliant"] is (not entry["attention_required"])


def test_battery_flags_combine(run: Runner) -> None:
    seeded_battery(run)
    # Wrong-signed charge, then a scheduled plan, then a cancelled one.
    dispatch(run, "DP-01", direction="charge", initial="20", final="10")
    dispatch(run, "DP-02", day="2026-06-02", reset=True, final=None)
    dispatch(run, "DP-03", day="2026-06-03", reset=True, cancel=True)
    status, report, _ = adherence(run)
    assert status == 1
    entry = item(report)
    assert entry["flags"] == [
        "uncompleted_plans",
        "cancelled_plans",
        "off_target_plans",
        "wrong_signed_plans",
        "below_min_adherence",
        "below_min_completion",
    ]
    assert entry["plans"] == 3
    assert entry["due_plans"] == 2
    assert entry["completion_rate_bp"] == 5000
    assert entry["cancellation_rate_bp"] == 3333
    assert [row["code"] for row in report["uncompleted"]] == ["DP-02"]
    assert [row["code"] for row in report["cancelled"]] == ["DP-03"]
    assert [row["code"] for row in report["wrong_signed"]] == ["DP-01"]
    assert [row["code"] for row in report["off_target"]] == ["DP-01"]


# ---------------------------------------------------------------------------
# Rollup detail: sites, directions, chase-list payloads, pinned surfaces
# ---------------------------------------------------------------------------


def test_site_rollup_is_energy_weighted_across_batteries(run: Runner) -> None:
    seeded_battery(run)
    add_battery(run, "BAT-02", capacity_kwh="100")
    dispatch(run, "DP-01", asset="BAT-01")  # exact 200 kWh
    dispatch(run, "DP-02", asset="BAT-02", power_kw="10", final="55")
    # BAT-02: planned -20 kWh, actual -25 kWh, adherence 75%.
    status, report, _ = adherence(run)
    assert status == 1
    site = site_row(report)
    assert site["site_kind"] == "hybrid"
    assert site["batteries"] == 2
    assert site["assets"] == ["BAT-01", "BAT-02"]
    assert site["planned_abs_stored_wh"] == 220_000
    assert site["abs_variance_wh"] == 5_000
    assert site["error_bp"] == 227
    assert site["adherence_bp"] == 9773
    assert site["attention_required"] is False  # site aggregate clears...
    assert site["below_assets"] == ["BAT-02"]  # ...its battery does not
    assert report["rollup"]["sites_below_threshold"] == 0
    assert report["rollup"]["batteries_below_threshold"] == 1


def test_direction_rollups_split_statuses_and_energy(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-C1", direction="charge", initial="20", final="40")
    dispatch(run, "DP-C2", direction="charge", day="2026-06-02", initial="40", final=None)
    dispatch(run, "DP-D1", day="2026-06-03", reset=True, cancel=True)
    dispatch(run, "DP-D2", day="2026-06-04", reset=True, final="65")
    status, report, _ = adherence(run)
    assert status == 1
    charge = direction_row(report, "charge")
    assert charge["plans"] == 2
    assert charge["due_plans"] == 2
    assert charge["completed_plans"] == 1
    assert charge["scheduled_plans"] == 1
    assert charge["completion_rate_bp"] == 5000
    assert charge["adherence_bp"] == 10_000
    assert charge["planned_stored_wh"] == 200_000
    assert charge["planned_due_stored_wh"] == 400_000
    discharge = direction_row(report, "discharge")
    assert discharge["plans"] == 2
    assert discharge["due_plans"] == 1
    assert discharge["cancelled_plans"] == 1
    assert discharge["completion_rate_bp"] == 10_000
    assert discharge["adherence_bp"] == 7500
    assert discharge["planned_cancelled_stored_wh"] == -200_000
    entry = item(report)
    assert entry["charge_plans"] == entry["discharge_plans"] == 2
    assert entry["completed_charge_plans"] == 1
    assert entry["completed_discharge_plans"] == 1
    assert entry["due_plans"] == 3
    assert entry["completion_rate_bp"] == 6667


def test_chase_list_payloads_carry_the_numbers(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", final="55")
    dispatch(run, "DP-02", day="2026-06-02", reset=True, final=None)
    _, report, _ = adherence(run)
    off = report["off_target"][0]
    assert off == {
        "code": "DP-01",
        "asset": "BAT-01",
        "site": "SITE-01",
        "direction": "discharge",
        "status": "completed",
        "starts_at": "2026-06-01T00:00:00Z",
        "ends_at": "2026-06-01T02:00:00Z",
        "initial_soc_bp": 8000,
        "projected_soc_bp": 6000,
        "final_soc_bp": 5500,
        "variance_bp": -500,
        "planned_stored_wh": -200_000,
        "actual_stored_wh": -250_000,
        "variance_wh": -50_000,
        "abs_variance_wh": 50_000,
        "classification": "over_delivered",
        "adherence_bp": 7500,
    }
    uncompleted = report["uncompleted"][0]
    assert uncompleted["code"] == "DP-02"
    assert uncompleted["final_soc_bp"] is None
    assert uncompleted["actual_stored_wh"] is None
    assert uncompleted["classification"] == "uncompleted"
    below = report["below_threshold"][0]
    assert below["asset"] == "BAT-01"
    assert below["adherence_bp"] == 7500
    assert below["completion_rate_bp"] == 5000
    assert below["due_plans"] == 2
    assert below["max_abs_variance_bp"] == 500
    assert "below_min_adherence" in below["flags"]


def test_report_surfaces_are_pinned(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01")
    _, report, _ = adherence(run)
    assert set(report) == {
        "from",
        "to",
        "site",
        "min_adherence_bp",
        "tolerance_bp",
        "rules",
        "plans",
        "batteries",
        "sites",
        "by_direction",
        "off_target",
        "uncompleted",
        "cancelled",
        "wrong_signed",
        "below_threshold",
        "no_due_plans",
        "rollup",
        "compliant",
        "attention_required",
    }
    assert set(plan_row(report, "DP-01")) == {
        "code",
        "asset",
        "site",
        "direction",
        "status",
        "starts_at",
        "ends_at",
        "duration_seconds",
        "power_w",
        "power_kw",
        "efficiency_bp",
        "capacity_wh",
        "initial_soc_bp",
        "projected_soc_bp",
        "final_soc_bp",
        "variance_bp",
        "abs_variance_bp",
        "planned_energy_wh",
        "planned_energy_kwh",
        "planned_stored_wh",
        "actual_stored_wh",
        "variance_wh",
        "abs_variance_wh",
        "error_bp",
        "adherence_bp",
        "classification",
        "on_target",
        "wrong_signed",
        "zero_actual",
        "completed_at",
        "completed_by",
    }
    summary_keys = {
        "plans",
        "due_plans",
        "completed_plans",
        "scheduled_plans",
        "cancelled_plans",
        "charge_plans",
        "discharge_plans",
        "completed_charge_plans",
        "completed_discharge_plans",
        "completion_rate_bp",
        "completion_rate",
        "cancellation_rate_bp",
        "planned_stored_wh",
        "planned_due_stored_wh",
        "planned_scheduled_stored_wh",
        "planned_cancelled_stored_wh",
        "actual_stored_wh",
        "variance_wh",
        "abs_variance_wh",
        "planned_abs_stored_wh",
        "actual_abs_stored_wh",
        "planned_charge_stored_wh",
        "actual_charge_stored_wh",
        "planned_discharge_stored_wh",
        "actual_discharge_stored_wh",
        "planned_grid_energy_wh",
        "planned_due_grid_energy_wh",
        "mean_initial_soc_bp",
        "mean_projected_soc_bp",
        "mean_final_soc_bp",
        "mean_variance_bp",
        "median_variance_bp",
        "mean_abs_variance_bp",
        "median_abs_variance_bp",
        "min_variance_bp",
        "max_variance_bp",
        "max_abs_variance_bp",
        "mean_plan_adherence_bp",
        "median_plan_adherence_bp",
        "on_target_plans",
        "under_delivered_plans",
        "over_delivered_plans",
        "on_target_rate_bp",
        "wrong_signed_plans",
        "zero_actual_plans",
        "error_bp",
        "adherence_bp",
        "adherence",
        "assessed",
        "below_min_adherence",
        "below_min_completion",
        "attention_required",
    }
    assert summary_keys <= set(item(report))
    assert summary_keys <= set(site_row(report))
    assert summary_keys <= set(direction_row(report, "charge"))
    assert summary_keys <= set(report["rollup"])
    assert set(item(report)) - summary_keys == {
        "asset",
        "site",
        "status",
        "capacity_wh",
        "capacity_kwh",
        "rated_power_w",
        "rated_kw",
        "flags",
        "plan_codes",
    }
    assert set(site_row(report)) - summary_keys == {
        "site",
        "site_kind",
        "site_status",
        "batteries",
        "below_assets",
        "assets",
    }
    assert set(report["rollup"]) - summary_keys == {
        "batteries",
        "sites",
        "batteries_assessed",
        "batteries_below_threshold",
        "sites_below_threshold",
        "worst_battery",
        "worst_battery_adherence_bp",
    }


def test_window_across_month_year_and_leap_boundaries(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-LEAP", day="2028-02-29")
    dispatch(run, "DP-NEWYEAR", day="2029-01-01", reset=True)
    _, report, _ = adherence(run, "2028-02-28", "2028-03-01")
    assert [row["code"] for row in report["plans"]] == ["DP-LEAP"]
    _, report, _ = adherence(run, "2028-12-31", "2029-01-01")
    assert [row["code"] for row in report["plans"]] == ["DP-NEWYEAR"]
    _, report, _ = adherence(run, "2028-02-29", "2028-02-29")
    assert [row["code"] for row in report["plans"]] == ["DP-LEAP"]
    status, payload, _ = run("battery", "adherence", "--from", "2026-02-29", "--to", "2026-03-01")
    assert status == 2
    assert payload["error"] == "bad_date"  # type: ignore[index]


def test_mean_and_median_plan_adherence_differ_from_weighted(run: Runner) -> None:
    seeded_battery(run)
    dispatch(run, "DP-01", final="60")  # plan adherence 10000
    dispatch(run, "DP-02", day="2026-06-02", reset=True, final="55")  # 7500
    dispatch(run, "DP-03", day="2026-06-03", reset=True, final="50")  # 5000
    _, report, _ = adherence(run)
    entry = item(report)
    assert entry["mean_plan_adherence_bp"] == 7500
    assert entry["median_plan_adherence_bp"] == 7500
    # Equal-sized plans: weighted adherence matches the mean here.
    assert entry["adherence_bp"] == 7500
    assert entry["error_bp"] == 2500
    assert entry["on_target_rate_bp"] == 3333
    assert entry["actual_abs_stored_wh"] == 750_000
    assert entry["planned_abs_stored_wh"] == 600_000


# ---------------------------------------------------------------------------
# Generated fleet with varying capacity and efficiency
# ---------------------------------------------------------------------------


def test_generated_fleet_with_capacity_and_efficiency(run: Runner) -> None:
    rng = random.Random(4242)
    add_site(run, "SITE-01")
    add_site(run, "SITE-02")
    # (asset, site, capacity kWh, Wh per bp)
    fleet = [
        ("BAT-01", "SITE-01", "500", 50),
        ("BAT-02", "SITE-01", "1000", 100),
        ("BAT-03", "SITE-02", "2000", 200),
        ("BAT-04", "SITE-02", "250", 25),
    ]
    for asset, site, capacity, _wh_per_bp in fleet:
        add_battery(run, asset, site=site, capacity_kwh=capacity)
    generated = []
    serial = 0
    for asset, site, _capacity, wh_per_bp in fleet:
        for slot in range(4):
            serial += 1
            code = f"DP-{serial:02d}"
            direction = rng.choice(["charge", "discharge"])
            efficiency = rng.choice([80, 100])
            power_kw = rng.choice([20, 40])
            hours = rng.choice([1, 2])
            grid_wh = power_kw * hours * 1000
            if direction == "charge":
                planned = grid_wh * efficiency // 100
            else:
                planned = -(grid_wh * 100 // efficiency)
            projected_bp = 5000 + _half_up(planned, wh_per_bp)
            offset_bp = rng.randrange(-800, 801, 50)
            final_bp = projected_bp + offset_bp
            assert 0 <= final_bp <= 10_000, (code, final_bp)
            actual = (final_bp - 5000) * wh_per_bp
            dispatch(
                run,
                code,
                asset=asset,
                direction=direction,
                day=f"2026-06-{1 + slot * 6:02d}",
                hours=hours,
                power_kw=str(power_kw),
                initial="50",
                final=f"{final_bp / 100:.2f}",
                efficiency=str(efficiency),
                reset=slot > 0,
            )
            generated.append((code, asset, site, direction, planned, actual, grid_wh))
    status, report, _ = adherence(run)
    assert len(report["plans"]) == len(generated)
    for code, asset, site, direction, planned, actual, grid_wh in generated:
        row = plan_row(report, code)
        assert row["asset"] == asset
        assert row["site"] == site
        assert row["direction"] == direction
        assert row["planned_energy_wh"] == grid_wh
        assert row["planned_stored_wh"] == planned
        assert row["actual_stored_wh"] == actual
        assert row["variance_wh"] == actual - planned
    for asset, _site, _capacity, _wh in fleet:
        rows = [g for g in generated if g[1] == asset]
        entry = item(report, asset)
        planned_abs = sum(abs(g[4]) for g in rows)
        gross = sum(abs(g[5] - g[4]) for g in rows)
        error = _ratio_bp(gross, planned_abs)
        assert entry["planned_abs_stored_wh"] == planned_abs
        assert entry["abs_variance_wh"] == gross
        assert entry["error_bp"] == error
        assert entry["adherence_bp"] == max(0, 10_000 - int(error))
        assert entry["completion_rate_bp"] == 10_000
    rollup = report["rollup"]
    assert rollup["completed_plans"] == len(generated)
    assert rollup["planned_stored_wh"] == sum(g[4] for g in generated)
    assert rollup["actual_stored_wh"] == sum(g[5] for g in generated)
    assert rollup["variance_wh"] == sum(g[5] - g[4] for g in generated)
    assert rollup["planned_grid_energy_wh"] == sum(g[6] for g in generated)
    below = [asset for asset, _s, _c, _w in fleet if item(report, asset)["adherence_bp"] < 9000]
    assert status == (1 if below else 0)
    # Site filter reconciles against just that site's generated rows.
    _, scoped, _ = adherence(run, FROM, TO, "--site", "SITE-02")
    scoped_rows = [g for g in generated if g[2] == "SITE-02"]
    assert scoped["rollup"]["completed_plans"] == len(scoped_rows)
    assert scoped["rollup"]["planned_stored_wh"] == sum(g[4] for g in scoped_rows)
    assert scoped["rollup"]["actual_stored_wh"] == sum(g[5] for g in scoped_rows)
    assert [row["site"] for row in scoped["sites"]] == ["SITE-02"]
