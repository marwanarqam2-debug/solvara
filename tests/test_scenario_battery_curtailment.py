"""End-to-end curtailment day: grid limit, battery soak, evening sale.

When the grid operator curtails the site, the battery is the shock
absorber: charge through the limited window instead of spilling,
then discharge into the evening.  These scenarios chain the
curtailment register, the effective-limit query, dispatch plans
with state-of-charge continuity, and the SoC report, and check the
energy arithmetic survives the hand-offs -- stored watt-hours are
efficiency-adjusted, discharge draws more than it delivers, and a
plan that would break SoC continuity refuses instead of guessing.
"""

from tests.conftest import Runner, command, err, ok

_CHARGE = {
    "--asset": "BAT-01",
    "--direction": "charge",
    "--starts-at": "2026-01-10T10:00:00Z",
    "--ends-at": "2026-01-10T12:00:00Z",
    "--power-kw": "100",
    "--initial-soc-percent": "40",
    "--efficiency-percent": "92.5",
}


def _plan(run: Runner, code: str = "DP-01", **over: str) -> tuple[int, object, str]:
    return command(run, ("battery", "plan"), _CHARGE, code, **over)


def _curtail(run: Runner, code: str = "CUR-01") -> dict:  # type: ignore[type-arg]
    return ok(
        run,
        f"curtailment add {code} --site SITE-01"
        " --starts-at 2026-01-10T10:00:00Z --ends-at 2026-01-10T14:00:00Z"
        " --limit-kw 250 --reason GridMaintenance",
    )["curtailment"]


def _limit_w(run: Runner, at: str) -> int:
    return ok(run, f"limit --site SITE-01 --at {at}")["limit"]["effective_limit_w"]


def test_curtailment_day_charge_soak_then_evening_discharge(seeded: Runner) -> None:
    # Before any completed plan the SoC is honestly unknown: a
    # partial answer (exit 1), not a fabricated zero.
    status, payload, _ = seeded("battery", "soc", "BAT-01")
    assert status == 1 and payload["battery_soc"]["known"] is False  # type: ignore[index]

    curtailment = _curtail(seeded)
    assert curtailment["limit_w"] == 250_000
    assert _limit_w(seeded, "2026-01-10T09:00:00Z") == 1_000_000
    assert _limit_w(seeded, "2026-01-10T12:00:00Z") == 250_000
    assert _limit_w(seeded, "2026-01-10T14:00:00Z") == 1_000_000
    estimate = ok(seeded, "curtailment estimate CUR-01")["estimate"]
    # 750 kW operating against a 250 kW limit for four hours bounds
    # the spill at 2,000 kWh; the battery can only soak part of it.
    assert estimate["estimated_curtailed_wh"] == 2_000_000

    status, payload, _ = _plan(seeded)
    assert status == 0
    charge = payload["dispatch_plan"]  # type: ignore[index]
    assert charge["energy_wh"] == 200_000
    assert charge["energy_wh"] < estimate["estimated_curtailed_wh"]
    # 200 kWh in at 92.5% stores 185 kWh: 40% -> 58.50% of 1 MWh.
    assert charge["stored_wh"] == 185_000 and charge["projected_soc_bp"] == 5850
    completed = ok(seeded, "battery complete DP-01 --final-soc-percent 57")["dispatch_plan"]
    assert completed["variance_bp"] == -150

    # The evening discharge must start from the measured 57%, not
    # from the projection and not from a convenient round number.
    discharge = {
        "--direction": "discharge",
        "--starts-at": "2026-01-10T18:00:00Z",
        "--ends-at": "2026-01-10T19:00:00Z",
        "--efficiency-percent": "90",
    }
    status, payload, _ = _plan(seeded, "DP-02", **discharge, **{"--initial-soc-percent": "58.5"})
    assert status == 1 and payload["error"] == "soc_discontinuity"  # type: ignore[index]
    status, payload, _ = _plan(seeded, "DP-02", **discharge, **{"--initial-soc-percent": "57"})
    assert status == 0
    evening = payload["dispatch_plan"]  # type: ignore[index]
    # Delivering 100 kWh at 90% draws 111,111 Wh from the cells.
    assert evening["stored_wh"] == -111_111
    assert evening["projected_soc_bp"] == 4589
    ok(seeded, "battery complete DP-02 --final-soc-percent 46")

    report = ok(seeded, "battery soc BAT-01")["battery_soc"]
    assert report["known"] is True and report["soc_bp"] == 4600
    assert report["charged_wh"] == 185_000
    assert report["discharged_wh"] == 111_111
    assert report["completed_plans"] == 2
    # Net stored energy is the difference of the two legs.
    assert report["charged_wh"] - report["discharged_wh"] == 73_889
    audit = ok(seeded, "audit --entity dispatch_plan")["audit"]
    assert [entry["action"] for entry in audit] == [
        "battery.plan",
        "battery.complete",
        "battery.plan",
        "battery.complete",
    ]


