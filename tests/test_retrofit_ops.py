"""Retrofit installations, M&V, incentives, EPC, comfort, reports."""

from __future__ import annotations

import json
from pathlib import Path

from solvara.schema import SCHEMA_VERSION
from solvara.tables import TABLE_ORDER
from tests.conftest import (
    Runner,
    assert_cli_surface,
    err,
    ok,
    rb_active_building,
    rb_add_contractor,
    rb_approved_package,
    rb_completed_package,
    report_payload,
)

_RB_TABLES = {
    "retrofit_buildings",
    "retrofit_audits",
    "retrofit_measures",
    "retrofit_packages",
    "retrofit_package_measures",
    "retrofit_installations",
    "retrofit_mv_records",
    "retrofit_incentives",
    "retrofit_epc_contracts",
    "retrofit_complaints",
}


def _install(run: Runner, code: str = "INS-01") -> dict:  # type: ignore[type-arg]
    return ok(
        run,
        f"rbinstall add {code} --package PKG-01 --contractor CON-01"
        " --starts-on 2026-02-01 --ends-on 2026-03-01",
    )["retrofit_installation"]


def test_installation_delivery_completes_package(seeded: Runner) -> None:
    rb_approved_package(seeded)
    rb_add_contractor(seeded)
    install = _install(seeded)
    assert install["measures_total"] == 1 and install["progress_bp"] == 0
    # One live installation per package.
    assert (
        err(
            seeded,
            "rbinstall add INS-02 --package PKG-01 --contractor CON-01"
            " --starts-on 2026-02-01 --ends-on 2026-03-01",
        )
        == "installation_already_live"
    )
    # Progress needs work in progress, bounded by the bundle.
    assert err(seeded, "rbinstall progress INS-01 --measures-completed 1") == (
        "installation_not_in_progress"
    )
    ok(seeded, "rbinstall status INS-01 in_progress")
    package = ok(seeded, "rbpackage show PKG-01")["retrofit_package"]
    assert package["status"] == "in_progress"
    assert err(seeded, "rbinstall progress INS-01 --measures-completed 2") == (
        "progress_exceeds_package"
    )
    # Completion needs every measure and the actual cost.
    assert (
        err(seeded, "rbinstall status INS-01 completed --actual-cost-usd 42000")
        == "installation_incomplete"
    )
    ok(seeded, "rbinstall progress INS-01 --measures-completed 1")
    assert err(seeded, "rbinstall status INS-01 completed") == "actual_cost_required"
    done = ok(
        seeded,
        "rbinstall status INS-01 completed --on 2026-02-20 --actual-cost-usd 42000",
    )["retrofit_installation"]
    assert done["cost_variance_cents"] == 200_000 and done["over_estimate"] is True
    # Recorder cannot verify; verification completes package + measures.
    assert err(seeded, "rbinstall status INS-01 verified --on 2026-02-25") == (
        "segregation_of_duties"
    )
    ok(seeded, "rbinstall status INS-01 verified --on 2026-02-25", actor="qa.lead")
    package = ok(seeded, "rbpackage show PKG-01")["retrofit_package"]
    assert package["status"] == "completed" and package["completed_on"] == "2026-02-25"
    measure = ok(seeded, "rbmeasure show MEA-01")["retrofit_measure"]
    assert measure["status"] == "installed"
    building = ok(seeded, "rbbuilding show BLD-01")["retrofit_building"]
    assert building["installed_measures"] == 1
    assert building["invested_cents"] == 4_200_000


def test_installation_contractor_guards(seeded: Runner) -> None:
    rb_approved_package(seeded)
    rb_add_contractor(seeded, "CON-OLD", **{"--insurance-expiry-on": "2026-01-31"})
    assert (
        err(
            seeded,
            "rbinstall add INS-01 --package PKG-01 --contractor CON-OLD"
            " --starts-on 2026-02-01 --ends-on 2026-03-01",
        )
        == "contractor_insurance_expired"
    )
    rb_add_contractor(seeded)
    ok(seeded, "contractor status CON-01 suspended")
    assert (
        err(
            seeded,
            "rbinstall add INS-01 --package PKG-01 --contractor CON-01"
            " --starts-on 2026-02-01 --ends-on 2026-03-01",
        )
        == "contractor_not_active"
    )
    ok(seeded, "contractor status CON-01 active")
    _install(seeded)
    ok(seeded, "rbinstall status INS-01 in_progress")
    # Cancelling returns the package to approved for a fresh attempt.
    ok(seeded, "rbinstall status INS-01 cancelled")
    package = ok(seeded, "rbpackage show PKG-01")["retrofit_package"]
    assert package["status"] == "approved"
    _install(seeded, "INS-02")


