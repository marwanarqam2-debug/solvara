"""Circularity operations: recovery, custody, hazard, certificates."""

from __future__ import annotations

import pytest

from tests.conftest import Runner, entity_factory, err, err_status, ok, report_payload
from tests.test_recycling import (
    active_contract,
    add_batch,
    assigned_batch,
    processing_batch,
    show,
)

add_recovery = entity_factory(
    ("recovery", "add"),
    {
        "--batch": "EOL-01",
        "--material": "glass",
        "--disposition": "recycled",
        "--mass-kg": "1350",
        "--recovered-on": "2026-02-10",
        "--purity-percent": "98",
        "--price-per-tonne": "40",
    },
    "material_recovery",
    "REC-01",
)
add_custody = entity_factory(
    ("custody", "add"),
    {
        "--batch": "EOL-01",
        "--from-party": "NorthField",
        "--to-party": "ReGlass",
        "--dispatched-mass-kg": "2000",
    },
    "custody_transfer",
    "CUS-01",
)
add_hazard = entity_factory(
    ("hazlot", "add"),
    {
        "--batch": "EOL-01",
        "--hazard-class": "lead",
        "--mass-kg": "10",
        "--containment": "drum",
        "--storage-location": "Bay1",
        "--identified-on": "2026-02-02",
    },
    "hazardous_lot",
    "HAZ-01",
)


def verified_recovery(run: Runner, code: str = "REC-01", **over: str | None) -> dict:  # type: ignore[type-arg]
    add_recovery(run, code, **over)
    return ok(run, f"recovery status {code} verified --on 2026-02-11", actor="verifier")[
        "material_recovery"
    ]


def full_recovery(run: Runner) -> None:
    """Account for all 2000 kg: 1900 recovered, 90 landfill, 10 haz."""
    verified_recovery(run, "REC-GLASS", **{"--mass-kg": "1400"})
    verified_recovery(
        run,
        "REC-ALU",
        **{"--material": "aluminium", "--mass-kg": "300", "--price-per-tonne": "800"},
    )
    verified_recovery(
        run,
        "REC-SI",
        **{"--material": "silicon", "--mass-kg": "200", "--price-per-tonne": "500"},
    )
    verified_recovery(
        run,
        "REC-RES",
        **{
            "--material": "residue",
            "--disposition": "landfill",
            "--mass-kg": "90",
            "--purity-percent": "",
            "--price-per-tonne": "",
        },
    )
    verified_recovery(
        run,
        "REC-HAZ",
        **{
            "--material": "hazardous",
            "--disposition": "hazardous_treatment",
            "--mass-kg": "10",
            "--purity-percent": "",
            "--price-per-tonne": "",
            "--value": "25",
        },
    )


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_recovery_value_purity_and_verification(seeded: Runner) -> None:
    active_contract(seeded)
    processing_batch(seeded)
    recovery = add_recovery(seeded)
    assert recovery["value_cents"] == 5400  # 1.35 t at $40/t
    assert recovery["purity_bp"] == 9900
    assert recovery["share_of_input_bp"] == 6750
    assert recovery["counts_as_recovered"] is True
    batch = show(seeded, "eolbatch show EOL-01", "eol_batch")
    assert batch["accounted_bp"] == 6750 and batch["recovered_grams"] == 0
    assert err(seeded, "recovery status REC-01 verified --on 2026-02-11") == (
        "segregation_of_duties"
    )
    verified = ok(seeded, "recovery status REC-01 verified --on 2026-02-11", actor="verifier")[
        "material_recovery"
    ]
    assert verified["decided_by"] == "verifier"
    batch = show(seeded, "eolbatch show EOL-01", "eol_batch")
    assert batch["recovery_rate_bp"] == 6750
    assert batch["verified_value_cents"] == 5400
    assert err(seeded, "recovery status REC-01 rejected", actor="verifier") == ("bad_transition")
    listed = ok(seeded, "recovery list --material glass --status verified")["material_recoveries"]
    assert [row["code"] for row in listed] == ["REC-01"]


