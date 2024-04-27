"""Retrofit buildings, audits, measures and packages."""

from __future__ import annotations

from tests.conftest import (
    Runner,
    err,
    err_status,
    ok,
    rb_active_building,
    rb_add_audit,
    rb_add_building,
    rb_add_measure,
    rb_add_package,
    rb_approved_measure,
    rb_approved_package,
    rb_verified_audit,
)


def test_building_lifecycle_and_derived_position(seeded: Runner) -> None:
    building = rb_active_building(seeded)
    assert building["opened_on"] == "2026-01-01"
    assert building["baseline_intensity_wh_per_m2"] == 200_000
    assert building["verified_audits"] == 0
    assert err(seeded, "rbbuilding status BLD-01 draft") == "bad_transition"
    status, code = err_status(
        seeded,
        "rbbuilding add BLD-02 --site SITE-99 --name X --kind office"
        " --floor-area-m2 100 --year-built 2000 --baseline-energy-kwh 1000"
        " --baseline-year 2025 --heating-fuel gas",
    )
    assert (status, code) == (1, "site_not_found")
    # Baseline year before construction is refused, never clamped.
    assert (
        err(
            seeded,
            "rbbuilding add BLD-02 --site SITE-01 --name X --kind office"
            " --floor-area-m2 100 --year-built 2020 --baseline-energy-kwh 1000"
            " --baseline-year 2019 --heating-fuel gas",
        )
        == "baseline_before_built"
    )
    listed = ok(seeded, "rbbuilding list --site SITE-01 --status active")
    assert listed["count"] == 1
    ok(seeded, "rbbuilding status BLD-01 suspended")
    ok(seeded, "rbbuilding status BLD-01 active")
    retired = ok(seeded, "rbbuilding status BLD-01 retired")["retrofit_building"]
    assert retired["status"] == "retired"
    assert (
        err(
            seeded,
            "rbaudit add AUD-99 --building BLD-01 --audit-level detailed"
            " --auditor X --audited-on 2026-01-10 --baseline-kwh 1000"
            " --recommended-saving-percent 10 --cost-usd 100",
        )
        == "building_retired"
    )


def test_audit_verification_is_second_person(seeded: Runner) -> None:
    rb_active_building(seeded)
    audit = rb_add_audit(seeded)
    assert audit["recommended_saving_wh"] == 114_000_000
    assert audit["baseline_vs_building_bp"] == -500
    # Recorder cannot verify their own audit.
    assert err(seeded, "rbaudit status AUD-01 verified --on 2026-01-12") == (
        "segregation_of_duties"
    )
    # Verification cannot predate the audit.
    assert (
        err(seeded, "rbaudit status AUD-01 verified --on 2026-01-09", actor="qa.lead")
        == "verified_before_audited"
    )
    verified = ok(seeded, "rbaudit status AUD-01 verified --on 2026-01-12", actor="qa.lead")[
        "retrofit_audit"
    ]
    assert verified["verified_by"] == "qa.lead"
    building = ok(seeded, "rbbuilding show BLD-01")["retrofit_building"]
    assert building["verified_audits"] == 1
    assert err(seeded, "rbaudit status AUD-01 void") == "bad_transition"


def test_measure_rules(seeded: Runner) -> None:
    rb_active_building(seeded)
    # Unverified audit cannot anchor a measure.
    rb_add_audit(seeded)
    assert err_status(
        seeded,
        "rbmeasure add MEA-01 --building BLD-01 --audit AUD-01"
        " --kind insulation --name Walls --est-cost-usd 40000"
        " --est-annual-saving-kwh 80000 --lifetime-years 30",
    ) == (1, "audit_not_verified")
    ok(seeded, "rbaudit status AUD-01 verified --on 2026-01-12", actor="qa.lead")
    # Saving beyond the building baseline is refused whole.
    assert (
        err(
            seeded,
            "rbmeasure add MEA-01 --building BLD-01 --kind insulation"
            " --name Walls --est-cost-usd 40000"
            " --est-annual-saving-kwh 400001 --lifetime-years 30",
        )
        == "saving_exceeds_baseline"
    )
    measure = rb_approved_measure(seeded)
    assert measure["saving_bp_of_baseline"] == 2000
    assert measure["lifetime_saving_wh"] == 2_400_000_000
    assert measure["cost_cents_per_annual_kwh"] == 50
    # Installed is earned through an installation, never declared.
    assert err(seeded, "rbmeasure status MEA-01 installed") == ("measure_install_via_installation")
    # A second measure can be rejected second-person and stays terminal.
    rb_add_measure(seeded, "MEA-02", **{"--kind": "glazing", "--name": "Windows"})
    assert err(seeded, "rbmeasure status MEA-02 approved") == "segregation_of_duties"
    rejected = ok(seeded, "rbmeasure status MEA-02 rejected --on 2026-01-16", actor="qa.lead")[
        "retrofit_measure"
    ]
    assert rejected["decided_by"] == "qa.lead"
    assert err(seeded, "rbmeasure status MEA-02 approved", actor="qa.lead") == ("bad_transition")


