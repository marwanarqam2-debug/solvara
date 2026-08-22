"""SAF quality assays and the synthesis train report.

Assay grade and blend eligibility are re-derived from the
stored-fuel specification against the producing train's route
cap; the report exits 1 on failed or stale batch or assay
evidence, unverified records, low mean yield or an off-spec
latest assay, and only for active trains.
"""

from __future__ import annotations

import json
from pathlib import Path

from solvara.schema import SCHEMA_VERSION
from tests.conftest import Runner, assert_cli_surface, err, err_status, ok, report_payload
from tests.test_saf_ops import SPEC, active_train, add_batch, add_train, plant

ASSAY = "safassay add {code} --batch {batch} --sampled-on {sampled}" + SPEC


def _assay_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "batch": "BAT-01",
        "sampled": "2026-01-06",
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


def add_assay(run: Runner, code: str = "ASY-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, ASSAY.format(**_assay_fields(code, **over)))["saf_assay"]


def verified_assay(run: Runner, code: str = "ASY-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_assay(run, code, **over)
    return ok(
        run,
        f"safassay status {code} verified --on {over.get('verified_on', '2026-01-07')}",
        actor="qa.lead",
    )["saf_assay"]


def healthy_plant(run: Runner) -> None:
    plant(run)
    add_batch(run)
    ok(run, "safbatch status BAT-01 verified --on 2026-01-06", actor="qa.lead")
    verified_assay(run)


def test_assay_derived_grade_blend_and_drift(seeded: Runner) -> None:
    plant(seeded)
    add_batch(seeded)
    assay = add_assay(seeded)
    assert assay["status"] == "recorded"
    assert assay["batch"] == "BAT-01"
    assert assay["train"] == "SAF-T1"
    assert assay["batch_grade"] == "certified"
    assert assay["grade"] == "certified"
    assert assay["blend_bp"] == 5000
    assert assay["grade_drift"] == 0
    assert assay["result"] == "pass"
    assert assay["blend_eligible"] is True


def test_assay_grades_down_on_stored_fuel_evidence(seeded: Runner) -> None:
    plant(seeded)
    add_batch(seeded)
    # Water picked up in storage: blend-only, drift one step.
    assay = add_assay(seeded, water="400")
    assert assay["grade"] == "blend_only"
    assert assay["blend_bp"] == 3000
    assert assay["grade_drift"] == 1
    assert assay["result"] == "pass"


def test_assay_off_spec_fails_with_zero_blend(seeded: Runner) -> None:
    plant(seeded)
    add_batch(seeded)
    assay = add_assay(seeded, sulphur="90000")
    assert assay["grade"] == "off_spec"
    assert assay["blend_bp"] == 0
    assert assay["blend_eligible"] is False
    assert assay["grade_drift"] == 2
    assert assay["result"] == "fail"
    assert assay["passed"] is False


def test_assay_one_live_per_batch_and_void_reuse(seeded: Runner) -> None:
    plant(seeded)
    add_batch(seeded)
    add_assay(seeded)
    status, code = err_status(seeded, ASSAY.format(**_assay_fields("ASY-02")))
    assert (status, code) == (1, "saf_assay_duplicate_batch")
    ok(seeded, "safassay status ASY-01 void --on 2026-01-07")
    again = add_assay(seeded, "ASY-02", sampled="2026-01-08")
    assert again["batch"] == "BAT-01"


def test_assay_date_and_void_batch_gates(seeded: Runner) -> None:
    plant(seeded)
    add_batch(seeded)
    assert (
        err(seeded, ASSAY.format(**_assay_fields("ASY-X1", sampled="2026-01-04")))
        == "saf_assay_before_batch"
    )
    ok(seeded, "safbatch status BAT-01 void --on 2026-01-06")
    status, code = err_status(seeded, ASSAY.format(**_assay_fields("ASY-X2")))
    assert (status, code) == (1, "saf_assay_batch_void")


def test_assay_verification_is_second_person(seeded: Runner) -> None:
    plant(seeded)
    add_batch(seeded)
    add_assay(seeded)
    assert err_status(seeded, "safassay status ASY-01 verified --on 2026-01-07")[0] == 1
    assert (
        err(seeded, "safassay status ASY-01 verified --on 2026-01-05", actor="qa.lead")
        == "saf_assay_verified_before_sampled"
    )
    assay = ok(seeded, "safassay status ASY-01 verified --on 2026-01-07", actor="qa.lead")[
        "saf_assay"
    ]
    assert assay["verified_by"] == "qa.lead"
    train = ok(seeded, "saftrain show SAF-T1")["saf_train"]
    assert train["assays"] == 1
    assert train["unverified_assays"] == 0


def test_assay_lists_filter(seeded: Runner) -> None:
    plant(seeded)
    add_batch(seeded)
    verified_assay(seeded)
    listed = ok(seeded, "safassay list --batch BAT-01 --grade certified")["saf_assays"]
    assert [row["code"] for row in listed] == ["ASY-01"]
    by_train = ok(seeded, "safassay list --train SAF-T1 --result pass")["saf_assays"]
    assert [row["code"] for row in by_train] == ["ASY-01"]
    empty = ok(seeded, "safassay list --grade off_spec")["saf_assays"]
    assert empty == []


def test_report_healthy_plant_exits_zero(seeded: Runner) -> None:
    healthy_plant(seeded)
    report = report_payload(seeded, "saf_train_report", "saftrain report --as-of 2026-01-10")
    assert report["train_count"] == 1
    assert report["active_count"] == 1
    assert report["active_bp"] == 10000
    assert report["concern_count"] == 0
    assert report["has_saf_concern"] is False
    assert report["batch_count"] == 1
    assert report["verified_output_kg"] == 6000
    assert report["unverified_count"] == 0
    row = report["trains"][0]
    assert row["train"] == "SAF-T1"
    assert row["mean_yield_bp"] == 6000
    assert row["specific_energy_milli_kwh_kg"] == 2000
    assert row["latest_grade"] == "certified"
    assert row["latest_blend_bp"] == 5000
    assert row["batch_age_days"] == 5
    assert row["assay_age_days"] == 4
    assert row["concern"] is False
    assert row["concerns"] == []


def test_report_unverified_records_exit_one(seeded: Runner) -> None:
    plant(seeded)
    add_batch(seeded)
    add_assay(seeded)
    report = report_payload(
        seeded, "saf_train_report", "saftrain report --as-of 2026-01-10", expect=1
    )
    assert report["has_saf_concern"] is True
    assert report["unverified_count"] == 2
    assert "unverified_record" in report["trains"][0]["concerns"]


def test_report_failed_batch_and_assay_exit_one(seeded: Runner) -> None:
    plant(seeded)
    add_batch(seeded, freeze="-30000")
    ok(seeded, "safbatch status BAT-01 verified --on 2026-01-06", actor="qa.lead")
    verified_assay(seeded, freeze="-30000")
    report = report_payload(
        seeded, "saf_train_report", "saftrain report --as-of 2026-01-10", expect=1
    )
    concerns = report["trains"][0]["concerns"]
    assert "batch_failed" in concerns
    assert "assay_failed" in concerns
    assert "latest_assay_off_spec" in concerns
    assert report["failed_batch_count"] == 1
    assert report["failed_assay_count"] == 1


def test_report_missing_evidence_exit_one(seeded: Runner) -> None:
    active_train(seeded)
    report = report_payload(
        seeded, "saf_train_report", "saftrain report --as-of 2026-01-10", expect=1
    )
    concerns = report["trains"][0]["concerns"]
    assert "no_batch" in concerns
    assert "no_assay" in concerns
    assert report["trains"][0]["latest_grade"] is None
    assert report["trains"][0]["mean_yield_bp"] is None


def test_report_stale_evidence_exit_one(seeded: Runner) -> None:
    healthy_plant(seeded)
    report = report_payload(
        seeded, "saf_train_report", "saftrain report --as-of 2026-03-01", expect=1
    )
    concerns = report["trains"][0]["concerns"]
    assert "batch_stale" in concerns
    assert "assay_stale" in concerns


def test_report_low_mean_yield_exit_one(seeded: Runner) -> None:
    plant(seeded)
    for index in range(3):
        code = f"BAT-0{index + 1}"
        add_batch(
            seeded,
            code,
            produced=f"2026-01-0{5 + index}",
            output_kg="3000000",
        )
        ok(seeded, f"safbatch status {code} verified --on 2026-01-08", actor="qa.lead")
    verified_assay(seeded, batch="BAT-03", sampled="2026-01-08", verified_on="2026-01-09")
    report = report_payload(
        seeded, "saf_train_report", "saftrain report --as-of 2026-01-10", expect=1
    )
    assert "yield_low" in report["trains"][0]["concerns"]
    assert report["trains"][0]["mean_yield_bp"] == 3000


def test_report_draft_and_suspended_trains_have_no_concerns(seeded: Runner) -> None:
    add_train(seeded, "SAF-D1")
    active_train(seeded, "SAF-S1")
    ok(seeded, "saftrain status SAF-S1 suspended --on 2026-01-03")
    report = report_payload(seeded, "saf_train_report", "saftrain report --as-of 2026-03-01")
    assert report["train_count"] == 2
    assert report["active_count"] == 0
    assert report["concern_count"] == 0
    assert all(row["concerns"] == [] for row in report["trains"])


def test_report_route_filter(seeded: Runner) -> None:
    healthy_plant(seeded)
    active_train(seeded, "SAF-M1", route="methanol_to_jet", catalyst="zeolite", temp="440000")
    ft = report_payload(
        seeded,
        "saf_train_report",
        "saftrain report --route fischer_tropsch --as-of 2026-01-10",
    )
    assert [row["train"] for row in ft["trains"]] == ["SAF-T1"]
    mtj = report_payload(
        seeded,
        "saf_train_report",
        "saftrain report --route methanol_to_jet --as-of 2026-01-10",
        expect=1,
    )
    assert [row["train"] for row in mtj["trains"]] == ["SAF-M1"]
    assert err_status(seeded, "saftrain report --route steam_reforming")[0] == 2


def test_report_text_and_schema_surface(seeded: Runner, tmp_path: Path) -> None:
    healthy_plant(seeded)
    status, payload, text = seeded("saftrain", "report", "--as-of", "2026-01-10", as_json=False)
    assert status == 0
    assert "SAF trains" in text
    status, payload, _ = seeded("status")
    assert status == 0
    assert payload["schema_version"] == SCHEMA_VERSION == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    exported = tmp_path / "export.json"
    status, _, _ = seeded("export", str(exported))
    assert status == 0
    document = json.loads(exported.read_text())
    assert document["schema_version"] == 104
    assert "saf_trains" in document["tables"]
    assert "saf_batches" in document["tables"]


def test_saf_cli_surface_is_classified_and_documented() -> None:
    assert_cli_surface(
        {
            "saftrain add",
            "saftrain status",
            "saflot add",
            "saflot status",
            "safbatch add",
            "safbatch status",
            "safassay add",
            "safassay status",
        },
        {
            "saftrain list",
            "saftrain show",
            "saftrain report",
            "saflot list",
            "saflot show",
            "safbatch list",
            "safbatch show",
            "safassay list",
            "safassay show",
        },
    )