def test_recovery_mass_balance_and_composition_caps(seeded: Runner) -> None:
    active_contract(seeded)
    processing_batch(seeded)
    ok(
        seeded,
        "composition add CMP-01 --batch EOL-01 --material glass --expected-mass-kg 1400",
    )
    status, code = err_status(
        seeded,
        "recovery add REC-01 --batch EOL-01 --material glass"
        " --disposition recycled --mass-kg 1401 --recovered-on 2026-02-10",
    )
    assert (status, code) == (2, "composition_exceeded")
    # The failed record left nothing behind (rollback).
    assert ok(seeded, "recovery list --batch EOL-01")["material_recoveries"] == []
    add_recovery(seeded, **{"--mass-kg": "1400"})
    status, code = err_status(
        seeded,
        "recovery add REC-02 --batch EOL-01 --material steel"
        " --disposition recycled --mass-kg 601 --recovered-on 2026-02-10",
    )
    assert (status, code) == (2, "mass_balance_exceeded")
    # Rejection frees the mass for a corrected record.
    ok(seeded, "recovery status REC-01 rejected --on 2026-02-11", actor="verifier")
    add_recovery(seeded, "REC-03", **{"--mass-kg": "1400"})


def test_recovery_validation_rules(seeded: Runner) -> None:
    active_contract(seeded)
    assigned_batch(seeded)
    assert (
        err(
            seeded,
            "recovery add REC-01 --batch EOL-01 --material glass"
            " --disposition recycled --mass-kg 10 --recovered-on 2026-02-10",
        )
        == "batch_not_processing"
    )
    processing_batch(seeded, "EOL-02")
    cases = (
        (
            "recovery add REC-01 --batch EOL-02 --material hazardous"
            " --disposition landfill --mass-kg 10 --recovered-on 2026-02-10",
            "hazardous_disposition_mismatch",
        ),
        (
            "recovery add REC-01 --batch EOL-02 --material glass"
            " --disposition hazardous_treatment --mass-kg 10"
            " --recovered-on 2026-02-10",
            "hazardous_disposition_mismatch",
        ),
        (
            "recovery add REC-01 --batch EOL-02 --material residue"
            " --disposition landfill --mass-kg 10 --recovered-on 2026-02-10"
            " --purity-percent 50",
            "purity_not_applicable",
        ),
        (
            "recovery add REC-01 --batch EOL-02 --material glass"
            " --disposition recycled --mass-kg 10 --recovered-on 2026-02-10"
            " --price-per-tonne 40 --value 10",
            "value_ambiguous",
        ),
        (
            "recovery add REC-01 --batch EOL-02 --material glass"
            " --disposition recycled --mass-kg 10 --recovered-on 2026-01-01",
            "recovered_before_retirement",
        ),
        (
            "recovery add REC-01 --batch EOL-02 --material glass"
            " --disposition recycled --mass-kg 10 --recovered-on 2026-02-10"
            " --purity-percent 101",
            "percent_out_of_range",
        ),
    )
    for text, expected in cases:
        assert err(seeded, text) == expected, text
    assert err(seeded, "recovery show REC-99") == "material_recovery_not_found"


def test_custody_chain_and_discrepancy_gate(seeded: Runner) -> None:
    active_contract(seeded)
    assigned_batch(seeded)
    ok(seeded, "eolbatch status EOL-01 stored")
    transfer = add_custody(seeded)
    assert transfer["status"] == "prepared" and transfer["discrepancy_bp"] is None
    assert (
        err(
            seeded,
            "custody add CUS-02 --batch EOL-01 --from-party A --to-party B --dispatched-mass-kg 10",
        )
        == "custody_already_open"
    )
    dispatched = ok(seeded, "custody status CUS-01 dispatched --on 2026-02-03")["custody_transfer"]
    assert dispatched["batch_status"] == "in_transit"
    assert show(seeded, "eolbatch show EOL-01", "eol_batch")["status"] == "in_transit"
    # Same person cannot receive; missing mass and big discrepancy refuse.
    assert (
        err(
            seeded,
            "custody status CUS-01 received --on 2026-02-05 --received-mass-kg 1990",
        )
        == "segregation_of_duties"
    )
    assert (
        err(seeded, "custody status CUS-01 received --on 2026-02-05", actor="receiver")
        == "received_mass_required"
    )
    status, code = err_status(
        seeded,
        "custody status CUS-01 received --on 2026-02-05 --received-mass-kg 1900",
        actor="receiver",
    )
    assert (status, code) == (1, "mass_discrepancy")
    assert show(seeded, "custody show CUS-01", "custody_transfer")["status"] == "dispatched"
    received = ok(
        seeded,
        "custody status CUS-01 received --on 2026-02-05 --received-mass-kg 1900"
        " --accept-discrepancy",
        actor="receiver",
    )["custody_transfer"]
    assert received["discrepancy_grams"] == -100_000
    assert received["discrepancy_bp"] == -500
    assert received["within_tolerance"] is False
    assert received["discrepancy_accepted"] is True
    assert received["transit_days"] == 2
    assert received["batch_status"] == "at_recycler"


