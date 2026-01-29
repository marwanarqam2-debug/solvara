"""PV recycling plants, dismantling lines and intake batches."""

from __future__ import annotations

from tests.conftest import Runner, err, err_status, ok

PLANT = (
    "pvreplant add {code} --site SITE-01 --name ModuleRecovery"
    " --design-intake-tonnes-day {intake} --storage-capacity-tonnes {storage}"
    " --recovery-target-percent {target} --hazardous-cap-percent {cap}"
    " --starts-on {starts}{permit}"
)
LINE = (
    "pvreline add {code} --plant {plant} --kind {kind}"
    " --capacity-tonnes-day {capacity} --max-module-kg {max_module}"
)
BATCH = (
    "pvrebatch add {code} --plant {plant} --source-ref {source}"
    " --module-kind {kind} --received-on {received} --module-count {count}"
    " --intake-tonnes {intake} --hazardous-declared-tonnes {hazardous}"
)


def _plant_fields(**over: str) -> dict[str, str]:
    fields = {
        "code": "PVRE-01",
        "intake": "20",
        "storage": "200",
        "target": "85",
        "cap": "2",
        "starts": "2026-01-01",
        "permit": " --permit-ref PERMIT-9",
    }
    fields.update(over)
    return fields


def add_plant(run: Runner, code: str = "PVRE-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, PLANT.format(**_plant_fields(code=code, **over)))["pvre_plant"]


def _line_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "plant": "PVRE-01",
        "kind": "mechanical",
        "capacity": "25",
        "max_module": "40",
    }
    fields.update(over)
    return fields


def add_line(run: Runner, code: str = "LINE-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, LINE.format(**_line_fields(code, **over)))["pvre_line"]


def operating(run: Runner) -> dict:  # type: ignore[type-arg]
    """An approved, operating plant with one operating line."""
    add_plant(run)
    add_line(run)
    ok(run, "pvreline status LINE-01 installed")
    ok(run, "pvreline status LINE-01 operating --on 2026-01-10", actor="chief.engineer")
    ok(run, "pvreplant status PVRE-01 approved --on 2026-01-11", actor="chief.engineer")
    return ok(run, "pvreplant status PVRE-01 operating --on 2026-01-12")["pvre_plant"]


def _batch_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "plant": "PVRE-01",
        "source": "FARM-A",
        "kind": "mono_crystalline",
        "received": "2026-02-01",
        "count": "1000",
        "intake": "20",
        "hazardous": "0.2",
    }
    fields.update(over)
    return fields


