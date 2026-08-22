"""PV recovery runs, offtake certificates, report, schema v84."""

from __future__ import annotations

import json
from pathlib import Path

from solvara.schema import SCHEMA_VERSION
from tests.conftest import Runner, err, err_status, ok
from tests.test_pvre_plants import accepted_batch, add_batch, operating

RUN = (
    "pvrerun add {code} --batch {batch} --line {line} --run-on {run_on}"
    " --input-tonnes {input} --glass-tonnes {glass} --silicon-tonnes {silicon}"
    " --silver-kg {silver} --copper-tonnes {copper}"
    " --hazardous-tonnes {hazardous} --residue-tonnes {residue}"
)
CERT = (
    "pvrecert add {code} --plant PVRE-01 --material {material}"
    " --buyer-ref {buyer} --issued-on {issued} --mass-kg {mass}"
)


def _run_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "batch": "BATCH-01",
        "line": "LINE-01",
        "run_on": "2026-02-03",
        "input": "20",
        "glass": "15",
        "silicon": "1.6",
        "silver": "20",
        "copper": "0.8",
        "hazardous": "0.2",
        "residue": "2.3",
    }
    fields.update(over)
    return fields


def add_run(run: Runner, code: str = "RUN-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, RUN.format(**_run_fields(code, **over)))["pvre_run"]


def verified_run(run: Runner) -> dict:  # type: ignore[type-arg]
    accepted_batch(run)
    add_run(run)
    return ok(run, "pvrerun status RUN-01 verified --on 2026-02-04", actor="chief.engineer")[
        "pvre_run"
    ]


def _cert_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "material": "glass",
        "buyer": "GLASSCO",
        "issued": "2026-02-05",
        "mass": "10000",
    }
    fields.update(over)
    return fields


def test_run_mass_balance_derived_yields(seeded: Runner) -> None:
    accepted_batch(seeded)
    run = add_run(seeded)
    assert run["recovered_g"] == 17_420_000
    assert run["recovery_bp"] == 8710
    assert run["target_met"] is True
    assert run["hazardous_bp"] == 100
    assert run["unexplained_g"] == 80_000
    assert run["glass_yield_bp"] == 7500
    assert run["silver_yield_bp"] == 10
    batch = ok(seeded, "pvrebatch show BATCH-01")["pvre_batch"]
    assert batch["remaining_g"] == 0
    assert batch["unverified_runs"] == 1


def test_run_balance_and_band_validation(seeded: Runner) -> None:
    accepted_batch(seeded)
    cases = [
        ({"glass": "16"}, "pvre_run_balance_negative_loss"),
        ({"residue": "1"}, "pvre_run_unexplained_too_high"),
        (
            {"glass": "17.2", "silicon": "0.8", "silver": "10", "copper": "0.4", "residue": "1.3"},
            "pvre_run_yield_above_band",
        ),
        ({"silver": "300", "residue": "2"}, "pvre_run_yield_above_band"),
        ({"run_on": "2026-01-31"}, "pvre_run_before_batch"),
    ]
    for over, code in cases:
        status, found = err_status(seeded, RUN.format(**_run_fields("RUN-01", **over)))
        assert (status, found) == (2, code), over
    # Hazardous share above the 2% plant cap is a conflict.
    status, code = err_status(
        seeded, RUN.format(**_run_fields("RUN-01", hazardous="0.6", residue="1.9"))
    )
    assert (status, code) == (1, "pvre_run_hazardous_above_cap")


def test_run_requires_accepted_batch_and_operating_line(seeded: Runner) -> None:
    operating(seeded)
    add_batch(seeded)
    assert err(seeded, RUN.format(**_run_fields("RUN-01"))) == "pvre_batch_not_accepted"
    ok(seeded, "pvrebatch status BATCH-01 accepted --on 2026-02-02", actor="chief.engineer")
    ok(seeded, "pvreline status LINE-01 maintenance")
    assert err(seeded, RUN.format(**_run_fields("RUN-01"))) == "pvre_line_not_operating"
    ok(seeded, "pvreline status LINE-01 operating")
    add_run(
        seeded,
        input="10",
        glass="7.5",
        silicon="0.8",
        silver="10",
        copper="0.4",
        hazardous="0.1",
        residue="1.15",
    )
    assert (
        err(
            seeded,
            RUN.format(
                **_run_fields(
                    "RUN-02",
                    input="1",
                    glass="0.7",
                    silicon="0.08",
                    silver="1",
                    copper="0.04",
                    hazardous="0.01",
                    residue="0.16",
                )
            ),
        )
        == "pvre_run_duplicate"
    )
    # The other half of the batch runs the next day, then it is full.
    add_run(
        seeded,
        code="RUN-02",
        run_on="2026-02-04",
        input="10",
        glass="7.5",
        silicon="0.8",
        silver="10",
        copper="0.4",
        hazardous="0.1",
        residue="1.15",
    )
    status, code = err_status(
        seeded,
        RUN.format(
            **_run_fields(
                "RUN-03",
                run_on="2026-02-05",
                input="1",
                glass="0.7",
                silicon="0.08",
                silver="1",
                copper="0.04",
                hazardous="0.01",
                residue="0.16",
            )
        ),
    )
    assert (status, code) == (1, "pvre_run_above_batch_remaining")


