"""CO2-cured concrete chambers, supply lots and batches.

The envelope gates: chamber-mode capacity and concentration
caps, product purity floors, credible uptake/strength promise
ceilings, one live chamber reference per plant, second-person
approval, lot grade and result derived against the chamber's
promise, off-spec lots refused approval, and batches deriving
mineralised uptake, uptake per cubic metre, efficiency and
strength grade under exact capacity, concentration and
lot-remaining gates. Chamber checks and the chamber report
live in ``test_ccon_reports``.
"""

from __future__ import annotations

import pytest

from tests.conftest import Runner, err_status, ok

CHAMBER = (
    "cconchamber add {code} --site {site} --plant-ref {plant}"
    " --chamber-ref {ref} --product-kind {product}"
    " --chamber-mode {mode} --commissioned-on {commissioned}"
    " --capacity-m3-milli {capacity} --max-co2-conc-bp {conc}"
    " --min-purity-bp {purity} --min-uptake-kg-m3-milli {uptake}"
    " --min-strength-mpa-milli {strength}"
)
LOT = (
    "cconlot add {code} --chamber {chamber} --lot-ref {ref}"
    " --source-kind {source} --received-on {received}"
    " --quantity-kg-milli {quantity} --purity-bp {purity}"
    " --moisture-bp {moisture}"
)
BATCH = (
    "cconbatch add {code} --chamber {chamber} --lot {lot}"
    " --batch-ref {ref} --cured-on {cured}"
    " --concrete-m3-milli {concrete} --cement-kg-milli {cement}"
    " --co2-injected-kg-milli {injected}"
    " --co2-vented-kg-milli {vented} --cure-hours {hours}"
    " --chamber-co2-conc-bp {conc} --strength-mpa-milli {strength}"
)


def _chamber_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "site": "SITE-01",
        "plant": "P1",
        "ref": f"C-{code}",
        "product": "precast",
        "mode": "sealed",
        "commissioned": "2026-01-01",
        "capacity": "100000",
        "conc": "9000",
        "purity": "9900",
        "uptake": "10000",
        "strength": "40000",
    }
    fields.update(over)
    return fields


