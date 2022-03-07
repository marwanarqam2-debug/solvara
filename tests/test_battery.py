"""Battery dispatch: projection math, SoC continuity, lifecycle, CLI."""

from solvara.battery import projection
from tests.conftest import Runner


def _plan(run: Runner, code: str = "DP-01", **over: str) -> tuple[int, object, str]:
    fields = {
        "--asset": "BAT-01",
        "--direction": "charge",
        "--starts-at": "2026-01-01T00:00:00Z",
        "--ends-at": "2026-01-01T02:00:00Z",
        "--power-kw": "100",
        "--initial-soc-percent": "40",
        "--efficiency-percent": "92.5",
    }
    fields.update(over)
    argv = ["battery", "plan", code]
    for flag, value in fields.items():
        if value:
            argv += [flag, value]
    return run(*argv)


def test_projection_math_is_exact() -> None:
    # 100 kW for 2 h at 92.5% into a 1000 kWh battery from 40%.
    assert projection(
        direction="charge",
        power_w=100_000,
        seconds=7200,
        efficiency_bp=9250,
        capacity_wh=1_000_000,
        initial_soc_bp=4000,
    ) == (200_000, 185_000, 5850)
    # Discharge draws more than it delivers: 100 kWh out at 90%.
    energy, stored, projected = projection(
        direction="discharge",
        power_w=100_000,
        seconds=3600,
        efficiency_bp=9000,
        capacity_wh=1_000_000,
        initial_soc_bp=5700,
    )
    assert (energy, stored, projected) == (100_000, -111_111, 4589)


def test_charge_complete_and_soc_report(seeded: Runner) -> None:
    status, payload, _ = seeded("battery", "soc", "BAT-01")
    assert status == 1  # unknown SoC is partial, not success
    assert payload["battery_soc"]["known"] is False  # type: ignore[index]
    assert payload["battery_soc"]["soc_bp"] is None  # type: ignore[index]

    status, payload, _ = _plan(seeded)
    assert status == 0
    plan = payload["dispatch_plan"]  # type: ignore[index]
    assert plan["energy_wh"] == 200_000
    assert plan["stored_wh"] == 185_000
    assert plan["projected_soc_bp"] == 5850
    assert plan["projected_soc"] == "58.50%"
    assert plan["variance_bp"] is None

    status, payload, _ = seeded("battery", "complete", "DP-01", "--final-soc-percent", "57")
    assert status == 0
    plan = payload["dispatch_plan"]  # type: ignore[index]
    assert plan["status"] == "completed"
    assert plan["variance_bp"] == -150
    assert plan["completed_by"] == "ops.lead"

    status, payload, _ = seeded("battery", "soc", "BAT-01")
    assert status == 0
    report = payload["battery_soc"]  # type: ignore[index]
    assert report["known"] is True
    assert report["soc_bp"] == 5700
    assert report["charged_wh"] == 185_000
    assert report["discharged_wh"] == 0
    assert report["completed_plans"] == 1


def test_discharge_requires_soc_continuity(seeded: Runner) -> None:
    assert _plan(seeded)[0] == 0
    assert seeded("battery", "complete", "DP-01", "--final-soc-percent", "57")[0] == 0
    discharge = {
        "--direction": "discharge",
        "--starts-at": "2026-01-01T03:00:00Z",
        "--ends-at": "2026-01-01T04:00:00Z",
        "--efficiency-percent": "90",
    }
    # Initial SoC must match the measured 57% the charge left behind.
    status, payload, _ = _plan(seeded, "DP-02", **discharge, **{"--initial-soc-percent": "50"})
    assert status == 1
    assert payload["error"] == "soc_discontinuity"  # type: ignore[index]
    status, payload, _ = _plan(seeded, "DP-02", **discharge, **{"--initial-soc-percent": "57"})
    assert status == 0
    assert payload["dispatch_plan"]["projected_soc_bp"] == 4589  # type: ignore[index]
    assert seeded("battery", "complete", "DP-02", "--final-soc-percent", "46")[0] == 0
    status, payload, _ = seeded("battery", "soc", "BAT-01")
    report = payload["battery_soc"]  # type: ignore[index]
    assert report["discharged_wh"] == 111_111
    assert report["equivalent_cycles_bp"] == 1111


def test_soc_reset_requires_note(seeded: Runner) -> None:
    assert _plan(seeded)[0] == 0
    assert seeded("battery", "complete", "DP-01", "--final-soc-percent", "57")[0] == 0
    later = {"--starts-at": "2026-01-02T00:00:00Z", "--ends-at": "2026-01-02T01:00:00Z"}
    status, payload, _ = seeded(
        "battery",
        "plan",
        "DP-02",
        "--asset",
        "BAT-01",
        "--direction",
        "charge",
        "--power-kw",
        "50",
        "--initial-soc-percent",
        "30",
        "--soc-reset",
        "--starts-at",
        later["--starts-at"],
        "--ends-at",
        later["--ends-at"],
    )
    assert status == 2
    assert payload["error"] == "note_required"  # type: ignore[index]
    status, payload, _ = seeded(
        "battery",
        "plan",
        "DP-02",
        "--asset",
        "BAT-01",
        "--direction",
        "charge",
        "--power-kw",
        "50",
        "--initial-soc-percent",
        "30",
        "--soc-reset",
        "--note",
        "BMS recalibrated",
        "--starts-at",
        later["--starts-at"],
        "--ends-at",
        later["--ends-at"],
    )
    assert status == 0


