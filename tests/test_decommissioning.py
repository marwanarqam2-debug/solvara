"""Decommissioning: blockers, ordered steps, approval, site guard."""

from solvara.decommissioning import STEPS
from tests.conftest import Runner


def _start(run: Runner, code: str = "DEC-01", asset: str = "PV-01", **over: str):
    fields = {"--asset": asset, "--reason": "end of life"}
    fields.update(over)
    argv = ["decommission", "start", code]
    for flag, value in fields.items():
        if value:
            argv += [flag, value]
    return run(*argv)


def _complete_all(run: Runner, code: str = "DEC-01") -> None:
    for step in STEPS:
        assert run("decommission", "step", code, step)[0] == 0, step


def test_full_decommissioning_flow(seeded: Runner) -> None:
    assert (
        seeded(
            "meter",
            "add",
            "M-GEN-01",
            "--site",
            "SITE-01",
            "--kind",
            "generation",
            "--asset",
            "PV-01",
        )[0]
        == 0
    )
    status, payload, _ = _start(seeded)
    assert status == 0
    plan = payload["decommission_plan"]  # type: ignore[index]
    assert plan["steps_total"] == 5
    assert plan["steps_completed"] == 0
    assert [s["step"] for s in plan["steps"]] == list(STEPS)
    # Operating asset is taken out of service when the plan starts.
    status, payload, _ = seeded("asset", "show", "PV-01")
    assert payload["asset"]["status"] == "maintenance"  # type: ignore[index]
    # Steps must run in order and only once.
    status, payload, _ = seeded("decommission", "step", "DEC-01", "remove")
    assert (status, payload["error"]) == (1, "step_out_of_order")  # type: ignore[index]
    assert seeded("decommission", "step", "DEC-01", "isolate", "--note", "locked out")[0] == 0
    status, payload, _ = seeded("decommission", "step", "DEC-01", "isolate")
    assert (status, payload["error"]) == (1, "already_in_status")  # type: ignore[index]
    # Approval needs all steps and a second person.
    status, payload, _ = seeded("decommission", "approve", "DEC-01", actor="approver")
    assert (status, payload["error"]) == (1, "steps_incomplete")  # type: ignore[index]
    for step in STEPS[1:]:
        assert seeded("decommission", "step", "DEC-01", step)[0] == 0
    status, payload, _ = seeded("decommission", "approve", "DEC-01")
    assert (status, payload["error"]) == (1, "segregation_of_duties")  # type: ignore[index]
    status, payload, _ = seeded("decommission", "approve", "DEC-01", actor="approver")
    assert status == 0
    plan = payload["decommission_plan"]  # type: ignore[index]
    assert plan["status"] == "completed"
    assert plan["retired_meters"] == ["M-GEN-01"]
    status, payload, _ = seeded("asset", "show", "PV-01")
    assert payload["asset"]["status"] == "decommissioned"  # type: ignore[index]
    status, payload, _ = seeded("meter", "show", "M-GEN-01")
    assert payload["meter"]["status"] == "retired"  # type: ignore[index]
    status, payload, _ = _start(seeded, "DEC-02")
    assert (status, payload["error"]) == (1, "already_in_status")  # type: ignore[index]


