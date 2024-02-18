"""Panel & turbine circularity: contracts, batches, composition."""

from __future__ import annotations

import pytest

from solvara.schema import SCHEMA_VERSION
from solvara.tables import TABLE_ORDER
from solvara.units import format_kg, mass_value_cents, parse_mass_grams
from tests.conftest import (
    Runner,
    assert_cli_surface,
    entity_factory,
    err,
    err_status,
    ok,
)

add_contract = entity_factory(
    ("recycler", "add"),
    {
        "--recycler": "ReGlass",
        "--facility": "PlantA",
        "--permit-ref": "PERMIT-1",
        "--scope": "both",
        "--starts-on": "2026-01-01",
        "--ends-on": "2028-01-01",
        "--target-recovery-percent": "85",
        "--gate-fee-per-tonne": "120",
        "--hazardous-licensed": None,
    },
    "recycling_contract",
    "RC-01",
)
add_batch = entity_factory(
    ("eolbatch", "add"),
    {
        "--site": "SITE-01",
        "--asset": "PV-01",
        "--source-kind": "panel",
        "--origin": "end_of_life",
        "--unit-count": "100",
        "--unit-mass-kg": "20",
        "--retired-on": "2026-02-01",
    },
    "eol_batch",
    "EOL-01",
)
add_composition = entity_factory(
    ("composition", "add"),
    {
        "--batch": "EOL-01",
        "--material": "glass",
        "--expected-mass-kg": "1400",
    },
    "batch_composition",
    "CMP-01",
)

_RECYCLING_TABLES = {
    "recycling_contracts",
    "eol_batches",
    "batch_compositions",
    "material_recoveries",
    "custody_transfers",
    "hazardous_lots",
    "recycled_certificates",
}


def show(run: Runner, text: str, key: str) -> dict:  # type: ignore[type-arg]
    return ok(run, text)[key]


def active_contract(run: Runner, code: str = "RC-01", **over: str | None) -> dict:  # type: ignore[type-arg]
    add_contract(run, code, **over)
    return ok(run, f"recycler status {code} active --on 2026-01-02", actor="approver")[
        "recycling_contract"
    ]


def assigned_batch(run: Runner, code: str = "EOL-01", **over: str | None) -> dict:  # type: ignore[type-arg]
    add_batch(run, code, **over)
    ok(run, f"eolbatch assign {code} --contract RC-01 --on 2026-02-02")
    return show(run, f"eolbatch show {code}", "eol_batch")


def processing_batch(run: Runner, code: str = "EOL-01", **over: str | None) -> dict:  # type: ignore[type-arg]
    """Assigned batch dispatched, received and processing (2000 kg)."""
    assigned_batch(run, code, **over)
    ok(run, f"eolbatch status {code} stored")
    ok(
        run,
        f"custody add CUS-{code} --batch {code} --from-party NorthField"
        " --to-party ReGlass --dispatched-mass-kg 2000",
    )
    ok(run, f"custody status CUS-{code} dispatched --on 2026-02-03")
    ok(
        run,
        f"custody status CUS-{code} received --on 2026-02-05" " --received-mass-kg 1990",
        actor="receiver",
    )
    ok(run, f"eolbatch status {code} processing")
    return show(run, f"eolbatch show {code}", "eol_batch")


def test_mass_units_exact() -> None:
    assert parse_mass_grams("1250.500") == 1_250_500
    assert parse_mass_grams("0.001") == 1
    assert format_kg(1_250_500) == "1250.500"
    assert format_kg(-1500) == "-1.500"
    assert mass_value_cents(1_500_000, 4000) == 6000
    assert mass_value_cents(1, 500_000) == 1  # half-up, stated once
    with pytest.raises(Exception, match="fractional grams"):
        parse_mass_grams("1.0001")


