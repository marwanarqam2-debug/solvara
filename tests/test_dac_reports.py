"""Purity and ageing assays and the DAC contactor report.

Purity grade and result are derived from the composition and
the contactor floor; ageing retention and health are derived
from capacity, attrition and oxidation; the report exits 1 on
failed or stale regeneration, purity or ageing evidence,
unverified records, low mean recovery or sorbent watch/replace,
and only for active contactors.
"""

from __future__ import annotations

import json
from pathlib import Path

from solvara.schema import SCHEMA_VERSION
from tests.conftest import Runner, assert_cli_surface, err, ok, report_payload
from tests.test_dac_ops import active_contactor, add_regen, verified_regen

PURITY = (
    "dacpurity add {code} --contactor {contactor}{regen}"
    " --sampled-on {sampled} --co2-bp {co2} --oxygen-bp {oxygen}"
    " --nitrogen-bp {nitrogen} --moisture-bp {moisture}"
)
AGEING = (
    "dacageing add {code} --contactor {contactor}"
    " --sampled-on {sampled} --cycles-completed {cycles}"
    " --fresh-capacity-milli-mmol-g {fresh}"
    " --capacity-milli-mmol-g {capacity} --attrition-bp {attrition}"
    " --oxidation-bp {oxidation}"
    " --pressure-drop-milli-bar {drop}"
)


def _purity_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "contactor": "DAC-01",
        "regen": "",
        "sampled": "2026-01-06",
        "co2": "9950",
        "oxygen": "20",
        "nitrogen": "20",
        "moisture": "10",
    }
    fields.update(over)
    return fields