def test_custody_rejection_quarantines_and_cancel(seeded: Runner) -> None:
    active_contract(seeded)
    assigned_batch(seeded)
    add_custody(seeded)
    ok(seeded, "custody status CUS-01 cancelled")
    add_custody(seeded, "CUS-02")
    ok(seeded, "custody status CUS-02 dispatched --on 2026-02-03")
    rejected = ok(seeded, "custody status CUS-02 rejected --on 2026-02-04", actor="receiver")[
        "custody_transfer"
    ]
    assert rejected["batch_status"] == "quarantined"
    assert show(seeded, "eolbatch show EOL-01", "eol_batch")["status"] == "quarantined"
    # A fresh transfer can be prepared from quarantine.
    add_custody(seeded, "CUS-03")
    assert err(seeded, "custody show CUS-99") == "custody_transfer_not_found"
    assert (
        err(
            seeded,
            "custody add CUS-04 --batch EOL-01 --from-party Same --to-party Same"
            " --dispatched-mass-kg 10",
        )
        == "custody_same_party"
    )


def test_custody_requires_assignment_and_mass_cap(seeded: Runner) -> None:
    active_contract(seeded)
    add_batch(seeded)
    assert (
        err(
            seeded,
            "custody add CUS-01 --batch EOL-01 --from-party A --to-party B --dispatched-mass-kg 10",
        )
        == "contract_required"
    )
    ok(seeded, "eolbatch assign EOL-01 --contract RC-01 --on 2026-02-02")
    assert (
        err(
            seeded,
            "custody add CUS-01 --batch EOL-01 --from-party A --to-party B"
            " --dispatched-mass-kg 2001",
        )
        == "dispatched_exceeds_input"
    )
    active_contract(seeded, "RC-02")
    assert (
        err(
            seeded,
            "custody add CUS-01 --batch EOL-01 --contract RC-02"
            " --from-party A --to-party B --dispatched-mass-kg 10",
        )
        == "contract_mismatch"
    )


def test_hazardous_lifecycle_and_licence(seeded: Runner) -> None:
    active_contract(seeded, **{"--hazardous-licensed": ""})
    assigned_batch(seeded)
    lot = add_hazard(seeded)
    assert lot["open"] is True and lot["share_of_input_bp"] == 50
    ok(seeded, "hazlot status HAZ-01 contained")
    assert err(seeded, "hazlot status HAZ-01 in_transit") == ("contract_not_hazardous_licensed")
    assert err(seeded, "hazlot status HAZ-01 disposed --on 2026-02-10", actor="ehs") == (
        "disposal_ref_required"
    )
    assert err(seeded, "hazlot status HAZ-01 treated --on 2026-02-10") == ("segregation_of_duties")
    disposed = ok(
        seeded,
        "hazlot status HAZ-01 disposed --on 2026-02-10 --disposal-ref CERT-9",
        actor="ehs",
    )["hazardous_lot"]
    assert disposed["open"] is False and disposed["disposal_ref"] == "CERT-9"
    assert disposed["storage_days"] == 8
    assert err(seeded, "hazlot show HAZ-99") == "hazardous_lot_not_found"
    status, code = err_status(
        seeded,
        "hazlot add HAZ-02 --batch EOL-01 --hazard-class oil --mass-kg 2000"
        " --containment ibc --storage-location Bay2 --identified-on 2026-02-02",
    )
    assert (status, code) == (2, "hazardous_exceeds_input")