def test_contract_lifecycle_and_second_person_approval(seeded: Runner) -> None:
    contract = add_contract(seeded)
    assert contract["status"] == "draft"
    assert contract["target_recovery_bp"] == 8500
    assert contract["gate_fee_cents_per_tonne"] == 12000
    assert contract["hazardous_licensed"] is True
    status, code = err_status(seeded, "recycler status RC-01 active --on 2026-01-02")
    assert (status, code) == (1, "segregation_of_duties")
    assert show(seeded, "recycler show RC-01", "recycling_contract")["status"] == "draft"
    active = ok(seeded, "recycler status RC-01 active --on 2026-01-02", actor="approver")[
        "recycling_contract"
    ]
    assert active["approved_by"] == "approver" and active["approved_on"] == "2026-01-02"
    ok(seeded, "recycler status RC-01 suspended")
    ok(seeded, "recycler status RC-01 active")
    assert err(seeded, "recycler status RC-01 draft") == "bad_transition"
    assert err(seeded, "recycler status RC-01 active") == "already_in_status"
    listed = ok(seeded, "recycler list --status active --scope both")["recycling_contracts"]
    assert [row["code"] for row in listed] == ["RC-01"]
    assert ok(seeded, "recycler list --recycler Other")["recycling_contracts"] == []


def test_contract_validation(seeded: Runner) -> None:
    assert err(seeded, "recycler show RC-99") == "recycling_contract_not_found"
    add_contract(seeded)
    status, code = err_status(
        seeded,
        "recycler add RC-01 --recycler X --facility Y --permit-ref P"
        " --scope panel --starts-on 2026-01-01 --ends-on 2027-01-01"
        " --target-recovery-percent 80",
    )
    assert (status, code) == (1, "duplicate_code")
    for over, expected in (
        ({"--ends-on": "2026-01-01"}, "bad_period"),
        ({"--target-recovery-percent": "0"}, "percent_out_of_range"),
        ({"--target-recovery-percent": "100.01"}, "percent_out_of_range"),
        ({"--gate-fee-per-tonne": "-1"}, "negative_value"),
        ({"--recycler": ""}, "blank_value"),
    ):
        status, payload, _ = seeded(
            "recycler",
            "add",
            "RC-02",
            "--recycler",
            over.get("--recycler", "ReGlass"),
            "--facility",
            "PlantA",
            "--permit-ref",
            "P-2",
            "--scope",
            "panel",
            "--starts-on",
            "2026-01-01",
            "--ends-on",
            over.get("--ends-on", "2028-01-01"),
            "--target-recovery-percent",
            over.get("--target-recovery-percent", "85"),
            "--gate-fee-per-tonne",
            over.get("--gate-fee-per-tonne", "10"),
        )
        assert status == 2 and payload["error"] == expected, over  # type: ignore[index]


def test_contract_approval_before_start_and_expiry(seeded: Runner) -> None:
    add_contract(seeded, **{"--starts-on": "2026-06-01"})
    status, code = err_status(
        seeded, "recycler status RC-01 active --on 2026-05-01", actor="approver"
    )
    assert (status, code) == (2, "approved_before_start")
    ok(seeded, "recycler status RC-01 active --on 2026-06-01", actor="approver")
    # Expiry only once the term has ended (ends 2028, today is earlier
    # in test time only if the clock says so; assert via far-future end).
    add_contract(seeded, "RC-02", **{"--ends-on": "2099-01-01"})
    ok(seeded, "recycler status RC-02 active --on 2026-01-02", actor="approver")
    assert err(seeded, "recycler status RC-02 expired") == "not_ended"


def test_batch_register_and_derived_mass(seeded: Runner) -> None:
    batch = add_batch(seeded)
    assert batch["input_mass_grams"] == 2_000_000
    assert batch["input_mass_kg"] == "2000.000"
    assert batch["status"] == "collected" and batch["contract"] is None
    assert batch["accounted_bp"] == 0 and batch["recovery_rate_bp"] == 0
    assert batch["meets_target"] is None
    listed = ok(seeded, "eolbatch list --site SITE-01 --source-kind panel")["eol_batches"]
    assert [row["code"] for row in listed] == ["EOL-01"]
    assert err(seeded, "eolbatch show EOL-99") == "eol_batch_not_found"
    assert ok(seeded, "eolbatch list --site SITE-99")["eol_batches"] == []