def test_cancelled_curtailment_and_plan_restore_the_day(seeded: Runner) -> None:
    _curtail(seeded)
    assert _limit_w(seeded, "2026-01-10T12:00:00Z") == 250_000
    ok(seeded, "curtailment cancel CUR-01")
    # Cancelling restores the full grid limit inside the old window,
    # and the cancelled record stays listed for the audit trail.
    assert _limit_w(seeded, "2026-01-10T12:00:00Z") == 1_000_000
    assert err(seeded, "curtailment cancel CUR-01") == "already_in_status"
    assert ok(seeded, "curtailment list --site SITE-01")["count"] == 1

    assert _plan(seeded)[0] == 0
    # An overlapping plan for the same battery refuses...
    status, payload, _ = _plan(
        seeded,
        "DP-02",
        **{"--starts-at": "2026-01-10T11:00:00Z", "--ends-at": "2026-01-10T13:00:00Z"},
    )
    assert status == 1 and payload["error"] == "dispatch_overlap"  # type: ignore[index]
    # ...until the first plan is cancelled, which frees its window
    # and leaves SoC continuity exactly as it was (still unknown).
    ok(seeded, "battery cancel DP-01")
    assert _plan(seeded, "DP-02")[0] == 0
    scheduled = ok(seeded, "battery list --asset BAT-01 --status scheduled")
    assert [plan["code"] for plan in scheduled["dispatch_plans"]] == ["DP-02"]
    status, payload, _ = seeded("battery", "soc", "BAT-01")
    assert status == 1 and payload["battery_soc"]["known"] is False  # type: ignore[index]


def test_soc_reset_after_recalibration_needs_a_note(seeded: Runner) -> None:
    assert _plan(seeded)[0] == 0
    ok(seeded, "battery complete DP-01 --final-soc-percent 57")
    # Next day the BMS was recalibrated and now reads 30%: planning
    # from 30% without explaining the jump refuses...
    reset = {
        "--starts-at": "2026-01-11T10:00:00Z",
        "--ends-at": "2026-01-11T11:00:00Z",
        "--power-kw": "50",
        "--initial-soc-percent": "30",
    }
    status, payload, _ = _plan(seeded, "DP-02", **reset)
    assert status == 1 and payload["error"] == "soc_discontinuity"  # type: ignore[index]
    status, payload, _ = _plan(seeded, "DP-02", **reset, **{"--soc-reset": None})  # type: ignore[arg-type]
    assert status == 2 and payload["error"] == "note_required"  # type: ignore[index]
    # ...but with the reset flag and a note it plans, and completing
    # it re-anchors continuity at the new measured SoC.
    status, payload, _ = _plan(
        seeded,
        "DP-02",
        **reset,
        **{"--soc-reset": None, "--note": "BmsRecalibrated"},  # type: ignore[arg-type]
    )
    assert status == 0
    ok(seeded, "battery complete DP-02 --final-soc-percent 34")
    report = ok(seeded, "battery soc BAT-01")["battery_soc"]
    assert report["soc_bp"] == 3400 and report["completed_plans"] == 2


def test_three_day_dispatch_chain_keeps_soc_continuity(seeded: Runner) -> None:
    # Day one: charge from 40%, measured 57% (as in the curtailment
    # scenario).  Day two: discharge, measured 46%.  Day three:
    # charge again from that measured 46% -- continuity is a chain
    # across days, not a per-plan convenience.
    assert _plan(seeded)[0] == 0
    ok(seeded, "battery complete DP-01 --final-soc-percent 57")
    evening = {
        "--direction": "discharge",
        "--starts-at": "2026-01-11T18:00:00Z",
        "--ends-at": "2026-01-11T19:00:00Z",
        "--efficiency-percent": "90",
        "--initial-soc-percent": "57",
    }
    assert _plan(seeded, "DP-02", **evening)[0] == 0
    ok(seeded, "battery complete DP-02 --final-soc-percent 46")
    # Planning day three from the day-one projection refuses.
    stale = {
        "--starts-at": "2026-01-12T10:00:00Z",
        "--ends-at": "2026-01-12T11:00:00Z",
        "--power-kw": "50",
        "--initial-soc-percent": "58.5",
    }
    status, payload, _ = _plan(seeded, "DP-03", **stale)
    assert status == 1 and payload["error"] == "soc_discontinuity"  # type: ignore[index]
    status, payload, _ = _plan(seeded, "DP-03", **{**stale, "--initial-soc-percent": "46"})
    assert status == 0
    # 50 kW for an hour at 92.5% stores 46,250 Wh: 46% -> 50.63%.
    plan = payload["dispatch_plan"]  # type: ignore[index]
    assert plan["stored_wh"] == 46_250 and plan["projected_soc_bp"] == 5063
    ok(seeded, "battery complete DP-03 --final-soc-percent 50")
    report = ok(seeded, "battery soc BAT-01")["battery_soc"]
    assert report["completed_plans"] == 3 and report["soc_bp"] == 5000
    assert report["charged_wh"] == 185_000 + 46_250
    assert report["discharged_wh"] == 111_111