def test_run_verification_and_batch_processed(seeded: Runner) -> None:
    accepted_batch(seeded)
    add_run(seeded)
    assert err(seeded, "pvrerun status RUN-01 verified") == "segregation_of_duties"
    status, code = err_status(
        seeded, "pvrerun status RUN-01 verified --on 2026-02-02", actor="chief.engineer"
    )
    assert (status, code) == (2, "pvre_run_verified_before_run")
    run = ok(seeded, "pvrerun status RUN-01 verified --on 2026-02-04", actor="chief.engineer")[
        "pvre_run"
    ]
    assert run["verified_by"] == "chief.engineer"
    batch = ok(seeded, "pvrebatch status BATCH-01 processed")["pvre_batch"]
    assert batch["status"] == "processed"
    assert batch["verified_cover_bp"] == 10_000
    plant = ok(seeded, "pvreplant show PVRE-01")["pvre_plant"]
    assert plant["recovery_bp"] == 8710 and plant["hazardous_bp"] == 100


def test_cert_capped_by_verified_recovery(seeded: Runner) -> None:
    accepted_batch(seeded)
    add_run(seeded)
    # Recorded but unverified recovery certifies nothing.
    assert err(seeded, CERT.format(**_cert_fields("CERT-01"))) == "pvre_cert_above_recovered"
    ok(seeded, "pvrerun status RUN-01 verified --on 2026-02-04", actor="chief.engineer")
    cert = ok(seeded, CERT.format(**_cert_fields("CERT-01")))["pvre_cert"]
    assert cert["verified_recovered_g"] == 15_000_000
    assert cert["headroom_g"] == 5_000_000
    assert cert["certified_bp_of_recovered"] == 6667
    # 10 t live plus 6 t more passes the 15 t of verified glass.
    assert (
        err(seeded, CERT.format(**_cert_fields("CERT-02", mass="6000")))
        == "pvre_cert_above_recovered"
    )
    silver = ok(seeded, CERT.format(**_cert_fields("CERT-02", material="silver", mass="15")))[
        "pvre_cert"
    ]
    assert silver["verified_recovered_g"] == 20_000
    assert silver["headroom_g"] == 5_000
    assert err(seeded, "pvrecert status CERT-01 confirmed") == "segregation_of_duties"
    cert = ok(seeded, "pvrecert status CERT-01 confirmed --on 2026-02-06", actor="chief.engineer")[
        "pvre_cert"
    ]
    assert cert["confirmed_by"] == "chief.engineer"
    listed = ok(seeded, "pvrecert list --plant PVRE-01 --material glass")["pvre_certs"]
    assert [row["code"] for row in listed] == ["CERT-01"]


def test_report_concern_exit_one_and_clean_exit_zero(seeded: Runner) -> None:
    verified_run(seeded)
    status, payload, _ = seeded("pvreplant", "report", "--as-of", "2026-02-10")
    assert status == 0
    report = payload["pvre_plant_report"]  # type: ignore[index]
    assert report["concern_count"] == 0
    assert report["recovered_g"] == 17_420_000
    # A quarantined batch and an unconfirmed certificate are concerns.
    add_batch(seeded, code="BATCH-02", source="FARM-B", received="2026-02-08")
    ok(seeded, "pvrebatch status BATCH-02 quarantined")
    ok(seeded, CERT.format(**_cert_fields("CERT-01", issued="2026-02-09")))
    status, payload, _ = seeded("pvreplant", "report", "--as-of", "2026-02-10")
    assert status == 1
    report = payload["pvre_plant_report"]  # type: ignore[index]
    assert report["has_pvre_concern"] is True
    row = report["plants"][0]
    assert row["quarantined_batches"] == 1
    assert row["issued_certs"] == 1
    assert row["recovery_low"] is False


def test_report_flags_low_recovery_and_stale_runs(seeded: Runner) -> None:
    accepted_batch(seeded)
    # Recovery 79.05% sits below the 85% plant target.
    add_run(seeded, glass="14", silicon="1.2", silver="10", copper="0.6", residue="3.9")
    ok(seeded, "pvrerun status RUN-01 verified --on 2026-02-04", actor="chief.engineer")
    status, payload, _ = seeded("pvreplant", "report", "--as-of", "2026-04-01")
    assert status == 1
    row = payload["pvre_plant_report"]["plants"][0]  # type: ignore[index]
    assert row["recovery_bp"] == 7905
    assert row["recovery_low"] is True
    assert row["stale_runs"] is True


def test_export_carries_pvre_tables(seeded: Runner, tmp_path: Path) -> None:
    verified_run(seeded)
    ok(seeded, CERT.format(**_cert_fields("CERT-01")))
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    tables = document["tables"]
    expected = {
        "pvre_plants": ["PVRE-01"],
        "pvre_lines": ["LINE-01"],
        "pvre_batches": ["BATCH-01"],
        "pvre_runs": ["RUN-01"],
        "pvre_certs": ["CERT-01"],
    }
    for table, codes in expected.items():
        assert sorted(row["code"] for row in tables[table]) == codes, table


def test_schema_version_is_84_and_surface(run: Runner) -> None:
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    from solvara.cli import MUTATING, build_parser, leaf_commands

    groups = ("pvreplant", "pvreline", "pvrebatch", "pvrerun", "pvrecert")
    leaves = {leaf for leaf in leaf_commands(build_parser()) if leaf.split()[0] in groups}
    assert "pvreplant report" in leaves and "pvrecert add" in leaves
    assert {leaf for leaf in leaves if leaf in MUTATING} == {
        f"{group} {action}" for group in groups for action in ("add", "status")
    }


def test_text_mode_lists_plants(seeded: Runner) -> None:
    operating(seeded)
    status, _payload, text = seeded("pvreplant", "list", as_json=False)
    assert status == 0
    assert "PVRE-01" in text