def test_plan_conflicts_and_validation(seeded: Runner) -> None:
    assert _plan(seeded)[0] == 0
    cases = [
        (
            {"--starts-at": "2026-01-01T01:00:00Z", "--ends-at": "2026-01-01T03:00:00Z"},
            1,
            "dispatch_overlap",
        ),
        ({"--power-kw": "300"}, 1, "power_above_rated"),
        ({"--asset": "PV-01"}, 1, "asset_kind_mismatch"),
        ({"--asset": "NOPE-01"}, 1, "asset_not_found"),
        ({"--initial-soc-percent": "101"}, 2, "soc_out_of_range"),
        ({"--efficiency-percent": "0"}, 2, "efficiency_out_of_range"),
        ({"--initial-soc-percent": "58.5", "--max-soc-percent": "60"}, 1, "soc_out_of_range"),
        ({"--ends-at": "2026-01-01T00:00:00Z"}, 2, "bad_period"),
    ]
    for index, (over, want_status, want_error) in enumerate(cases):
        # Move non-overlap cases to a free window so only the rule under
        # test can fire.
        over.setdefault("--starts-at", "2026-01-03T00:00:00Z")
        over.setdefault("--ends-at", "2026-01-03T02:00:00Z")
        status, payload, _ = _plan(seeded, f"DP-X{index}", **over)
        assert status == want_status, over
        assert payload["error"] == want_error, over  # type: ignore[index]
    # Duplicate code and fractional watt-hour windows are refused.
    status, payload, _ = _plan(
        seeded,
        "DP-01",
        **{"--starts-at": "2026-01-04T00:00:00Z", "--ends-at": "2026-01-04T02:00:00Z"},
    )
    assert (status, payload["error"]) == (1, "duplicate_code")  # type: ignore[index]
    status, payload, _ = _plan(
        seeded,
        "DP-FRAC",
        **{
            "--starts-at": "2026-01-05T00:00:00Z",
            "--ends-at": "2026-01-05T00:01:00Z",
            "--power-kw": "0.001",
        },
    )
    assert (status, payload["error"]) == (2, "fractional_unit")  # type: ignore[index]


def test_cancel_list_show_and_audit(seeded: Runner) -> None:
    assert _plan(seeded)[0] == 0
    status, payload, _ = seeded("battery", "cancel", "DP-01")
    assert status == 0
    assert payload["dispatch_plan"]["status"] == "cancelled"  # type: ignore[index]
    status, payload, _ = seeded("battery", "complete", "DP-01", "--final-soc-percent", "50")
    assert (status, payload["error"]) == (1, "already_in_status")  # type: ignore[index]
    status, payload, _ = seeded("battery", "cancel", "DP-01")
    assert status == 1
    # A cancelled plan frees its window and breaks no SoC continuity.
    assert _plan(seeded, "DP-02")[0] == 0
    status, payload, _ = seeded("battery", "list", "--asset", "BAT-01", "--status", "scheduled")
    assert status == 0
    assert payload["count"] == 1  # type: ignore[index]
    assert payload["dispatch_plans"][0]["code"] == "DP-02"  # type: ignore[index]
    status, payload, _ = seeded("battery", "show", "DP-02")
    assert status == 0
    assert payload["dispatch_plan"]["code"] == "DP-02"  # type: ignore[index]
    status, payload, _ = seeded("battery", "show", "NOPE-01")
    assert (status, payload["error"]) == (1, "dispatch_plan_not_found")  # type: ignore[index]
    status, payload, _ = seeded("battery", "soc", "PV-01")
    assert (status, payload["error"]) == (1, "asset_kind_mismatch")  # type: ignore[index]
    status, payload, _ = seeded("audit", "--entity", "dispatch_plan")
    assert status == 0
    actions = [entry["action"] for entry in payload["audit"]]  # type: ignore[index]
    assert actions == ["battery.plan", "battery.cancel", "battery.plan"]


def test_battery_text_output(seeded: Runner) -> None:
    status, _, text = seeded(
        "battery",
        "plan",
        "DP-01",
        "--asset",
        "BAT-01",
        "--direction",
        "charge",
        "--starts-at",
        "2026-01-01T00:00:00Z",
        "--ends-at",
        "2026-01-01T02:00:00Z",
        "--power-kw",
        "100",
        "--initial-soc-percent",
        "40",
        "--efficiency-percent",
        "92.5",
        as_json=False,
    )
    assert status == 0
    assert "projected SoC  58.50%" in text