def test_batch_validation_and_asset_rules(seeded: Runner) -> None:
    cases = (
        ({"--unit-count": "0"}, "non_positive_value"),
        ({"--unit-mass-kg": "0"}, "non_positive_value"),
        ({"--unit-mass-kg": "20.0001"}, "fractional_unit"),
        ({"--asset": "BAT-01"}, "source_asset_mismatch"),
        ({"--site": "SITE-99"}, "site_not_found"),
        ({"--retired-on": "2026-13-01"}, "bad_date"),
    )
    for over, expected in cases:
        from tests.conftest import command

        status, payload, _ = command(
            seeded,
            ("eolbatch", "add"),
            {
                "--site": "SITE-01",
                "--asset": "PV-01",
                "--source-kind": "panel",
                "--origin": "end_of_life",
                "--unit-count": "100",
                "--unit-mass-kg": "20",
                "--retired-on": "2026-02-01",
            },
            "EOL-02",
            **over,
        )
        assert payload["error"] == expected, over  # type: ignore[index]
        assert status in (1, 2)
    # Turbine blade from a turbine asset is fine; without asset too.
    ok(
        seeded,
        "asset add WT-01 --site SITE-01 --kind wind_turbine --name Turbine1" " --rated-kw 3000",
    )
    ok(seeded, "asset status WT-01 installed")
    blade = add_batch(
        seeded,
        "EOL-BLADE",
        **{
            "--asset": "WT-01",
            "--source-kind": "turbine_blade",
            "--unit-count": "3",
            "--unit-mass-kg": "8000",
        },
    )
    assert blade["input_mass_kg"] == "24000.000"


def test_batch_assignment_scope_term_and_licence(seeded: Runner) -> None:
    active_contract(seeded, **{"--scope": "turbine", "--hazardous-licensed": ""})
    add_batch(seeded)
    assert (
        err(seeded, "eolbatch assign EOL-01 --contract RC-01 --on 2026-02-02")
        == "contract_scope_mismatch"
    )
    active_contract(seeded, "RC-02", **{"--hazardous-licensed": ""})
    assert (
        err(seeded, "eolbatch assign EOL-01 --contract RC-02 --on 2026-01-15")
        == "assigned_before_retirement"
    )
    assert (
        err(seeded, "eolbatch assign EOL-01 --contract RC-02 --on 2029-01-01")
        == "contract_out_of_term"
    )
    assigned = ok(seeded, "eolbatch assign EOL-01 --contract RC-02 --on 2026-02-02")["eol_batch"]
    assert assigned["contract"] == "RC-02" and assigned["contract_target_bp"] == 8500
    # Hazardous lot blocks assignment to an unlicensed contract.
    add_batch(seeded, "EOL-02")
    ok(
        seeded,
        "hazlot add HAZ-01 --batch EOL-02 --hazard-class lead --mass-kg 10"
        " --containment drum --storage-location Bay1 --identified-on 2026-02-02",
    )
    assert (
        err(seeded, "eolbatch assign EOL-02 --contract RC-02 --on 2026-02-03")
        == "contract_not_hazardous_licensed"
    )
    # Draft contract cannot take assignments.
    add_contract(seeded, "RC-03")
    assert (
        err(seeded, "eolbatch assign EOL-02 --contract RC-03 --on 2026-02-03")
        == "contract_not_active"
    )


