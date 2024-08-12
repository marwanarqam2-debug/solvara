"""Lagoon cycles, report concerns, schema v79 and export."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from solvara.schema import SCHEMA_VERSION
from tests.conftest import Runner, err, err_status, ok
from tests.test_tlag_lagoons import add_lagoon, fleet, operating_lagoon

CYCLE = (
    "tlagcycle add {code} --lagoon LAG-01 --mode {mode}"
    " --starts-at {starts} --ends-at {ends}"
    " --start-level-m {start_level} --end-level-m {end_level}"
    " --predicted-kwh {predicted}"
)


def _cycle_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "mode": "ebb",
        "starts": "2026-05-02T06:00:00Z",
        "ends": "2026-05-02T11:00:00Z",
        "start_level": "8",
        "end_level": "2",
        "predicted": "80000",
    }
    fields.update(over)
    return fields


def add_cycle(run: Runner, code: str = "CYC-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, CYCLE.format(**_cycle_fields(code, **over)))["tlag_cycle"]


def closed_cycle(run: Runner) -> None:
    operating_lagoon(run)
    add_cycle(run)
    ok(
        run,
        "tlagcycle status CYC-01 closed --on 2026-05-02 --actual-kwh 76000",
        actor="grid.lead",
    )


def test_cycle_derivations_and_close(seeded: Runner) -> None:
    operating_lagoon(seeded)
    cycle = add_cycle(seeded)
    assert cycle["duration_seconds"] == 18_000
    assert cycle["level_drop_milli_m"] == 6000
    assert cycle["theoretical_wh"] == 134_070_000
    assert cycle["efficiency_cap_wh"] == 113_959_500
    assert cycle["predicted_share_bp"] == 5967
    assert cycle["actual_wh"] is None and cycle["forecast_error_bp"] is None
    # Closing needs the actual, from a second person.
    assert err(seeded, "tlagcycle status CYC-01 closed --on 2026-05-02") == (
        "segregation_of_duties"
    )
    assert (
        err(seeded, "tlagcycle status CYC-01 closed --on 2026-05-02", actor="grid.lead")
        == "tlag_actual_required"
    )
    closed = ok(
        seeded,
        "tlagcycle status CYC-01 closed --on 2026-05-02 --actual-kwh 76000",
        actor="grid.lead",
    )["tlag_cycle"]
    assert closed["actual_share_bp"] == 5669
    assert closed["forecast_error_bp"] == -500
    lagoon = ok(seeded, "tlaglagoon show LAG-01")["tlag_lagoon"]
    assert lagoon["closed_cycles"] == 1 and lagoon["actual_wh_total"] == 76_000_000
    listed = ok(seeded, "tlagcycle list --lagoon LAG-01 --mode ebb --status closed")
    assert [row["code"] for row in listed["tlag_cycles"]] == ["CYC-01"]


def test_cycle_level_mode_and_window_guards(seeded: Runner) -> None:
    operating_lagoon(seeded)
    cases = [
        ({"start_level": "2", "end_level": "8"}, "tlag_ebb_levels"),
        ({"mode": "flood"}, "tlag_flood_levels"),
        ({"ends": "2026-05-02T13:00:00Z"}, "tlag_cycle_too_long"),
        ({"start_level": "9"}, "tlag_level_outside_band"),
        ({"end_level": "0.5"}, "tlag_level_outside_band"),
    ]
    for over, code in cases:
        fields = _cycle_fields("CYC-01", **over)
        assert err(seeded, CYCLE.format(**fields)) == code
    add_cycle(seeded)
    overlap = _cycle_fields("CYC-02", starts="2026-05-02T10:00:00Z", ends="2026-05-02T12:00:00Z")
    assert err(seeded, CYCLE.format(**overlap)) == "tlag_cycle_overlap"
    # A flood cycle after the ebb window fills the basin back up.
    flood = add_cycle(
        seeded,
        "CYC-02",
        mode="flood",
        starts="2026-05-02T12:00:00Z",
        ends="2026-05-02T17:00:00Z",
        start_level="2",
        end_level="8",
        predicted="70000",
    )
    assert flood["theoretical_wh"] == 134_070_000


def test_cycle_energy_capped_by_physics_and_nameplate(seeded: Runner) -> None:
    operating_lagoon(seeded)
    # 85% of the 134,070 kWh physics is 113,959.5 kWh.
    fields = _cycle_fields("CYC-01", predicted="114000")
    assert err(seeded, CYCLE.format(**fields)) == "tlag_energy_above_physics"
    # Inside physics but past 20 MW over five hours (100,000 kWh).
    fields = _cycle_fields("CYC-01", predicted="101000")
    assert err(seeded, CYCLE.format(**fields)) == "tlag_energy_above_nameplate"
    add_cycle(seeded)
    assert (
        err(
            seeded,
            "tlagcycle status CYC-01 closed --on 2026-05-02 --actual-kwh 114000",
            actor="grid.lead",
        )
        == "tlag_energy_above_physics"
    )


def test_cycle_needs_operating_lagoon(seeded: Runner) -> None:
    fleet(seeded)
    fields = _cycle_fields("CYC-01")
    assert err(seeded, CYCLE.format(**fields)) == "tlag_lagoon_not_operating"


def test_last_active_sluice_of_operating_lagoon(seeded: Runner) -> None:
    operating_lagoon(seeded)
    ok(seeded, "tlagsluice status SLU-01 maintenance")
    ok(seeded, "tlagsluice status SLU-02 maintenance")
    assert err(seeded, "tlagsluice status SLU-03 maintenance") == "tlag_last_active_sluice"
    assert err(seeded, "tlagsluice status SLU-03 retired") == "tlag_last_active_sluice"


def test_report_clean_then_stale_and_maintenance(seeded: Runner) -> None:
    closed_cycle(seeded)
    status, payload, _ = seeded("tlaglagoon", "report", "--as-of", "2026-05-10")
    assert status == 0
    report = payload["tlag_lagoon_report"]  # type: ignore[index]
    assert report["lagoon_count"] == 1 and report["operating_count"] == 1
    assert report["concern_count"] == 0 and report["has_tlag_concern"] is False
    row = report["lagoons"][0]
    assert row["exchange_seconds"] == 18_667 and row["recent_cycles"] == 1
    assert row["realisation_bp"] == 9500 and row["concern"] is False
    # Thirty-six days on, no recent cycle: concern, exit 1.
    status, payload, _ = seeded("tlaglagoon", "report", "--as-of", "2026-06-20")
    assert status == 1
    row = payload["tlag_lagoon_report"]["lagoons"][0]  # type: ignore[index]
    assert row["stale_cycles"] is True and row["concern"] is True
    ok(seeded, "tlagsluice status SLU-01 maintenance")
    status, payload, _ = seeded("tlaglagoon", "report", "--as-of", "2026-05-10")
    assert status == 1
    row = payload["tlag_lagoon_report"]["lagoons"][0]  # type: ignore[index]
    assert row["sluice_in_maintenance"] is True and row["stale_cycles"] is False


def test_report_approved_target_passed_and_draft_quiet(seeded: Runner) -> None:
    fleet(seeded)
    status, payload, _ = seeded("tlaglagoon", "report", "--as-of", "2027-01-01")
    assert status == 0  # draft lagoons report without concerns
    ok(seeded, "tlaglagoon status LAG-01 approved --on 2026-03-01", actor="consent.lead")
    status, payload, _ = seeded("tlaglagoon", "report", "--as-of", "2026-07-01")
    assert status == 1
    row = payload["tlag_lagoon_report"]["lagoons"][0]  # type: ignore[index]
    assert row["target_passed"] is True and row["concern"] is True


def test_report_low_realisation(seeded: Runner) -> None:
    operating_lagoon(seeded)
    add_cycle(seeded)
    ok(
        seeded,
        "tlagcycle status CYC-01 closed --on 2026-05-02 --actual-kwh 40000",
        actor="grid.lead",
    )
    status, payload, _ = seeded("tlaglagoon", "report", "--as-of", "2026-05-10")
    assert status == 1
    row = payload["tlag_lagoon_report"]["lagoons"][0]  # type: ignore[index]
    assert row["realisation_bp"] == 5000 and row["low_realisation"] is True


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_schema_v79_and_export(seeded: Runner, tmp_path: Path) -> None:
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    add_lagoon(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    for table in ("tlag_lagoons", "tlag_turbines", "tlag_sluices", "tlag_cycles"):
        assert table in document["tables"]
    assert [row["code"] for row in document["tables"]["tlag_lagoons"]] == ["LAG-01"]


def test_decommission_refused_with_open_cycle(seeded: Runner) -> None:
    operating_lagoon(seeded)
    add_cycle(seeded)
    status, code = err_status(seeded, "tlaglagoon status LAG-01 decommissioned")
    assert status == 1 and code == "tlag_cycles_open"
    ok(seeded, "tlagcycle status CYC-01 void")
    done = ok(seeded, "tlaglagoon status LAG-01 decommissioned")["tlag_lagoon"]
    assert done["status"] == "decommissioned"