def _mv(run: Runner, code: str = "MV-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "--building": "BLD-01",
        "--package": "PKG-01",
        "--method": "ipmvp_option_c",
        "--period-start": "2026-03-01",
        "--period-end": "2027-03-01",
        "--baseline-kwh": "400000",
        "--actual-kwh": "330000",
    }
    fields.update(over)
    argv = ["rbmv", "add", code]
    for flag, value in fields.items():
        if value:
            argv += [flag, value]
    status, payload, _ = run(*argv)
    assert status == 0, payload
    return payload["retrofit_mv_record"]  # type: ignore[index,return-value]


def test_mv_derived_saving_and_realisation(seeded: Runner) -> None:
    rb_completed_package(seeded)
    record = _mv(seeded)
    assert record["saving_wh"] == 70_000_000
    assert record["saving_bp"] == 1750
    assert record["period_days"] == 365
    assert record["expected_saving_wh"] == 80_000_000
    assert record["realisation_bp"] == 8750
    assert record["negative_saving"] is False
    assert err(seeded, "rbmv status MV-01 verified --on 2027-03-05") == ("segregation_of_duties")
    assert (
        err(seeded, "rbmv status MV-01 verified --on 2027-02-01", actor="qa.lead")
        == "verified_before_period_end"
    )
    ok(seeded, "rbmv status MV-01 verified --on 2027-03-05", actor="qa.lead")
    building = ok(seeded, "rbbuilding show BLD-01")["retrofit_building"]
    assert building["verified_saving_wh"] == 70_000_000
    assert building["verified_saving_bp"] == 1750
    report = report_payload(seeded, "retrofit_savings_report", "rbmv report")
    assert report["saving_wh"] == 70_000_000 and report["realisation_bp"] == 8750
    assert report["has_savings_concern"] is False
    # Negative saving stays negative and exits 1 in the report.
    _mv(
        seeded,
        "MV-02",
        **{
            "--period-start": "2027-03-01",
            "--period-end": "2028-03-01",
            "--actual-kwh": "410000",
        },
    )
    ok(seeded, "rbmv status MV-02 verified --on 2028-03-05", actor="qa.lead")
    shown = ok(seeded, "rbmv show MV-02")["retrofit_mv_record"]
    assert shown["saving_wh"] == -10_000_000 and shown["negative_saving"] is True
    report = report_payload(seeded, "retrofit_savings_report", "rbmv report", expect=1)
    assert report["negative_records"] == ["MV-02"]


def test_incentive_caps(seeded: Runner) -> None:
    rb_completed_package(seeded)
    incentive = ok(
        seeded,
        "rbincentive add INC-01 --building BLD-01 --package PKG-01"
        " --programme GreenGrant --kind grant --applied-usd 20000"
        " --applied-on 2026-01-25",
    )["retrofit_incentive"]
    assert incentive["is_open"] is True
    assert (
        err(
            seeded,
            "rbincentive status INC-01 approved --approved-usd 21000",
            actor="qa.lead",
        )
        == "approved_exceeds_applied"
    )
    ok(
        seeded,
        "rbincentive status INC-01 approved --on 2026-02-01 --approved-usd 15000",
        actor="qa.lead",
    )
    assert err(seeded, "rbincentive status INC-01 paid --paid-usd 16000") == "paid_exceeds_approved"
    paid = ok(seeded, "rbincentive status INC-01 paid --on 2026-03-01 --paid-usd 15000")[
        "retrofit_incentive"
    ]
    assert paid["funding_bp_of_applied"] == 7500
    building = ok(seeded, "rbbuilding show BLD-01")["retrofit_building"]
    assert building["incentives_paid_cents"] == 1_500_000
    assert building["net_invested_cents"] == 4_200_000 - 1_500_000


def test_epc_guarantee_and_overlap(seeded: Runner) -> None:
    rb_completed_package(seeded)
    _mv(seeded)
    ok(seeded, "rbmv status MV-01 verified --on 2027-03-05", actor="qa.lead")
    epc = ok(
        seeded,
        "rbepc add EPC-01 --building BLD-01 --contractor CON-01"
        " --guaranteed-annual-saving-kwh 60000 --annual-fee-usd 8000"
        " --starts-on 2026-03-01 --ends-on 2031-03-01",
    )["retrofit_epc_contract"]
    assert epc["guaranteed_bp_of_baseline"] == 1500
    assert epc["verified_saving_wh"] == 70_000_000
    ok(seeded, "rbepc status EPC-01 active")
    ok(
        seeded,
        "rbepc add EPC-02 --building BLD-01 --contractor CON-01"
        " --guaranteed-annual-saving-kwh 50000 --annual-fee-usd 7000"
        " --starts-on 2027-01-01 --ends-on 2032-01-01",
    )
    assert err(seeded, "rbepc status EPC-02 active") == "epc_overlap"
    # One year in: 60 MWh guaranteed to date, 70 MWh verified.
    report = report_payload(seeded, "retrofit_epc_report", "rbepc report --as-of 2027-03-01")
    assert report["guaranteed_to_date_wh"] == 60_000_000
    assert report["verified_saving_wh"] == 70_000_000
    assert report["has_epc_concern"] is False
    # Two years in with no further M&V the guarantee runs behind.
    report = report_payload(
        seeded, "retrofit_epc_report", "rbepc report --as-of 2028-03-01", expect=1
    )
    assert report["shortfall_contracts"] == ["EPC-01"]
    # Guarantee beyond baseline refused.
    assert (
        err(
            seeded,
            "rbepc add EPC-03 --building BLD-01 --contractor CON-01"
            " --guaranteed-annual-saving-kwh 400001 --annual-fee-usd 1"
            " --starts-on 2031-03-01 --ends-on 2036-03-01",
        )
        == "guarantee_exceeds_baseline"
    )