def test_package_budget_target_and_bundling(seeded: Runner) -> None:
    rb_active_building(seeded)
    rb_verified_audit(seeded)
    rb_approved_measure(seeded)
    package = rb_add_package(seeded)
    assert package["measures"] == 0 and package["meets_target"] is False
    # Empty package cannot be approved.
    assert err(seeded, "rbpackage status PKG-01 approved", actor="qa.lead") == "package_empty"
    ok(seeded, "rbpackage measure-add PKG-01 --measure MEA-01 --sequence 1")
    assert (
        err(seeded, "rbpackage measure-add PKG-01 --measure MEA-01 --sequence 2")
        == "package_measure_duplicate"
    )
    shown = ok(seeded, "rbpackage show PKG-01")["retrofit_package"]
    assert shown["est_cost_cents"] == 4_000_000
    assert shown["est_saving_bp"] == 2000 and shown["meets_target"] is True
    assert shown["budget_headroom_cents"] == 2_000_000
    assert shown["measure_lines"][0]["measure"] == "MEA-01"
    # Drafter cannot approve their own package.
    assert err(seeded, "rbpackage status PKG-01 approved") == "segregation_of_duties"
    approved = ok(seeded, "rbpackage status PKG-01 approved --on 2026-01-20", actor="qa.lead")[
        "retrofit_package"
    ]
    assert approved["approved_by"] == "qa.lead"
    # Bundling closes at approval; building cannot retire under it.
    assert err(seeded, "rbpackage measure-remove PKG-01 --measure MEA-01") == "package_not_draft"
    assert err(seeded, "rbbuilding status BLD-01 retired") == "building_packages_open"
    # Completion only through a verified installation.
    ok(seeded, "rbpackage status PKG-01 in_progress")
    assert err(seeded, "rbpackage status PKG-01 completed") == ("package_complete_via_installation")


def test_package_over_budget_and_below_target(seeded: Runner) -> None:
    rb_active_building(seeded)
    rb_verified_audit(seeded)
    rb_approved_measure(seeded)
    rb_add_package(seeded, "PKG-TIGHT", **{"--budget-usd": "30000"})
    ok(seeded, "rbpackage measure-add PKG-TIGHT --measure MEA-01 --sequence 1")
    assert (
        err(seeded, "rbpackage status PKG-TIGHT approved", actor="qa.lead") == "package_over_budget"
    )
    rb_add_package(seeded, "PKG-DEEP", **{"--target-saving-percent": "25"})
    ok(seeded, "rbpackage measure-add PKG-DEEP --measure MEA-01 --sequence 1")
    assert (
        err(seeded, "rbpackage status PKG-DEEP approved", actor="qa.lead") == "package_below_target"
    )
    # Proposed (unapproved) measures cannot be bundled.
    rb_add_measure(seeded, "MEA-02", **{"--kind": "controls", "--name": "BMS"})
    rb_add_package(seeded, "PKG-NEW")
    assert (
        err(seeded, "rbpackage measure-add PKG-NEW --measure MEA-02 --sequence 1")
        == "measure_not_approved"
    )
    # Measure of another building cannot be bundled.
    rb_add_building(seeded, "BLD-02", **{"--name": "Depot"})
    rb_add_package(seeded, "PKG-OTHER", **{"--building": "BLD-02"})
    assert (
        err(seeded, "rbpackage measure-add PKG-OTHER --measure MEA-01 --sequence 1")
        == "measure_building_mismatch"
    )


def test_approved_package_factory_position(seeded: Runner) -> None:
    package = rb_approved_package(seeded)
    assert package["status"] == "approved" and package["measures"] == 1
    building = ok(seeded, "rbbuilding show BLD-01")["retrofit_building"]
    assert building["approved_measures"] == 1
    assert building["committed_saving_wh"] == 80_000_000
    assert building["committed_saving_bp"] == 2000
    assert building["open_packages"] == 1