def add_batch(run: Runner, code: str = "BATCH-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, BATCH.format(**_batch_fields(code, **over)))["pvre_batch"]


def accepted_batch(run: Runner) -> dict:  # type: ignore[type-arg]
    operating(run)
    add_batch(run)
    return ok(run, "pvrebatch status BATCH-01 accepted --on 2026-02-02", actor="chief.engineer")[
        "pvre_batch"
    ]


def test_plant_envelope_derived_figures(seeded: Runner) -> None:
    plant = add_plant(seeded)
    assert plant["status"] == "draft"
    assert plant["storage_days_milli"] == 10_000
    assert plant["operating_cover_bp"] == 0
    assert plant["recovery_bp"] is None
    line = add_line(seeded)
    assert line["capacity_bp_of_design"] == 12_500
    assert line["verified_input_g"] == 0
    plant = ok(seeded, "pvreplant show PVRE-01")["pvre_plant"]
    assert plant["lines"] == 1
    assert plant["line_capacity_g_day"] == 25_000_000


def test_plant_validation_bands(seeded: Runner) -> None:
    cases = [
        ({"storage": "10"}, "pvre_storage_below_a_day"),
        ({"target": "40"}, "pvre_recovery_target_out_of_range"),
        ({"target": "99.5"}, "pvre_recovery_target_out_of_range"),
        ({"cap": "0.05"}, "pvre_hazardous_cap_out_of_range"),
        ({"cap": "11"}, "pvre_hazardous_cap_out_of_range"),
    ]
    for over, code in cases:
        status, found = err_status(seeded, PLANT.format(**_plant_fields(**over)))
        assert (status, found) == (2, code), over


def test_approval_gates_and_segregation(seeded: Runner) -> None:
    add_plant(seeded, permit="")
    add_line(seeded)
    ok(seeded, "pvreline status LINE-01 installed")
    ok(seeded, "pvreline status LINE-01 operating", actor="chief.engineer")
    assert (
        err(seeded, "pvreplant status PVRE-01 approved", actor="chief.engineer")
        == "pvre_permit_ref_missing"
    )
    add_plant(seeded, code="PVRE-02")
    # No operating line capacity at all yet.
    assert (
        err(seeded, "pvreplant status PVRE-02 approved", actor="chief.engineer")
        == "pvre_line_capacity_too_small"
    )
    add_line(seeded, code="LINE-02", plant="PVRE-02", capacity="10")
    ok(seeded, "pvreline status LINE-02 installed")
    ok(seeded, "pvreline status LINE-02 operating", actor="chief.engineer")
    # 10 t/day operating covers half the 20 t/day design intake.
    assert (
        err(seeded, "pvreplant status PVRE-02 approved", actor="chief.engineer")
        == "pvre_line_capacity_too_small"
    )
    add_line(seeded, code="LINE-03", plant="PVRE-02", capacity="15")
    ok(seeded, "pvreline status LINE-03 installed")
    ok(seeded, "pvreline status LINE-03 operating", actor="chief.engineer")
    assert err(seeded, "pvreplant status PVRE-02 approved") == "segregation_of_duties"
    plant = ok(seeded, "pvreplant status PVRE-02 approved --on 2026-01-10", actor="chief.engineer")[
        "pvre_plant"
    ]
    assert plant["operating_cover_bp"] == 12_500
    plant = ok(seeded, "pvreplant status PVRE-02 operating --on 2026-01-11")["pvre_plant"]
    assert plant["status"] == "operating"


def test_line_envelope_and_commissioning(seeded: Runner) -> None:
    add_plant(seeded)
    add_line(seeded, capacity="30")
    # Live fleet may not exceed twice the 20 t/day design intake.
    status, code = err_status(seeded, LINE.format(**_line_fields("LINE-02", capacity="15")))
    assert (status, code) == (1, "pvre_lines_above_envelope")
    status, code = err_status(seeded, LINE.format(**_line_fields("LINE-02", max_module="120")))
    assert (status, code) == (2, "pvre_max_module_out_of_range")
    ok(seeded, "pvreline status LINE-01 installed")
    assert err(seeded, "pvreline status LINE-01 operating") == "segregation_of_duties"
    line = ok(seeded, "pvreline status LINE-01 operating --on 2026-01-10", actor="chief.engineer")[
        "pvre_line"
    ]
    assert line["commissioned_by"] == "chief.engineer"
    listed = ok(seeded, "pvreline list --plant PVRE-01 --status operating")["pvre_lines"]
    assert [row["code"] for row in listed] == ["LINE-01"]


def test_batch_intake_gates(seeded: Runner) -> None:
    add_plant(seeded)
    add_line(seeded)
    # Intake needs an operating plant, not a draft.
    assert err(seeded, BATCH.format(**_batch_fields("BATCH-01"))) == "pvre_plant_not_operating"
    ok(seeded, "pvreline status LINE-01 installed")
    ok(seeded, "pvreline status LINE-01 operating", actor="chief.engineer")
    ok(seeded, "pvreplant status PVRE-01 approved", actor="chief.engineer")
    ok(seeded, "pvreplant status PVRE-01 operating")
    cases = [
        ({"count": "100"}, "pvre_module_mass_out_of_range"),
        ({"count": "10000"}, "pvre_module_mass_out_of_range"),
        ({"hazardous": "4"}, "pvre_declared_hazardous_too_high"),
        ({"received": "2025-12-31"}, "pvre_batch_before_plant_start"),
    ]
    for over, code in cases:
        status, found = err_status(seeded, BATCH.format(**_batch_fields("BATCH-01", **over)))
        assert (status, found) == (2, code), over
    status, code = err_status(
        seeded, BATCH.format(**_batch_fields("BATCH-01", count="20000", intake="300"))
    )
    assert (status, code) == (1, "pvre_batch_above_storage")
    batch = add_batch(seeded)
    assert batch["avg_module_g"] == 20_000
    assert batch["hazardous_declared_bp"] == 100
    assert batch["remaining_g"] == 20_000_000
    assert err(seeded, BATCH.format(**_batch_fields("BATCH-02"))) == "pvre_batch_duplicate"


def test_batch_acceptance_quarantine_and_processed_gate(seeded: Runner) -> None:
    operating(seeded)
    add_batch(seeded)
    assert err(seeded, "pvrebatch status BATCH-01 accepted") == "segregation_of_duties"
    status, code = err_status(
        seeded, "pvrebatch status BATCH-01 accepted --on 2026-01-31", actor="chief.engineer"
    )
    assert (status, code) == (2, "pvre_batch_accepted_before_received")
    batch = ok(seeded, "pvrebatch status BATCH-01 quarantined")["pvre_batch"]
    assert batch["status"] == "quarantined"
    batch = ok(
        seeded, "pvrebatch status BATCH-01 accepted --on 2026-02-02", actor="chief.engineer"
    )["pvre_batch"]
    assert batch["accepted_by"] == "chief.engineer"
    # No verified runs yet: the batch cannot close as processed.
    assert err(seeded, "pvrebatch status BATCH-01 processed") == "pvre_batch_not_fully_processed"
    plant = ok(seeded, "pvreplant show PVRE-01")["pvre_plant"]
    assert plant["batches"] == 1 and plant["intake_g"] == 20_000_000


def test_retire_blocked_by_operating_line(seeded: Runner) -> None:
    operating(seeded)
    assert (
        err(seeded, "pvreplant status PVRE-01 retired --on 2026-03-01", actor="chief.engineer")
        == "pvre_lines_operating"
    )
    ok(seeded, "pvreline status LINE-01 retired")
    plant = ok(seeded, "pvreplant status PVRE-01 retired --on 2026-03-01", actor="chief.engineer")[
        "pvre_plant"
    ]
    assert plant["status"] == "retired"
    assert err(seeded, BATCH.format(**_batch_fields("BATCH-01"))) == "pvre_plant_closed"