def add_purity(run: Runner, code: str = "PU-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, PURITY.format(**_purity_fields(code, **over)))["dac_purity_assay"]


def verified_purity(run: Runner, code: str = "PU-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_purity(run, code, **over)
    return ok(run, f"dacpurity status {code} verified --on 2026-01-07", actor="qa.lead")[
        "dac_purity_assay"
    ]


def _ageing_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "contactor": "DAC-01",
        "sampled": "2026-01-07",
        "cycles": "1000",
        "fresh": "2000",
        "capacity": "1900",
        "attrition": "100",
        "oxidation": "100",
        "drop": "50",
    }
    fields.update(over)
    return fields


def add_ageing(run: Runner, code: str = "AG-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, AGEING.format(**_ageing_fields(code, **over)))["dac_ageing_assay"]


def verified_ageing(run: Runner, code: str = "AG-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_ageing(run, code, **over)
    return ok(
        run,
        f"dacageing status {code} verified --on {over.get('verified_on', '2026-01-08')}",
        actor="qa.lead",
    )["dac_ageing_assay"]


def plant(run: Runner) -> None:
    """One active contactor with clean verified evidence."""
    active_contactor(run)
    verified_regen(run)
    verified_purity(run, regen=" --regeneration RG-01")
    verified_ageing(run)


def test_purity_storage_grade_and_figures(seeded: Runner) -> None:
    active_contactor(seeded)
    verified_regen(seeded)
    assay = add_purity(seeded, regen=" --regeneration RG-01")
    assert assay["grade"] == "storage"
    assert assay["result"] == "pass"
    assert assay["passed"] is True
    assert assay["other_bp"] == 0
    assert assay["impurity_bp"] == 50
    assert assay["margin_bp"] == 450
    assert assay["co2_percent"] == "99.50%"
    assert assay["regeneration"] == "RG-01"
    contactor = ok(seeded, "daccontactor show DAC-01")["dac_contactor"]
    assert contactor["purity_assays"] == 1
    assert contactor["unverified_purity"] == 1
    assert contactor["failed_purity"] == 0


def test_purity_grades_by_weakest_figure(seeded: Runner) -> None:
    active_contactor(seeded)
    cases = [
        (
            "PU-I1",
            {"co2": "9600", "oxygen": "100", "nitrogen": "250", "moisture": "50"},
            "industrial",
            "pass",
        ),
        (
            "PU-I2",
            {"co2": "9950", "oxygen": "51", "nitrogen": "-51", "moisture": "10"},
            "industrial",
            "pass",
        ),
        (
            "PU-R1",
            {"co2": "9400", "oxygen": "100", "nitrogen": "450", "moisture": "50"},
            "reject",
            "fail",
        ),
        (
            "PU-R2",
            {"co2": "9700", "oxygen": "201", "nitrogen": "49", "moisture": "50"},
            "reject",
            "fail",
        ),
        (
            "PU-R3",
            {"co2": "9700", "oxygen": "100", "nitrogen": "99", "moisture": "101"},
            "reject",
            "fail",
        ),
        (
            "PU-E1",
            {"co2": "9900", "oxygen": "50", "nitrogen": "25", "moisture": "25"},
            "storage",
            "pass",
        ),
        (
            "PU-E2",
            {"co2": "9500", "oxygen": "200", "nitrogen": "200", "moisture": "100"},
            "industrial",
            "fail",
        ),
    ]
    # PU-I2 needs a valid composition: rebuild it explicitly.
    cases[1] = (
        "PU-I2",
        {"co2": "9900", "oxygen": "51", "nitrogen": "39", "moisture": "10"},
        "industrial",
        "pass",
    )
    for index, (code, over, grade, result) in enumerate(cases):
        over = {**over, "sampled": f"2026-01-{6 + index:02d}"}
        assay = add_purity(seeded, code, **over)
        assert assay["grade"] == grade, code
        assert assay["result"] == result, code
        assert assay["other_bp"] == 0, code


def test_purity_remainder_derived(seeded: Runner) -> None:
    active_contactor(seeded)
    assay = add_purity(seeded, co2="9900", oxygen="20", nitrogen="20", moisture="10")
    assert assay["other_bp"] == 50
    over = PURITY.format(
        **_purity_fields("PU-OVER", co2="9950", oxygen="100", sampled="2026-01-07")
    )
    assert err(seeded, over) == "dac_purity_composition_over"


def test_purity_contactor_floor(seeded: Runner) -> None:
    active_contactor(seeded, "DAC-STRICT", purity="9900")
    assay = add_purity(
        seeded,
        "PU-STRICT",
        contactor="DAC-STRICT",
        co2="9850",
        oxygen="50",
        nitrogen="75",
        moisture="25",
    )
    assert assay["grade"] == "industrial"
    assert assay["result"] == "fail"
    assert assay["margin_bp"] == -50


def test_purity_gates(seeded: Runner) -> None:
    active_contactor(seeded)
    active_contactor(seeded, "DAC-02")
    verified_regen(seeded)
    verified_regen(seeded, "RG-02", contactor="DAC-02")
    cases = [
        ({"contactor": "DAC-99"}, "dac_contactor_not_found"),
        ({"regen": " --regeneration RG-99"}, "dac_regeneration_not_found"),
        ({"regen": " --regeneration RG-02"}, "dac_purity_regeneration_mismatch"),
        (
            {"regen": " --regeneration RG-01", "sampled": "2026-01-04"},
            "dac_purity_before_regeneration",
        ),
        ({"sampled": "2025-12-31"}, "dac_purity_before_contactor"),
        ({"co2": "10001"}, "dac_co2_bp_out_of_range"),
        ({"oxygen": "-1"}, "dac_oxygen_bp_out_of_range"),
        ({"nitrogen": "10001"}, "dac_nitrogen_bp_out_of_range"),
        ({"moisture": "-1"}, "dac_moisture_bp_out_of_range"),
    ]
    for index, (over, code) in enumerate(cases):
        text = PURITY.format(**_purity_fields(f"BAD-{index}", **over))
        assert err(seeded, text) == code, over
    add_purity(seeded, regen=" --regeneration RG-01")
    duplicate = PURITY.format(
        **_purity_fields("PU-02", regen=" --regeneration RG-01", sampled="2026-01-08")
    )
    assert err(seeded, duplicate) == "dac_purity_duplicate_regeneration"
    add_purity(seeded, "PU-DAY", sampled="2026-01-09")
    duplicate_day = PURITY.format(**_purity_fields("PU-03", sampled="2026-01-09"))
    assert err(seeded, duplicate_day) == "dac_purity_duplicate_day"
    add_regen(seeded, "RG-VOID", regenerated="2026-01-09")
    ok(seeded, "dacregen status RG-VOID void --on 2026-01-10")
    voided = PURITY.format(
        **_purity_fields("PU-VOID", regen=" --regeneration RG-VOID", sampled="2026-01-10")
    )
    assert err(seeded, voided) == "dac_purity_regeneration_void"


def test_purity_verification_and_filters(seeded: Runner) -> None:
    active_contactor(seeded)
    add_purity(seeded)
    same = "dacpurity status PU-01 verified --on 2026-01-07"
    assert err(seeded, same) == "segregation_of_duties"
    early = "dacpurity status PU-01 verified --on 2026-01-05"
    assert err(seeded, early, actor="qa.lead") == ("dac_purity_verified_before_sampled")
    ok(seeded, same, actor="qa.lead")
    assert err(seeded, "dacpurity status PU-01 void --on 2026-01-08") == ("bad_transition")
    add_purity(
        seeded,
        "PU-02",
        sampled="2026-01-08",
        co2="9400",
        oxygen="100",
        nitrogen="450",
        moisture="50",
    )
    listed = ok(seeded, "dacpurity list")["dac_purity_assays"]
    assert [row["code"] for row in listed] == ["PU-01", "PU-02"]
    storage = ok(seeded, "dacpurity list --grade storage")["dac_purity_assays"]
    assert [row["code"] for row in storage] == ["PU-01"]
    failed = ok(seeded, "dacpurity list --result fail")["dac_purity_assays"]
    assert [row["code"] for row in failed] == ["PU-02"]
    assert err(seeded, "dacpurity show PU-99") == "dac_purity_not_found"


def test_ageing_healthy_and_figures(seeded: Runner) -> None:
    active_contactor(seeded)
    assay = add_ageing(seeded)
    assert assay["health"] == "healthy"
    assert assay["retention_bp"] == 9500
    assert assay["retention_percent"] == "95.00%"
    assert assay["capacity_loss_bp"] == 500
    assert assay["life_used_bp"] == 1000
    assert assay["remaining_cycles"] == 9000
    contactor = ok(seeded, "daccontactor show DAC-01")["dac_contactor"]
    assert contactor["ageing_assays"] == 1
    assert contactor["unverified_ageing"] == 1


def test_ageing_health_by_weakest_figure(seeded: Runner) -> None:
    active_contactor(seeded)
    cases = [
        ("AG-W1", {"capacity": "1600"}, "watch"),
        ("AG-W2", {"attrition": "1000"}, "watch"),
        ("AG-W3", {"oxidation": "1000"}, "watch"),
        ("AG-R1", {"capacity": "1400"}, "replace"),
        ("AG-R2", {"attrition": "1600"}, "replace"),
        ("AG-R3", {"oxidation": "1600"}, "replace"),
        ("AG-E1", {"capacity": "1800", "attrition": "500", "oxidation": "500"}, "healthy"),
        ("AG-E2", {"capacity": "1500", "attrition": "1500", "oxidation": "1500"}, "watch"),
        ("AG-LIFE", {"cycles": "10001"}, "replace"),
        ("AG-EDGE", {"cycles": "10000"}, "healthy"),
    ]
    for index, (code, over, health) in enumerate(cases):
        over = {**over, "sampled": f"2026-01-{7 + index:02d}"}
        assay = add_ageing(seeded, code, **over)
        assert assay["health"] == health, code
    life = ok(seeded, "dacageing show AG-LIFE")["dac_ageing_assay"]
    assert life["remaining_cycles"] == 0
    assert life["life_used_bp"] == 10001


def test_ageing_gates(seeded: Runner) -> None:
    active_contactor(seeded)
    cases = [
        ({"capacity": "2001"}, "dac_capacity_above_fresh"),
        ({"sampled": "2025-12-31"}, "dac_ageing_before_contactor"),
        ({"contactor": "DAC-99"}, "dac_contactor_not_found"),
        ({"cycles": "-1"}, "dac_cycles_completed_out_of_range"),
        ({"fresh": "99"}, "dac_fresh_capacity_milli_mmol_g_out_of_range"),
        ({"capacity": "10001"}, "dac_capacity_milli_mmol_g_out_of_range"),
        ({"attrition": "10001"}, "dac_attrition_bp_out_of_range"),
        ({"oxidation": "-1"}, "dac_oxidation_bp_out_of_range"),
        ({"drop": "1001"}, "dac_pressure_drop_milli_bar_out_of_range"),
    ]
    for index, (over, code) in enumerate(cases):
        text = AGEING.format(**_ageing_fields(f"BAD-{index}", **over))
        assert err(seeded, text) == code, over
    add_ageing(seeded)
    duplicate = AGEING.format(**_ageing_fields("AG-02"))
    assert err(seeded, duplicate) == "dac_ageing_duplicate_day"


def test_ageing_verification_and_filters(seeded: Runner) -> None:
    active_contactor(seeded)
    add_ageing(seeded)
    same = "dacageing status AG-01 verified --on 2026-01-08"
    assert err(seeded, same) == "segregation_of_duties"
    early = "dacageing status AG-01 verified --on 2026-01-06"
    assert err(seeded, early, actor="qa.lead") == ("dac_ageing_verified_before_sampled")
    ok(seeded, same, actor="qa.lead")
    assert err(seeded, "dacageing status AG-01 void --on 2026-01-09") == ("bad_transition")
    add_ageing(seeded, "AG-02", sampled="2026-01-09", capacity="1400")
    healthy = ok(seeded, "dacageing list --health healthy")["dac_ageing_assays"]
    assert [row["code"] for row in healthy] == ["AG-01"]
    replace = ok(seeded, "dacageing list --health replace")["dac_ageing_assays"]
    assert [row["code"] for row in replace] == ["AG-02"]
    assert err(seeded, "dacageing show AG-99") == "dac_ageing_not_found"
    status, _, text = seeded("dacageing", "list", as_json=False)
    assert status == 0
    assert "AG-01" in text


def test_report_clean_plant(run: Runner) -> None:
    report = report_payload(run, "dac_contactor_report", "daccontactor report --as-of 2026-01-10")
    assert report["contactor_count"] == 0
    assert report["active_bp"] is None
    assert report["has_dac_concern"] is False
    status, _, text = run("daccontactor", "report", "--as-of", "2026-01-10", as_json=False)
    assert status == 0
    assert "0 DAC contactors" in text


def test_report_healthy_active_contactor(seeded: Runner) -> None:
    plant(seeded)
    report = report_payload(
        seeded, "dac_contactor_report", "daccontactor report --as-of 2026-01-10"
    )
    row = report["contactors"][0]
    assert row["concern"] is False
    assert row["concerns"] == []
    assert row["mean_recovery_bp"] == 9500
    assert row["specific_energy_milli_kwh_kg"] == 2000
    assert row["latest_purity_grade"] == "storage"
    assert row["latest_health"] == "healthy"
    assert report["verified_co2_kg"] == 950
    assert report["unverified_count"] == 0


def test_report_missing_and_unverified_evidence(seeded: Runner) -> None:
    active_contactor(seeded)
    report = report_payload(
        seeded,
        "dac_contactor_report",
        "daccontactor report --as-of 2026-01-10",
        expect=1,
    )
    concerns = report["contactors"][0]["concerns"]
    assert "no_regeneration" in concerns
    assert "no_purity_assay" in concerns
    assert "no_ageing_assay" in concerns
    add_regen(seeded, released="800000")
    add_purity(seeded, co2="9400", oxygen="100", nitrogen="450", moisture="50")
    report = report_payload(
        seeded,
        "dac_contactor_report",
        "daccontactor report --as-of 2026-01-10",
        expect=1,
    )
    row = report["contactors"][0]
    assert "regeneration_failed" in row["concerns"]
    assert "purity_failed" in row["concerns"]
    assert "unverified_record" in row["concerns"]
    assert report["failed_regeneration_count"] == 1
    assert report["failed_purity_count"] == 1
    assert report["unverified_count"] == 2


def test_report_stale_evidence_and_sorbent_watch(seeded: Runner) -> None:
    plant(seeded)
    report = report_payload(
        seeded,
        "dac_contactor_report",
        "daccontactor report --as-of 2026-05-01",
        expect=1,
    )
    row = report["contactors"][0]
    assert "regeneration_stale" in row["concerns"]
    assert "purity_stale" in row["concerns"]
    assert "ageing_stale" in row["concerns"]
    verified_ageing(
        seeded,
        "AG-02",
        sampled="2026-04-30",
        capacity="1600",
        cycles="5000",
        verified_on="2026-04-30",
    )
    report = report_payload(
        seeded,
        "dac_contactor_report",
        "daccontactor report --as-of 2026-05-01",
        expect=1,
    )
    row = report["contactors"][0]
    assert "sorbent_watch" in row["concerns"]
    assert row["latest_health"] == "watch"
    assert row["latest_retention_bp"] == 8000


def test_report_low_mean_recovery(seeded: Runner) -> None:
    active_contactor(seeded)
    for index in range(3):
        verified_regen(
            seeded,
            f"RG-0{index + 1}",
            regenerated=f"2026-01-0{5 + index}",
            released="800000",
            energy="1600000",
            verified_on=f"2026-01-0{6 + index}",
        )
    verified_purity(seeded)
    verified_ageing(seeded)
    report = report_payload(
        seeded,
        "dac_contactor_report",
        "daccontactor report --as-of 2026-01-10",
        expect=1,
    )
    row = report["contactors"][0]
    assert row["mean_recovery_bp"] == 8000
    assert "recovery_low" in row["concerns"]


def test_report_draft_suspended_and_filter(seeded: Runner) -> None:
    from tests.test_dac_ops import add_contactor

    add_contactor(seeded)
    report = report_payload(
        seeded, "dac_contactor_report", "daccontactor report --as-of 2026-01-10"
    )
    assert report["contactors"][0]["concern"] is False
    ok(seeded, "daccontactor status DAC-01 active --on 2026-01-02", actor="qa.lead")
    ok(seeded, "daccontactor status DAC-01 suspended --on 2026-01-03")
    report = report_payload(
        seeded, "dac_contactor_report", "daccontactor report --as-of 2026-01-10"
    )
    assert report["contactors"][0]["concern"] is False
    active_contactor(seeded, "DAC-02", kind="zeolite", temp="250000")
    amine = report_payload(
        seeded,
        "dac_contactor_report",
        "daccontactor report --sorbent-kind amine_silica --as-of 2026-01-10",
    )
    assert amine["contactor_count"] == 1
    assert amine["sorbent_kind"] == "amine_silica"
    zeolite = report_payload(
        seeded,
        "dac_contactor_report",
        "daccontactor report --sorbent-kind zeolite --as-of 2026-01-10",
        expect=1,
    )
    assert zeolite["contactor_count"] == 1
    assert "no_regeneration" in zeolite["contactors"][0]["concerns"]


def test_export_carries_dac_tables(seeded: Runner, tmp_path: Path) -> None:
    plant(seeded)
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    tables = document["tables"]
    expected = {
        "dac_contactors": ["DAC-01"],
        "dac_regenerations": ["RG-01"],
        "dac_purity_assays": ["PU-01"],
        "dac_ageing_assays": ["AG-01"],
    }
    for table, codes in expected.items():
        assert [row["code"] for row in tables[table]] == codes, table


def test_schema_and_cli_surface(run: Runner) -> None:
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert_cli_surface(
        {
            "daccontactor add",
            "daccontactor status",
            "dacregen add",
            "dacregen status",
            "dacpurity add",
            "dacpurity status",
            "dacageing add",
            "dacageing status",
        },
        {
            "daccontactor list",
            "daccontactor show",
            "daccontactor report",
            "dacregen list",
            "dacregen show",
            "dacpurity list",
            "dacpurity show",
            "dacageing list",
            "dacageing show",
        },
    )
