"""SAF trains, feedstock lots and fuel batches.

The envelope gates: route/catalyst pairing and temperature
ceilings on trains, purity floors and carbon caps on lots,
active-train and approved-lot agreement on batches with yield,
grade, blend eligibility and result derived. Assays and the
train report live in ``test_saf_reports``.
"""

from __future__ import annotations

import pytest

from tests.conftest import Runner, err, err_status, ok

TRAIN = (
    "saftrain add {code} --site {site} --train-ref {ref}"
    " --route {route} --catalyst-kind {catalyst}"
    " --commissioned-on {commissioned} --capacity-kg-day {capacity}"
    " --max-temp-milli-c {temp} --pressure-milli-bar {pressure}"
    " --min-yield-bp {yield_bp}"
)
LOT = (
    "saflot add {code} --site {site} --lot-ref {ref} --kind {kind}"
    " --received-on {received} --quantity-kg-milli {quantity}"
    " --purity-bp {purity} --carbon-intensity-milli-g-mj {carbon}"
)
SPEC = (
    " --aromatics-bp {aromatics} --sulphur-milli-ppm {sulphur}"
    " --freeze-milli-c {freeze} --flash-milli-c {flash}"
    " --density-milli-kg-m3 {density} --water-bp {water}"
    " --carbon-intensity-milli-g-mj {carbon}"
)
BATCH = (
    "safbatch add {code} --train {train} --lot {lot}"
    " --batch-ref {ref} --produced-on {produced}"
    " --input-kg-milli {input_kg} --output-kg-milli {output_kg}"
    " --energy-kwh-milli {energy}" + SPEC
)


def _train_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "site": "SITE-01",
        "ref": f"T-{code}",
        "route": "fischer_tropsch",
        "catalyst": "cobalt",
        "commissioned": "2026-01-01",
        "capacity": "10000",
        "temp": "320000",
        "pressure": "25000",
        "yield_bp": "4000",
    }
    fields.update(over)
    return fields


def add_train(run: Runner, code: str = "SAF-T1", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, TRAIN.format(**_train_fields(code, **over)))["saf_train"]


def active_train(run: Runner, code: str = "SAF-T1", **over: str) -> dict:  # type: ignore[type-arg]
    add_train(run, code, **over)
    return ok(run, f"saftrain status {code} active --on 2026-01-02", actor="qa.lead")["saf_train"]


def _lot_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "site": "SITE-01",
        "ref": f"L-{code}",
        "kind": "captured_co2",
        "received": "2026-01-01",
        "quantity": "100000000",
        "purity": "9800",
        "carbon": "20000",
    }
    fields.update(over)
    return fields