def test_start_blockers(seeded: Runner) -> None:
    # Open work order blocks.
    assert seeded("work", "add", "WO-01", "--asset", "PV-01", "--title", "Inspect")[0] == 0
    status, payload, _ = _start(seeded)
    assert (status, payload["error"]) == (1, "decommission_blocked")  # type: ignore[index]
    assert "WO-01" in payload["message"]  # type: ignore[index]
    assert seeded("work", "status", "WO-01", "cancelled")[0] == 0
    # Open outage blocks.
    assert (
        seeded(
            "outage", "add", "OUT-01", "--asset", "PV-01", "--starts-at", "2026-01-01T00:00:00Z"
        )[0]
        == 0
    )
    status, payload, _ = _start(seeded)
    assert (status, payload["error"]) == (1, "decommission_blocked")  # type: ignore[index]
    assert seeded("outage", "close", "OUT-01", "--ends-at", "2026-01-02T00:00:00Z")[0] == 0
    # Unresolved fault blocks (and moves the asset to faulted).
    assert (
        seeded(
            "fault",
            "add",
            "FLT-01",
            "--asset",
            "PV-01",
            "--detected-at",
            "2026-01-03T00:00:00Z",
            "--severity",
            "major",
            "--description",
            "inverter trip",
        )[0]
        == 0
    )
    status, payload, _ = _start(seeded)
    assert (status, payload["error"]) == (1, "decommission_blocked")  # type: ignore[index]
    assert seeded("fault", "status", "FLT-01", "resolved", "--resolution", "replaced")[0] == 0
    # Scheduled battery dispatch blocks the battery.
    argv = (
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
    )
    assert seeded(*argv)[0] == 0
    status, payload, _ = _start(seeded, asset="BAT-01")
    assert (status, payload["error"]) == (1, "decommission_blocked")  # type: ignore[index]
    assert seeded("battery", "cancel", "DP-01")[0] == 0
    # Now both assets can start; a second plan for one asset cannot.
    assert _start(seeded)[0] == 0
    status, payload, _ = _start(seeded, "DEC-02")
    assert (status, payload["error"]) == (1, "decommission_in_progress")  # type: ignore[index]
    assert _start(seeded, "DEC-03", asset="BAT-01")[0] == 0


def test_cancel_list_show_and_validation(seeded: Runner) -> None:
    status, payload, _ = _start(seeded, **{"--reason": "   "})
    assert status == 2
    status, payload, _ = _start(seeded, asset="NOPE-01")
    assert (status, payload["error"]) == (1, "asset_not_found")  # type: ignore[index]
    assert _start(seeded)[0] == 0
    status, payload, _ = _start(seeded, asset="BAT-01")
    assert (status, payload["error"]) == (1, "duplicate_code")  # type: ignore[index]
    status, payload, _ = seeded("decommission", "show", "DEC-01", as_json=False)
    assert status == 0
    status, payload, _ = seeded("decommission", "cancel", "DEC-01")
    assert payload["decommission_plan"]["status"] == "cancelled"  # type: ignore[index]
    status, payload, _ = seeded("decommission", "step", "DEC-01", "isolate")
    assert (status, payload["error"]) == (1, "already_in_status")  # type: ignore[index]
    status, payload, _ = seeded("decommission", "list", "--status", "cancelled")
    assert payload["count"] == 1  # type: ignore[index]
    status, payload, _ = seeded("decommission", "show", "NOPE-01")
    assert (status, payload["error"]) == (1, "decommission_plan_not_found")  # type: ignore[index]
    # After cancellation a fresh plan may start.
    assert _start(seeded, "DEC-02")[0] == 0
    status, payload, _ = seeded("audit", "--entity", "decommission_plan")
    actions = [entry["action"] for entry in payload["audit"]]  # type: ignore[index]
    assert actions == ["decommission.start", "decommission.cancel", "decommission.start"]


def test_site_decommission_requires_assets_done(seeded: Runner) -> None:
    status, payload, _ = seeded("site", "status", "SITE-01", "decommissioned")
    assert (status, payload["error"]) == (1, "assets_not_decommissioned")  # type: ignore[index]
    for index, asset in enumerate(("PV-01", "BAT-01"), start=1):
        code = f"DEC-0{index}"
        assert _start(seeded, code, asset=asset)[0] == 0
        _complete_all(seeded, code)
        assert seeded("decommission", "approve", code, actor="approver")[0] == 0
    # Site is operating; decommissioning from operating is allowed once
    # every asset is done.
    status, payload, _ = seeded("site", "status", "SITE-01", "decommissioned")
    assert status == 0
    assert payload["site"]["status"] == "decommissioned"  # type: ignore[index]