def test_batch_status_machine_and_custody_gate(seeded: Runner) -> None:
    active_contract(seeded)
    assigned_batch(seeded)
    assert err(seeded, "eolbatch status EOL-01 in_transit") == "bad_transition"
    ok(seeded, "eolbatch status EOL-01 stored")
    assert err(seeded, "eolbatch status EOL-01 in_transit") == "custody_required"
    assert err(seeded, "eolbatch status EOL-01 processing") == "bad_transition"
    ok(seeded, "eolbatch status EOL-01 quarantined")
    ok(seeded, "eolbatch status EOL-01 stored")
    ok(seeded, "eolbatch status EOL-01 cancelled")
    assert err(seeded, "eolbatch status EOL-01 stored") == "bad_transition"
    # Processing needs a contract (quarantine -> processing path).
    add_batch(seeded, "EOL-02")
    ok(seeded, "eolbatch status EOL-02 quarantined")
    assert err(seeded, "eolbatch status EOL-02 processing") == "contract_required"


def test_composition_caps_and_verification(seeded: Runner) -> None:
    add_batch(seeded)
    comp = add_composition(seeded)
    assert comp["share_bp"] == 7000 and comp["status"] == "declared"
    assert (
        err(
            seeded,
            "composition add CMP-02 --batch EOL-01 --material glass" " --expected-mass-kg 10",
        )
        == "composition_duplicate"
    )
    status, code = err_status(
        seeded,
        "composition add CMP-03 --batch EOL-01 --material steel" " --expected-mass-kg 700",
    )
    assert (status, code) == (2, "composition_exceeds_input")
    ok(
        seeded,
        "composition add CMP-03 --batch EOL-01 --material steel" " --expected-mass-kg 600",
    )
    batch = show(seeded, "eolbatch show EOL-01", "eol_batch")
    assert batch["composition_bp"] == 10000
    assert err(seeded, "composition status CMP-01 verified --on 2026-02-03") == (
        "segregation_of_duties"
    )
    verified = ok(seeded, "composition status CMP-01 verified --on 2026-02-03", actor="verifier")[
        "batch_composition"
    ]
    assert verified["verified_by"] == "verifier"
    assert err(seeded, "composition show CMP-99") == "batch_composition_not_found"
    listed = ok(seeded, "composition list --batch EOL-01 --material glass")["batch_compositions"]
    assert [row["code"] for row in listed] == ["CMP-01"]


def test_recycling_tables_export_and_cli_surface(seeded: Runner, tmp_path) -> None:  # type: ignore[no-untyped-def]
    assert SCHEMA_VERSION >= 43
    assert SCHEMA_VERSION >= 41
    assert set(TABLE_ORDER) >= _RECYCLING_TABLES
    ordered = [name for name in TABLE_ORDER if name in _RECYCLING_TABLES]
    assert ordered.index("recycling_contracts") < ordered.index("eol_batches")
    assert ordered.index("eol_batches") < ordered.index("material_recoveries")
    active_contract(seeded)
    processing_batch(seeded)
    path = tmp_path / "export.json"
    ok(seeded, f"export {path}")
    import json

    payload = json.loads(path.read_text())
    assert payload["schema_version"] == SCHEMA_VERSION
    assert payload["tables"]["eol_batches"][0]["code"] == "EOL-01"
    assert_cli_surface(
        {
            "recycler add",
            "recycler status",
            "eolbatch add",
            "eolbatch assign",
            "eolbatch status",
            "composition add",
            "composition status",
            "recovery add",
            "recovery status",
            "custody add",
            "custody status",
            "hazlot add",
            "hazlot status",
            "recyclecert add",
            "recyclecert status",
        },
        {
            "recycler list",
            "recycler show",
            "recycler performance",
            "eolbatch list",
            "eolbatch show",
            "eolbatch mass-balance",
            "composition list",
            "composition show",
            "recovery list",
            "recovery show",
            "recovery rate",
            "custody list",
            "custody show",
            "custody aging",
            "hazlot list",
            "hazlot show",
            "hazlot summary",
            "recyclecert list",
            "recyclecert show",
            "recyclecert summary",
        },
    )