def test_comfort_complaints_and_report(seeded: Runner) -> None:
    rb_active_building(seeded)
    complaint = ok(
        seeded,
        "rbcomfort add CMP-01 --building BLD-01 --category too_cold"
        " --severity high --reported-on 2026-02-01 --description ColdDesks",
    )["retrofit_complaint"]
    assert complaint["is_open"] is True and complaint["is_severe"] is True
    report = report_payload(
        seeded,
        "retrofit_comfort_report",
        "rbcomfort report --as-of 2026-03-15",
        expect=1,
    )
    assert report["stale_complaints"] == ["CMP-01"]
    assert report["by_category"][0]["category"] == "too_cold"
    ok(seeded, "rbcomfort status CMP-01 investigating")
    assert (
        err(seeded, "rbcomfort status CMP-01 resolved --on 2026-03-16", actor="qa.lead")
        == "resolution_required"
    )
    resolved = ok(
        seeded,
        "rbcomfort status CMP-01 resolved --on 2026-03-16" " --resolution BalancedHeating",
        actor="qa.lead",
    )["retrofit_complaint"]
    assert resolved["resolution_days"] == 43
    ok(seeded, "rbcomfort status CMP-01 closed")
    report = report_payload(
        seeded, "retrofit_comfort_report", "rbcomfort report --as-of 2026-03-20"
    )
    assert report["open_count"] == 0 and report["mean_resolution_days"] == 43


def test_portfolio_report_concerns(seeded: Runner) -> None:
    rb_active_building(seeded)
    # Active but unaudited building is bad news.
    report = report_payload(
        seeded,
        "retrofit_portfolio_report",
        "rbbuilding report --as-of 2026-02-01",
        expect=1,
    )
    assert report["unaudited_active_buildings"] == ["BLD-01"]
    assert report["baseline_energy_wh"] == 400_000_000


def test_surface_schema_and_export(seeded: Runner, tmp_path: Path) -> None:
    assert SCHEMA_VERSION == 65
    assert SCHEMA_VERSION == 65
    assert SCHEMA_VERSION == 65
    assert SCHEMA_VERSION == 65
    assert set(TABLE_ORDER) >= _RB_TABLES
    ordered = [name for name in TABLE_ORDER if name in _RB_TABLES]
    assert ordered.index("retrofit_buildings") < ordered.index("retrofit_audits")
    assert ordered.index("retrofit_packages") < ordered.index("retrofit_package_measures")
    assert ordered.index("retrofit_packages") < ordered.index("retrofit_installations")
    mutating = {
        "rbbuilding add",
        "rbbuilding status",
        "rbaudit add",
        "rbaudit status",
        "rbmeasure add",
        "rbmeasure status",
        "rbpackage add",
        "rbpackage status",
        "rbpackage measure-add",
        "rbpackage measure-remove",
        "rbinstall add",
        "rbinstall status",
        "rbinstall progress",
        "rbmv add",
        "rbmv status",
        "rbincentive add",
        "rbincentive status",
        "rbepc add",
        "rbepc status",
        "rbcomfort add",
        "rbcomfort status",
    }
    reads = {
        "rbbuilding list",
        "rbbuilding show",
        "rbbuilding report",
        "rbaudit list",
        "rbaudit show",
        "rbmeasure list",
        "rbmeasure show",
        "rbpackage list",
        "rbpackage show",
        "rbinstall list",
        "rbinstall show",
        "rbmv list",
        "rbmv show",
        "rbmv report",
        "rbincentive list",
        "rbincentive show",
        "rbepc list",
        "rbepc show",
        "rbepc report",
        "rbcomfort list",
        "rbcomfort show",
        "rbcomfort report",
    }
    assert_cli_surface(mutating, reads)
    rb_completed_package(seeded)
    export_path = tmp_path / "export.json"
    status, _, _ = seeded("export", str(export_path))
    assert status == 0
    exported = json.loads(export_path.read_text())
    assert exported["tables"]["retrofit_buildings"][0]["code"] == "BLD-01"
    assert exported["tables"]["retrofit_package_measures"][0]["sequence"] == 1