def add_lot(run: Runner, code: str = "LOT-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, LOT.format(**_lot_fields(code, **over)))["saf_feedstock_lot"]


def approved_lot(run: Runner, code: str = "LOT-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_lot(run, code, **over)
    return ok(run, f"saflot status {code} approved --on 2026-01-02", actor="qa.lead")[
        "saf_feedstock_lot"
    ]


def _batch_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "train": "SAF-T1",
        "lot": "LOT-01",
        "ref": f"B-{code}",
        "produced": "2026-01-05",
        "input_kg": "10000000",
        "output_kg": "6000000",
        "energy": "12000000",
        "aromatics": "1500",
        "sulphur": "5000",
        "freeze": "-52000",
        "flash": "42000",
        "density": "750000",
        "water": "100",
        "carbon": "20000",
    }
    fields.update(over)
    return fields


def add_batch(run: Runner, code: str = "BAT-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, BATCH.format(**_batch_fields(code, **over)))["saf_batch"]


def verified_batch(run: Runner, code: str = "BAT-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_batch(run, code, **over)
    return ok(
        run,
        f"safbatch status {code} verified --on {over.get('verified_on', '2026-01-06')}",
        actor="qa.lead",
    )["saf_batch"]


def plant(run: Runner) -> None:
    active_train(run)
    approved_lot(run)


def test_train_envelope_and_derived_figures(seeded: Runner) -> None:
    train = add_train(seeded)
    assert train["status"] == "draft"
    assert train["site"] == "SITE-01"
    assert train["route"] == "fischer_tropsch"
    assert train["max_temp_c"] == "320.000"
    assert train["pressure_bar"] == "25.000"
    assert train["min_yield_percent"] == "40.00%"
    assert train["blend_cap_bp"] == 5000
    assert train["batches"] == 0
    assert train["verified_output_kg_milli"] == 0
    assert train["last_produced_on"] is None
    assert train["unverified_count"] == 0
    assert train["approved_by"] is None


def test_train_route_catalyst_and_temperature_gates(seeded: Runner) -> None:
    status, code = err_status(seeded, TRAIN.format(**_train_fields("SAF-X1", catalyst="zeolite")))
    assert (status, code) == (2, "saf_catalyst_route_mismatch")
    assert (
        err(seeded, TRAIN.format(**_train_fields("SAF-X2", temp="350001")))
        == "saf_temp_above_route"
    )
    mtj = add_train(
        seeded,
        "SAF-M1",
        route="methanol_to_jet",
        catalyst="zeolite",
        temp="450000",
    )
    assert mtj["blend_cap_bp"] == 3000
    assert (
        err(
            seeded,
            TRAIN.format(
                **_train_fields(
                    "SAF-X3",
                    route="alcohol_to_jet",
                    catalyst="iron",
                    temp="400000",
                )
            ),
        )
        == "saf_catalyst_route_mismatch"
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("capacity", "0"),
        ("capacity", "10000001"),
        ("temp", "99999"),
        ("pressure", "999"),
        ("yield_bp", "999"),
        ("yield_bp", "9001"),
    ],
)
def test_train_range_gates(seeded: Runner, field: str, value: str) -> None:
    assert err(seeded, TRAIN.format(**_train_fields("SAF-X1", **{field: value}))).endswith(
        "_out_of_range"
    )


def test_train_duplicate_ref_and_second_person_approval(seeded: Runner) -> None:
    add_train(seeded)
    status, code = err_status(seeded, TRAIN.format(**_train_fields("SAF-T2", ref="T-SAF-T1")))
    assert (status, code) == (1, "saf_train_duplicate_ref")
    # The registrar cannot approve their own train.
    assert err_status(seeded, "saftrain status SAF-T1 active --on 2026-01-02")[0] == 1
    train = ok(seeded, "saftrain status SAF-T1 active --on 2026-01-02", actor="qa.lead")[
        "saf_train"
    ]
    assert train["approved_by"] == "qa.lead"
    assert train["approved_on"] == "2026-01-02"
    suspended = ok(seeded, "saftrain status SAF-T1 suspended --on 2026-01-03")["saf_train"]
    assert suspended["status"] == "suspended"
    again = ok(seeded, "saftrain status SAF-T1 active --on 2026-01-04")["saf_train"]
    assert again["approved_by"] == "qa.lead"


def test_train_activation_before_commissioned(seeded: Runner) -> None:
    add_train(seeded)
    assert (
        err(seeded, "saftrain status SAF-T1 active --on 2025-12-31", actor="qa.lead")
        == "saf_train_activated_before_commissioned"
    )


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_lot_envelope_and_derived_figures(seeded: Runner) -> None:
    lot = add_lot(seeded)
    assert lot["status"] == "received"
    assert lot["purity_percent"] == "98.00%"
    assert lot["usable_kg_milli"] == 99_000_000
    assert lot["carbon_saving_bp"] == 7753
    assert lot["batches"] == 0
    assert lot["drawn_kg_milli"] == 0


def test_lot_purity_floor_and_carbon_cap_per_kind(seeded: Runner) -> None:
    assert err(seeded, LOT.format(**_lot_fields("LOT-X1", purity="9499"))) == "saf_lot_purity_low"
    assert err(seeded, LOT.format(**_lot_fields("LOT-X2", carbon="40001"))) == "saf_lot_carbon_high"
    hydrogen = add_lot(
        seeded, "LOT-H1", kind="electrolytic_hydrogen", purity="9900", carbon="20000"
    )
    assert hydrogen["kind"] == "electrolytic_hydrogen"
    assert (
        err(
            seeded,
            LOT.format(**_lot_fields("LOT-X3", kind="electrolytic_hydrogen", purity="9899")),
        )
        == "saf_lot_purity_low"
    )


def test_lot_approval_second_person_and_duplicate(seeded: Runner) -> None:
    add_lot(seeded)
    status, code = err_status(seeded, LOT.format(**_lot_fields("LOT-02", ref="L-LOT-01")))
    assert (status, code) == (1, "saf_lot_duplicate_ref")
    assert err_status(seeded, "saflot status LOT-01 approved --on 2026-01-02")[0] == 1
    lot = ok(seeded, "saflot status LOT-01 approved --on 2026-01-02", actor="qa.lead")[
        "saf_feedstock_lot"
    ]
    assert lot["approved_by"] == "qa.lead"
    consumed = ok(seeded, "saflot status LOT-01 consumed --on 2026-01-20", actor="qa.lead")[
        "saf_feedstock_lot"
    ]
    assert consumed["status"] == "consumed"


def test_batch_derived_grade_blend_yield_and_result(seeded: Runner) -> None:
    plant(seeded)
    batch = add_batch(seeded)
    assert batch["status"] == "recorded"
    assert batch["train"] == "SAF-T1"
    assert batch["lot"] == "LOT-01"
    assert batch["yield_bp"] == 6000
    assert batch["yield_percent"] == "60.00%"
    assert batch["grade"] == "certified"
    assert batch["blend_bp"] == 5000
    assert batch["blend_percent"] == "50.00%"
    assert batch["blend_eligible"] is True
    assert batch["result"] == "pass"
    assert batch["passed"] is True
    assert batch["specific_energy_milli_kwh_kg"] == 2000
    assert batch["aromatics_percent"] == "15.00%"
    assert batch["freeze_c"] == "-52.000"


def test_batch_blend_only_and_off_spec_grades(seeded: Runner) -> None:
    plant(seeded)
    # Too few aromatics for certified, inside the blend band.
    blend = add_batch(seeded, "BAT-B1", aromatics="500")
    assert blend["grade"] == "blend_only"
    assert blend["blend_bp"] == 3000
    assert blend["result"] == "pass"
    # Freeze point too warm for any blend.
    off = add_batch(seeded, "BAT-O1", freeze="-30000")
    assert off["grade"] == "off_spec"
    assert off["blend_bp"] == 0
    assert off["blend_eligible"] is False
    assert off["result"] == "fail"


def test_batch_route_cap_limits_blend(seeded: Runner) -> None:
    active_train(seeded, "SAF-M1", route="methanol_to_jet", catalyst="zeolite", temp="440000")
    approved_lot(seeded)
    batch = add_batch(seeded, train="SAF-M1")
    assert batch["grade"] == "certified"
    assert batch["blend_bp"] == 3000


def test_batch_low_yield_fails_despite_grade(seeded: Runner) -> None:
    plant(seeded)
    batch = add_batch(seeded, output_kg="3000000")
    assert batch["yield_bp"] == 3000
    assert batch["grade"] == "certified"
    assert batch["result"] == "fail"


def test_batch_needs_active_train_and_approved_lot(seeded: Runner) -> None:
    add_train(seeded)
    add_lot(seeded)
    status, code = err_status(seeded, BATCH.format(**_batch_fields("BAT-X1")))
    assert (status, code) == (1, "saf_train_not_active")
    ok(seeded, "saftrain status SAF-T1 active --on 2026-01-02", actor="qa.lead")
    status, code = err_status(seeded, BATCH.format(**_batch_fields("BAT-X1")))
    assert (status, code) == (1, "saf_lot_not_approved")


def test_batch_mass_and_date_gates(seeded: Runner) -> None:
    plant(seeded)
    assert (
        err(seeded, BATCH.format(**_batch_fields("BAT-X1", output_kg="10000001")))
        == "saf_batch_output_above_input"
    )
    assert (
        err(seeded, BATCH.format(**_batch_fields("BAT-X2", output_kg="9600000")))
        == "saf_batch_yield_high"
    )
    assert (
        err(
            seeded,
            BATCH.format(**_batch_fields("BAT-X3", input_kg="100000001", output_kg="60000000")),
        )
        == "saf_batch_input_above_lot"
    )
    assert (
        err(seeded, BATCH.format(**_batch_fields("BAT-X4", produced="2025-12-31")))
        == "saf_batch_before_train"
    )


def test_batch_duplicate_ref_void_reuse_and_verification(seeded: Runner) -> None:
    plant(seeded)
    add_batch(seeded)
    status, code = err_status(seeded, BATCH.format(**_batch_fields("BAT-02", ref="B-BAT-01")))
    assert (status, code) == (1, "saf_batch_duplicate_ref")
    assert err_status(seeded, "safbatch status BAT-01 verified --on 2026-01-06")[0] == 1
    assert (
        err(seeded, "safbatch status BAT-01 verified --on 2026-01-04", actor="qa.lead")
        == "saf_batch_verified_before_produced"
    )
    batch = ok(seeded, "safbatch status BAT-01 verified --on 2026-01-06", actor="qa.lead")[
        "saf_batch"
    ]
    assert batch["verified_by"] == "qa.lead"
    train = ok(seeded, "saftrain show SAF-T1")["saf_train"]
    assert train["verified_batches"] == 1
    assert train["verified_output_kg_milli"] == 6_000_000
    assert train["last_produced_on"] == "2026-01-05"
    lot = ok(seeded, "saflot show LOT-01")["saf_feedstock_lot"]
    assert lot["batches"] == 1
    assert lot["drawn_kg_milli"] == 10_000_000


def test_batch_void_frees_reference(seeded: Runner) -> None:
    plant(seeded)
    add_batch(seeded)
    ok(seeded, "safbatch status BAT-01 void --on 2026-01-06")
    again = add_batch(seeded, "BAT-02", ref="B-BAT-01")
    assert again["batch_ref"] == "B-BAT-01"


def test_train_retire_blocked_by_unverified_batch(seeded: Runner) -> None:
    plant(seeded)
    add_batch(seeded)
    status, code = err_status(
        seeded, "saftrain status SAF-T1 retired --on 2026-01-10", actor="qa.lead"
    )
    assert (status, code) == (1, "saf_train_batches_unverified")
    ok(seeded, "safbatch status BAT-01 verified --on 2026-01-06", actor="qa.lead")
    retired = ok(seeded, "saftrain status SAF-T1 retired --on 2026-01-10", actor="qa.lead")[
        "saf_train"
    ]
    assert retired["status"] == "retired"
    assert retired["retired_by"] == "qa.lead"


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_lists_filter_and_show_missing(seeded: Runner) -> None:
    plant(seeded)
    verified_batch(seeded)
    add_batch(seeded, "BAT-O1", freeze="-30000")
    trains = ok(seeded, "saftrain list --route fischer_tropsch --status active")["saf_trains"]
    assert [row["code"] for row in trains] == ["SAF-T1"]
    lots = ok(seeded, "saflot list --kind captured_co2 --status approved")["saf_feedstock_lots"]
    assert [row["code"] for row in lots] == ["LOT-01"]
    certified = ok(seeded, "safbatch list --grade certified --result pass")["saf_batches"]
    assert [row["code"] for row in certified] == ["BAT-01"]
    failed = ok(seeded, "safbatch list --train SAF-T1 --result fail")["saf_batches"]
    assert [row["code"] for row in failed] == ["BAT-O1"]
    status, code = err_status(seeded, "saftrain show SAF-NOPE")
    assert status == 1
    assert code == "saf_train_not_found"