def add_chamber(run: Runner, code: str = "CH-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, CHAMBER.format(**_chamber_fields(code, **over)))["ccon_chamber"]


def active_chamber(run: Runner, code: str = "CH-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_chamber(run, code, **over)
    return ok(run, f"cconchamber status {code} active --on 2026-01-02", actor="qa.lead")[
        "ccon_chamber"
    ]


def _lot_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "chamber": "CH-01",
        "ref": f"L-{code}",
        "source": "biogenic",
        "received": "2026-01-03",
        "quantity": "10000000",
        "purity": "9960",
        "moisture": "40",
    }
    fields.update(over)
    return fields


def add_lot(run: Runner, code: str = "LOT-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, LOT.format(**_lot_fields(code, **over)))["ccon_co2_lot"]


def approved_lot(run: Runner, code: str = "LOT-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_lot(run, code, **over)
    return ok(run, f"cconlot status {code} approved --on 2026-01-04", actor="qa.lead")[
        "ccon_co2_lot"
    ]


def _batch_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "chamber": "CH-01",
        "lot": "LOT-01",
        "ref": f"B-{code}",
        "cured": "2026-01-10",
        "concrete": "50000",
        "cement": "15000000",
        "injected": "1000000",
        "vented": "250000",
        "hours": "24",
        "conc": "8000",
        "strength": "45000",
    }
    fields.update(over)
    return fields


def add_batch(run: Runner, code: str = "B-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, BATCH.format(**_batch_fields(code, **over)))["ccon_batch"]


def test_chamber_envelope_and_second_person_approval(seeded: Runner) -> None:
    chamber = add_chamber(seeded)
    assert chamber["status"] == "draft" and chamber["approved_by"] is None
    # Same actor may not approve their own chamber.
    status, code = err_status(seeded, "cconchamber status CH-01 active --on 2026-01-02")
    assert status == 1 and code == "segregation_of_duties"
    active = ok(seeded, "cconchamber status CH-01 active --on 2026-01-02", actor="qa.lead")[
        "ccon_chamber"
    ]
    assert active["status"] == "active" and active["approved_by"] == "qa.lead"
    # One live chamber reference per plant per site.
    status, code = err_status(seeded, CHAMBER.format(**_chamber_fields("CH-02", ref="C-CH-01")))
    assert status == 1 and code == "ccon_chamber_duplicate_ref"
    shown = ok(seeded, "cconchamber show CH-01")["ccon_chamber"]
    assert shown["batches"] == 0 and shown["unverified_count"] == 0
    listed = ok(seeded, "cconchamber list --product-kind precast --status active")["ccon_chambers"]
    assert [row["code"] for row in listed] == ["CH-01"]


@pytest.mark.parametrize(
    ("over", "code"),
    [
        ({"mode": "drum", "capacity": "50001", "conc": "6000"}, "ccon_capacity_above_mode"),
        ({"mode": "tunnel", "conc": "8001"}, "ccon_conc_above_mode"),
        ({"purity": "9899"}, "ccon_purity_floor_too_low"),
        ({"uptake": "60001"}, "ccon_uptake_promise_too_high"),
        ({"strength": "80001"}, "ccon_strength_promise_too_high"),
        ({"capacity": "999"}, "ccon_capacity_m3_milli_out_of_range"),
        ({"conc": "99"}, "ccon_max_co2_conc_bp_out_of_range"),
    ],
)
def test_chamber_envelope_gates(seeded: Runner, over: dict[str, str], code: str) -> None:
    status, got = err_status(seeded, CHAMBER.format(**_chamber_fields("CH-09", **over)))
    assert status == 2 and got == code


def test_chamber_mode_caps_at_boundary(seeded: Runner) -> None:
    drum = add_chamber(
        seeded,
        "CH-D",
        product="paver",
        mode="drum",
        capacity="50000",
        conc="6000",
        purity="9800",
    )
    assert drum["chamber_mode"] == "drum"
    tunnel = add_chamber(
        seeded,
        "CH-T",
        product="masonry_block",
        mode="tunnel",
        capacity="1000000",
        conc="8000",
        purity="9800",
    )
    assert tunnel["capacity_m3_milli"] == 1000000


def test_lot_grade_result_and_approval_gate(seeded: Runner) -> None:
    active_chamber(seeded)
    premium = add_lot(seeded)
    assert premium["grade"] == "premium" and premium["result"] == "pass"
    # Standard grade, but below this precast chamber's floor: fail.
    standard = add_lot(seeded, "LOT-02", purity="9850", moisture="100")
    assert standard["grade"] == "standard" and standard["result"] == "fail"
    status, code = err_status(
        seeded, "cconlot status LOT-02 approved --on 2026-01-04", actor="qa.lead"
    )
    assert status == 1 and code == "ccon_lot_not_approvable"
    off_spec = add_lot(seeded, "LOT-03", purity="9700", moisture="40")
    assert off_spec["grade"] == "off_spec" and off_spec["passed"] is False
    # Wet premium-purity gas is off-spec on moisture alone.
    wet = add_lot(seeded, "LOT-04", purity="9790", moisture="201")
    assert wet["grade"] == "off_spec"
    # Approval is second-person.
    status, code = err_status(seeded, "cconlot status LOT-01 approved --on 2026-01-04")
    assert status == 1 and code == "segregation_of_duties"
    approved = ok(seeded, "cconlot status LOT-01 approved --on 2026-01-04", actor="qa.lead")[
        "ccon_co2_lot"
    ]
    assert approved["remaining_kg_milli"] == 10000000
    listed = ok(seeded, "cconlot list --grade premium")["ccon_co2_lots"]
    assert [row["code"] for row in listed] == ["LOT-01"]


def test_lot_composition_and_duplicate_ref(seeded: Runner) -> None:
    active_chamber(seeded)
    status, code = err_status(
        seeded, LOT.format(**_lot_fields("LOT-09", purity="9900", moisture="200"))
    )
    assert status == 2 and code == "ccon_lot_composition_overfull"
    add_lot(seeded)
    status, code = err_status(seeded, LOT.format(**_lot_fields("LOT-10", ref="L-LOT-01")))
    assert status == 1 and code == "ccon_lot_duplicate_ref"
    status, code = err_status(seeded, LOT.format(**_lot_fields("LOT-11", received="2025-12-31")))
    assert status == 2 and code == "ccon_lot_before_chamber"


def test_batch_derived_uptake_and_strength_grade(seeded: Runner) -> None:
    active_chamber(seeded)
    approved_lot(seeded)
    batch = add_batch(seeded)
    assert batch["uptake_kg_milli"] == 750000
    assert batch["uptake_kg_m3_milli"] == 15000
    assert batch["uptake_efficiency_bp"] == 7500
    assert batch["strength_grade"] == "B" and batch["result"] == "pass"
    assert batch["lot_grade"] == "premium" and batch["passed"] is True
    lot = ok(seeded, "cconlot show LOT-01")["ccon_co2_lot"]
    assert lot["drawn_kg_milli"] == 1000000
    assert lot["remaining_kg_milli"] == 9000000 and lot["drawn_bp"] == 1000
    chamber = ok(seeded, "cconchamber show CH-01")["ccon_chamber"]
    assert chamber["batches"] == 1 and chamber["unverified_batches"] == 1
    # Verification is second-person.
    status, code = err_status(seeded, "cconbatch status B-01 verified --on 2026-01-11")
    assert status == 1 and code == "segregation_of_duties"
    verified = ok(seeded, "cconbatch status B-01 verified --on 2026-01-11", actor="qa.lead")[
        "ccon_batch"
    ]
    assert verified["verified_by"] == "qa.lead"
    chamber = ok(seeded, "cconchamber show CH-01")["ccon_chamber"]
    assert chamber["verified_uptake_kg_milli"] == 750000
    assert chamber["verified_concrete_m3_milli"] == 50000
    assert chamber["last_batch_on"] == "2026-01-10"


@pytest.mark.parametrize(
    ("over", "status_want", "code"),
    [
        ({"concrete": "100001"}, 2, "ccon_batch_above_capacity"),
        ({"conc": "9001"}, 2, "ccon_batch_conc_above_ceiling"),
        ({"injected": "10000001", "vented": "0"}, 1, "ccon_batch_above_lot_remaining"),
        ({"vented": "1000001"}, 2, "ccon_batch_vented_above_injected"),
        ({"cured": "2026-01-02"}, 2, "ccon_batch_before_lot"),
        ({"hours": "721"}, 2, "ccon_cure_hours_out_of_range"),
    ],
)
def test_batch_exact_gates(
    seeded: Runner, over: dict[str, str], status_want: int, code: str
) -> None:
    active_chamber(seeded)
    approved_lot(seeded)
    status, got = err_status(seeded, BATCH.format(**_batch_fields("B-09", **over)))
    assert status == status_want and got == code


def test_batch_fail_result_and_strength_grades(seeded: Runner) -> None:
    active_chamber(seeded)
    approved_lot(seeded)
    # Uptake 5 kg/m3 against a 10 kg/m3 promise: recorded, failed.
    weak = add_batch(seeded, "B-W", injected="500000", vented="250000", strength="52000")
    assert weak["uptake_kg_m3_milli"] == 5000
    assert weak["strength_grade"] == "A" and weak["result"] == "fail"
    # Strength below promise fails even with uptake to spare.
    soft = add_batch(seeded, "B-S", strength="39999")
    assert soft["strength_grade"] == "C" and soft["result"] == "fail"
    low = add_batch(seeded, "B-L", strength="29999")
    assert low["strength_grade"] == "D"
    listed = ok(seeded, "cconbatch list --result fail")["ccon_batches"]
    assert [row["code"] for row in listed] == ["B-L", "B-S", "B-W"]
    chamber = ok(seeded, "cconchamber show CH-01")["ccon_chamber"]
    assert chamber["failed_batches"] == 3


def test_batch_needs_active_chamber_and_approved_lot(seeded: Runner) -> None:
    add_chamber(seeded)
    add_lot(seeded)
    status, code = err_status(seeded, BATCH.format(**_batch_fields("B-09")))
    assert status == 1 and code == "ccon_chamber_not_active"
    ok(seeded, "cconchamber status CH-01 active --on 2026-01-02", actor="qa.lead")
    status, code = err_status(seeded, BATCH.format(**_batch_fields("B-09")))
    assert status == 1 and code == "ccon_lot_not_approved"


def test_lot_consumed_and_rejected_guards(seeded: Runner) -> None:
    active_chamber(seeded)
    approved_lot(seeded, quantity="1000000")
    add_batch(seeded)
    # Fully drawn: consumed is allowed, rejection is not.
    status, code = err_status(
        seeded, "cconlot status LOT-01 rejected --on 2026-01-12", actor="qa.lead"
    )
    assert status == 1 and code == "ccon_lot_already_drawn"
    consumed = ok(seeded, "cconlot status LOT-01 consumed --on 2026-01-12", actor="qa.lead")[
        "ccon_co2_lot"
    ]
    assert consumed["status"] == "consumed" and consumed["remaining_kg_milli"] == 0
    approved_lot(seeded, "LOT-02")
    status, code = err_status(
        seeded, "cconlot status LOT-02 consumed --on 2026-01-12", actor="qa.lead"
    )
    assert status == 1 and code == "ccon_lot_not_consumed"


def test_chamber_retirement_blockers(seeded: Runner) -> None:
    active_chamber(seeded)
    approved_lot(seeded)
    status, code = err_status(
        seeded, "cconchamber status CH-01 retired --on 2026-01-12", actor="qa.lead"
    )
    assert status == 1 and code == "ccon_chamber_lots_approved"
    ok(seeded, "cconlot status LOT-01 rejected --on 2026-01-12", actor="qa.lead")
    retired = ok(seeded, "cconchamber status CH-01 retired --on 2026-01-13", actor="qa.lead")[
        "ccon_chamber"
    ]
    assert retired["status"] == "retired" and retired["retired_by"] == "qa.lead"
    status, code = err_status(seeded, LOT.format(**_lot_fields("LOT-09")))
    assert status == 1 and code == "ccon_chamber_retired"
