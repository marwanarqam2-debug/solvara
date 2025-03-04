"""Nexus systems and pumping runs: promises and specific energy."""

from __future__ import annotations

from tests.conftest import Runner, err, ok

SYSTEM = (
    "avnxsystem add {code} --site {site} --name NorthPivot"
    " --water-source {source} --irrigation-method {method}"
    " --irrigated-area-ha {area} --pump-power-kw {pump}"
    " --storage-capacity-litres {storage} --daily-budget-litres {budget}"
    " --target-solar-share-percent {target} --max-energy-wh-per-m3 {ceiling}"
    "{commissioned}"
)
RUN = (
    "avnxrun add {code} --system {system} --run-on {run_on}"
    " --energy-source {source} --duration-minutes {duration}"
    " --water-litres {water} --energy-kwh {energy} --solar-kwh {solar}"
)


def add_system(run: Runner, code: str = "NX-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "code": code,
        "site": "SITE-01",
        "source": "borehole",
        "method": "pivot",
        "area": "40",
        "pump": "30",
        "storage": "900000",
        "budget": "300000",
        "target": "70",
        "ceiling": "400",
        "commissioned": " --commissioned-on 2026-06-01",
    }
    fields.update(over)
    return ok(run, SYSTEM.format(**fields))["avnx_system"]


def active_system(run: Runner, code: str = "NX-01") -> None:
    add_system(run, code=code)
    ok(run, f"avnxsystem status {code} active")


def add_run(run: Runner, code: str = "RUN-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "code": code,
        "system": "NX-01",
        "run_on": "2026-07-01",
        "source": "mixed",
        "duration": "600",
        "water": "200000",
        "energy": "60",
        "solar": "45",
    }
    fields.update(over)
    return ok(run, RUN.format(**fields))["avnx_run"]


def test_system_promises_and_derivations(seeded: Runner) -> None:
    system = add_system(seeded)
    assert system["status"] == "draft" and system["site"] == "SITE-01"
    assert system["daily_budget_m3_milli"] == 300_000
    assert system["storage_days_milli"] == 3000
    assert system["budget_litres_per_ha_milli"] == 7_500_000
    assert system["max_daily_energy_wh"] == 120_000
    listed = ok(seeded, "avnxsystem list --site SITE-01 --water-source borehole")
    assert [row["code"] for row in listed["avnx_systems"]] == ["NX-01"]
    assert err(seeded, "avnxsystem show NX-99") == "avnx_system_not_found"
    bad = SYSTEM.format(
        code="NX-02",
        site="SITE-01",
        source="canal",
        method="drip",
        area="10",
        pump="10",
        storage="1000",
        budget="5000",
        target="50",
        ceiling="20000",
        commissioned="",
    )
    assert err(seeded, bad) == "avnx_specific_energy_out_of_range"


def test_system_activation_and_retirement_gate(seeded: Runner) -> None:
    add_system(seeded, commissioned="")
    assert err(seeded, "avnxsystem status NX-01 active") == "avnx_system_not_commissioned"
    ok(seeded, "avnxsystem status NX-01 retired")
    assert err(seeded, "avnxsystem status NX-01 active") == "bad_transition"
    active_system(seeded, code="NX-02")
    ok(seeded, "avnxsystem status NX-02 suspended")
    ok(seeded, "avnxsystem status NX-02 active")


def test_run_specific_energy_and_solar_share(seeded: Runner) -> None:
    active_system(seeded)
    run = add_run(seeded)
    # 60 kWh over 200 m3 is 300 Wh/m3, inside the 400 ceiling.
    assert run["specific_energy_wh_per_m3"] == 300
    assert run["solar_share_bp"] == 7500 and run["meets_solar_target"] is True
    assert run["grid_wh"] == 15_000 and run["budget_share_bp"] == 6667
    assert run["flow_litres_per_minute_milli"] == 333_333
    # 100 kWh over 200 m3 breaches the ceiling at 500 Wh/m3.
    thirsty = RUN.format(
        code="RUN-02",
        system="NX-01",
        run_on="2026-07-01",
        source="mixed",
        duration="600",
        water="200000",
        energy="100",
        solar="50",
    )
    assert err(seeded, thirsty) == "avnx_specific_energy_above_ceiling"
    # Pump power caps energy over the duration: 30 kW for 60 min.
    overpowered = RUN.format(
        code="RUN-02",
        system="NX-01",
        run_on="2026-07-01",
        source="grid",
        duration="60",
        water="200000",
        energy="31",
        solar="0",
    )
    assert err(seeded, overpowered) == "avnx_energy_exceeds_pump_power"
    mismatched = RUN.format(
        code="RUN-02",
        system="NX-01",
        run_on="2026-07-01",
        source="solar_direct",
        duration="600",
        water="200000",
        energy="60",
        solar="45",
    )
    assert err(seeded, mismatched) == "avnx_solar_share_mismatch"


def test_run_confirmation_daily_budget(seeded: Runner) -> None:
    active_system(seeded)
    add_run(seeded)
    add_run(seeded, code="RUN-02", water="150000", energy="45", solar="45")
    # Creator cannot confirm; a second person can, dated on/after run.
    assert err(seeded, "avnxrun status RUN-01 confirmed --on 2026-07-01") == "segregation_of_duties"
    status, payload, _ = seeded(
        *["avnxrun", "status", "RUN-01", "confirmed", "--on", "2026-06-30"], actor="ops.two"
    )
    assert status == 2 and payload["error"] == "avnx_confirmed_before_run"  # type: ignore[index]
    ok(seeded, "avnxrun status RUN-01 confirmed --on 2026-07-01", actor="ops.two")
    # 200k confirmed + 150k would pass the 300k daily budget.
    status, payload, _ = seeded(
        *["avnxrun", "status", "RUN-02", "confirmed", "--on", "2026-07-01"], actor="ops.two"
    )
    assert status == 1 and payload["error"] == "avnx_daily_budget_exceeded"  # type: ignore[index]
    ok(seeded, "avnxrun status RUN-01 completed")
    listed = ok(seeded, "avnxrun list --system NX-01 --status completed")
    assert [row["code"] for row in listed["avnx_runs"]] == ["RUN-01"]
    # Retiring is refused while a run is confirmed.
    add_run(seeded, code="RUN-03", run_on="2026-07-02")
    ok(seeded, "avnxrun status RUN-03 confirmed --on 2026-07-02", actor="ops.two")
    assert err(seeded, "avnxsystem status NX-01 retired") == "avnx_system_commitments_open"