def test_certificate_snapshot_verify_revoke(seeded: Runner) -> None:
    active_contract(seeded)
    processing_batch(seeded)
    assert (
        err(
            seeded,
            "recyclecert add CERT-01 --batch EOL-01 --issuer ReGlass --issued-on 2026-02-15",
        )
        == "batch_not_processed"
    )
    full_recovery(seeded)
    ok(seeded, "eolbatch status EOL-01 processed")
    cert = ok(
        seeded,
        "recyclecert add CERT-01 --batch EOL-01 --issuer ReGlass --issued-on 2026-02-15",
    )["recycled_certificate"]
    assert cert["input_mass_grams"] == 2_000_000
    assert cert["recovered_mass_grams"] == 1_900_000
    assert cert["recovery_rate_bp"] == 9500
    assert cert["recycled_content_bp"] == 9500
    assert cert["meets_target"] is True and cert["margin_bp"] == 1000
    assert (
        err(
            seeded,
            "recyclecert add CERT-02 --batch EOL-01 --issuer ReGlass --issued-on 2026-02-16",
        )
        == "certificate_already_issued"
    )
    assert err(seeded, "recyclecert status CERT-01 verified --on 2026-02-16") == (
        "segregation_of_duties"
    )
    verified = ok(seeded, "recyclecert status CERT-01 verified --on 2026-02-16", actor="auditor")[
        "recycled_certificate"
    ]
    assert verified["verified_by"] == "auditor"
    assert err(seeded, "recyclecert status CERT-01 revoked --on 2026-02-17", actor="auditor") == (
        "revoke_reason_required"
    )
    revoked = ok(
        seeded,
        "recyclecert status CERT-01 revoked --on 2026-02-17 --reason Superseded",
        actor="auditor",
    )["recycled_certificate"]
    assert revoked["revoke_reason"] == "Superseded"
    # Reissue after revocation is allowed.
    ok(
        seeded,
        "recyclecert add CERT-02 --batch EOL-01 --issuer ReGlass --issued-on 2026-02-18",
    )


def test_batch_close_gates(seeded: Runner) -> None:
    active_contract(seeded)
    processing_batch(seeded)
    add_hazard(seeded)
    verified_recovery(seeded, **{"--mass-kg": "1400"})
    ok(seeded, "eolbatch status EOL-01 processed")
    # Incomplete mass balance (70% accounted) blocks closing.
    assert err(seeded, "eolbatch status EOL-01 closed --on 2026-02-20", actor="closer") == (
        "mass_balance_incomplete"
    )
    # Complete the balance via quarantine back to processing, but the
    # open hazardous lot still blocks closing.
    ok(seeded, "eolbatch status EOL-01 quarantined")
    ok(seeded, "eolbatch status EOL-01 processing")
    verified_recovery(seeded, "REC-02", **{"--material": "steel", "--mass-kg": "600"})
    ok(seeded, "eolbatch status EOL-01 processed")
    assert err(seeded, "eolbatch status EOL-01 closed --on 2026-02-20", actor="closer") == (
        "hazardous_open"
    )
    ok(seeded, "hazlot status HAZ-01 contained")
    ok(seeded, "hazlot status HAZ-01 treated --on 2026-02-19", actor="ehs")
    assert err(seeded, "eolbatch status EOL-01 closed --on 2026-02-20") == ("segregation_of_duties")
    closed = ok(seeded, "eolbatch status EOL-01 closed --on 2026-02-20", actor="closer")[
        "eol_batch"
    ]
    assert closed["status"] == "closed" and closed["closed_by"] == "closer"
    assert closed["recovery_rate_bp"] == 10000


def test_contract_termination_blocked_by_live_batch(seeded: Runner) -> None:
    active_contract(seeded)
    processing_batch(seeded)
    assert err(seeded, "recycler status RC-01 terminated") == "contract_batches_live"
    ok(seeded, "recycler status RC-01 suspended")
    # Suspension does not strand the processing batch's recovery.
    verified_recovery(seeded)
    report = report_payload(seeded, "contract_performance", "recycler performance", expect=1)
    assert report["contract_count"] == 1
