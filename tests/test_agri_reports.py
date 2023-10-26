"""Agrivoltaics: grazing rotations, revenue share, compliance reports."""

from __future__ import annotations

import json
from pathlib import Path

from solvara.schema import SCHEMA_VERSION
from solvara.tables import TABLE_ORDER
from tests.conftest import Runner, entity_factory, err, err_status, ok, report_payload
from tests.test_agrivoltaics import active_plot, add_cycle, add_light, add_plot, add_soil

add_rotation = entity_factory(
    ("grazerot", "add"),
    {
        "--plot": "PLOT-01",
        "--paddock": "North",
        "--livestock-type": "sheep",
        "--head-count": "40",
        "--starts-on": "2026-09-01",
        "--ends-on": "2026-10-01",
    },
    "grazing_rotation",
    "ROT-01",
)
add_share = entity_factory(
    ("revshare", "add"),
    {
        "--plot": "PLOT-01",
        "--period-start": "2026-01-01",
        "--period-end": "2026-07-01",
        "--gross-revenue": "10000",
        "--crop-revenue": "2000",
    },
    "revenue_share",
    "REV-01",
)

_AGRI_TABLES = {
    "dual_use_plots",
    "crop_cycles",
    "light_schedules",
    "soil_records",
    "grazing_rotations",
    "revenue_shares",
}


def full_agri_fixture(seeded: Runner) -> None:
    """One compliant mixed plot with every agrivoltaic register filled."""
    active_plot(seeded)
    add_cycle(seeded)
    ok(seeded, "cropcycle status CYC-01 sown")
    ok(seeded, "cropcycle status CYC-01 growing")
    ok(
        seeded,
        "cropcycle status CYC-01 harvested --on 2026-08-05 --actual-yield-t-ha 7.2",
        actor="agri.lead",
    )
    add_light(seeded)
    ok(seeded, "lightsched status LS-01 active --on 2026-03-02", actor="agri.lead")
    add_soil(seeded)
    ok(seeded, "soilrec status SOIL-01 verified --on 2026-05-02", actor="agri.lead")
    add_rotation(seeded)
    ok(seeded, "grazerot status ROT-01 active")
    add_share(seeded)
    ok(seeded, "revshare status REV-01 confirmed --on 2026-07-05", actor="finance.lead")
    ok(seeded, "revshare status REV-01 settled --on 2026-07-10", actor="treasurer")


def test_grazing_rotation_density_cap_and_overlap(seeded: Runner) -> None:
    active_plot(seeded)
    rotation = add_rotation(seeded)
    assert rotation["stocking_milli_head_ha"] == 5000
    assert rotation["within_cap"] is True and rotation["head_days"] == 1200
    # Over the sheep cap (12 head/ha on 8 ha) is refused, not clamped.
    status, code = err_status(
        seeded,
        "grazerot add ROT-02 --plot PLOT-01 --paddock South"
        " --livestock-type sheep --head-count 200"
        " --starts-on 2026-11-01 --ends-on 2026-12-01",
    )
    assert (status, code) == (2, "stocking_over_cap")
    # Cattle cap is tighter: 40 head on 8 ha is 5/ha, over the 2.5 cap.
    assert (
        err(
            seeded,
            "grazerot add ROT-02 --plot PLOT-01 --paddock South"
            " --livestock-type cattle --head-count 40"
            " --starts-on 2026-11-01 --ends-on 2026-12-01",
        )
        == "stocking_over_cap"
    )
    ok(seeded, "grazerot status ROT-01 active")
    # Overlapping live rotation refused; a later one is fine.
    status, code = err_status(
        seeded,
        "grazerot add ROT-02 --plot PLOT-01 --paddock South"
        " --livestock-type sheep --head-count 10"
        " --starts-on 2026-09-15 --ends-on 2026-10-15",
    )
    assert (status, code) == (1, "rotation_overlap")
    add_rotation(seeded, "ROT-02", **{"--starts-on": "2026-10-01", "--ends-on": "2026-11-01"})
    completed = ok(seeded, "grazerot status ROT-01 completed --on 2026-10-01")
    assert completed["grazing_rotation"]["completed_by"] == "ops.lead"
    assert ok(seeded, "grazerot list --status planned")["count"] == 1


def test_grazing_on_crop_only_plot_refused(seeded: Runner) -> None:
    from tests.test_agrivoltaics import add_parcel

    add_parcel(seeded)
    add_plot(seeded, **{"--kind": "crop"})
    ok(seeded, "dualplot status PLOT-01 active")
    status, code = err_status(
        seeded,
        "grazerot add ROT-01 --plot PLOT-01 --paddock North"
        " --livestock-type sheep --head-count 10"
        " --starts-on 2026-09-01 --ends-on 2026-10-01",
    )
    assert (status, code) == (1, "plot_not_livestock")


def test_revenue_share_three_hands_and_math(seeded: Runner) -> None:
    active_plot(seeded)
    share = add_share(seeded)
    # 10% of (10000 + 2000) USD is exactly 120000 cents.
    assert share["landowner_due_cents"] == 120_000
    assert share["operator_retained_cents"] == 1_080_000
    assert share["share_bp"] == 1000 and share["status"] == "draft"
    # Overlapping period refused; creator cannot confirm.
    status, code = err_status(
        seeded,
        "revshare add REV-02 --plot PLOT-01 --period-start 2026-06-01"
        " --period-end 2027-01-01 --gross-revenue 5000 --crop-revenue 0",
    )
    assert (status, code) == (1, "share_overlap")
    status, code = err_status(seeded, "revshare status REV-01 confirmed --on 2026-07-05")
    assert (status, code) == (1, "segregation_of_duties")
    # Confirmation cannot predate the period end.
    assert (
        err(seeded, "revshare status REV-01 confirmed --on 2026-06-01", actor="finance.lead")
        == "confirmed_before_period_end"
    )
    ok(seeded, "revshare status REV-01 confirmed --on 2026-07-05", actor="finance.lead")
    plot = ok(seeded, "dualplot show PLOT-01")["dual_use_plot"]
    assert plot["landowner_outstanding_cents"] == 120_000
    # Neither creator nor confirmer may settle; a third hand does.
    for actor in ("ops.lead", "finance.lead"):
        status, code = err_status(
            seeded, "revshare status REV-01 settled --on 2026-07-10", actor=actor
        )
        assert (status, code) == (1, "segregation_of_duties"), actor
    settled = ok(seeded, "revshare status REV-01 settled --on 2026-07-10", actor="treasurer")
    assert settled["revenue_share"]["settled_by"] == "treasurer"
    assert settled["revenue_share"]["outstanding_cents"] == 0
    # Settled is terminal; the next period can now be drafted.
    status, code = err_status(seeded, "revshare status REV-01 void", actor="treasurer")
    assert (status, code) == (1, "bad_transition")
    add_share(
        seeded,
        "REV-02",
        **{"--period-start": "2026-07-01", "--period-end": "2027-01-01"},
    )
    assert ok(seeded, "revshare list --landowner FarmerJoe")["count"] == 2


def test_revenue_share_validation_and_void_frees_period(seeded: Runner) -> None:
    active_plot(seeded)
    assert (
        err(
            seeded,
            "revshare add REV-01 --plot PLOT-01"
            " --period-start 2026-01-01 --period-end 2026-07-01"
            " --gross-revenue 0 --crop-revenue 0",
        )
        == "zero_revenue"
    )
    assert (
        err(
            seeded,
            "revshare add REV-01 --plot PLOT-01"
            " --period-start 2026-07-01 --period-end 2026-01-01"
            " --gross-revenue 100 --crop-revenue 0",
        )
        == "bad_period"
    )
    status, code = err_status(
        seeded,
        "revshare add REV-01 --plot PLOT-01 --period-start 2026-01-01"
        " --period-end 2026-07-01 --gross-revenue 100.001 --crop-revenue 0",
    )
    assert (status, code) == (2, "fractional_unit")
    add_share(seeded)
    ok(seeded, "revshare status REV-01 void")
    # Voiding frees the period for a corrected draft.
    add_share(seeded, "REV-02")
    assert ok(seeded, "revshare list --status draft")["count"] == 1


def test_compliance_report_violations_and_exit_code(seeded: Runner) -> None:
    active_plot(seeded)
    # Nothing evidenced yet: light and soil violations, exit 1.
    report = report_payload(
        seeded, "dual_use_compliance", "dualplot compliance --as-of 2026-06-01", expect=1
    )
    assert report["plot_count"] == 1 and report["compliant_count"] == 0
    assert report["plots"][0]["violations"] == [
        "no_active_light_schedule",
        "no_verified_soil_record",
    ]
    # Evidence lands: light approved, soil verified but dry.
    add_light(seeded)
    ok(seeded, "lightsched status LS-01 active", actor="agri.lead")
    add_soil(seeded, **{"--moisture-percent": "20"})
    ok(seeded, "soilrec status SOIL-01 verified --on 2026-05-02", actor="agri.lead")
    report = report_payload(
        seeded, "dual_use_compliance", "dualplot compliance --as-of 2026-06-01", expect=1
    )
    assert report["plots"][0]["violations"] == ["moisture_below_target"]
    # A wetter verified record plus settled revenue clears compliance.
    add_soil(seeded, "SOIL-02", **{"--recorded-on": "2026-05-20"})
    ok(seeded, "soilrec status SOIL-02 verified --on 2026-05-21", actor="agri.lead")
    add_share(seeded)
    ok(seeded, "revshare status REV-01 confirmed --on 2026-07-05", actor="finance.lead")
    report = report_payload(
        seeded, "dual_use_compliance", "dualplot compliance --as-of 2026-08-01", expect=1
    )
    assert report["plots"][0]["violations"] == ["revenue_unsettled"]
    assert report["plots"][0]["outstanding_cents"] == 120_000
    ok(seeded, "revshare status REV-01 settled --on 2026-07-10", actor="treasurer")
    report = report_payload(seeded, "dual_use_compliance", "dualplot compliance --as-of 2026-08-01")
    assert report["compliant_count"] == 1 and report["violation_count"] == 0


def test_yield_water_and_ledger_reports(seeded: Runner) -> None:
    full_agri_fixture(seeded)
    # A second, below-promise harvest in the next season.
    add_cycle(
        seeded,
        "CYC-02",
        **{
            "--season-year": "2027",
            "--sown-on": "2027-03-01",
            "--expected-harvest-on": "2027-08-01",
        },
    )
    ok(seeded, "cropcycle status CYC-02 sown")
    ok(seeded, "cropcycle status CYC-02 growing")
    ok(
        seeded,
        "cropcycle status CYC-02 harvested --on 2027-08-05 --actual-yield-t-ha 5.6",
        actor="agri.lead",
    )
    report = report_payload(seeded, "yield_report", "cropcycle yield-report", expect=1)
    assert report["harvested_cycles"] == 2
    assert report["mean_yield_ratio_bp"] == 8000
    assert report["below_promise_count"] == 1
    assert report["by_crop"][0]["crop_name"] == "wheat"
    report = report_payload(seeded, "yield_report", "cropcycle yield-report --season-year 2026")
    assert report["harvested_cycles"] == 1 and report["total_yield_t"] == "57.600"
    water = report_payload(seeded, "water_report", "soilrec water-report")
    assert water["verified_records"] == 1
    assert water["irrigation_milli_mm"] == 12_500
    assert water["mean_moisture_bp"] == 3500
    ledger = report_payload(seeded, "revenue_ledger", "revshare ledger")
    assert ledger["settled_cents"] == 120_000
    assert ledger["outstanding_cents"] == 0
    assert ledger["settled_share_bp"] == 10_000


def test_agri_reports_empty(seeded: Runner) -> None:
    for key, text in (
        ("dual_use_compliance", "dualplot compliance --as-of 2026-06-01"),
        ("yield_report", "cropcycle yield-report"),
        ("water_report", "soilrec water-report"),
        ("revenue_ledger", "revshare ledger"),
    ):
        report = report_payload(seeded, key, text)
        assert report, text
    assert ok(seeded, "dualplot list")["count"] == 0
    status, code = err_status(seeded, "dualplot compliance --as-of 2026-06-01 --site SITE-404")
    assert (status, code) == (1, "site_not_found")


def test_agri_tables_export_at_current_schema(seeded: Runner, tmp_path: Path) -> None:
    full_agri_fixture(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == SCHEMA_VERSION  # type: ignore[index]
    counts = payload["counts"]  # type: ignore[index]
    agri_tables = [name for name in TABLE_ORDER if name in _AGRI_TABLES]
    assert len(agri_tables) == 6
    for table in agri_tables:
        assert counts[table] == 1, table
    export_path = tmp_path / "export.json"
    assert seeded("export", str(export_path))[0] == 0
    document = json.loads(export_path.read_text())
    assert document["schema_version"] == SCHEMA_VERSION
    assert document["tables"]["dual_use_plots"][0]["area_milli_ha"] == 8000
    assert document["tables"]["revenue_shares"][0]["landowner_due_cents"] == 120_000
    assert seeded("verify", str(export_path))[0] == 0


def test_agri_audit_trail_and_text_rendering(seeded: Runner) -> None:
    full_agri_fixture(seeded)
    status, payload, _ = seeded("audit", "--entity", "revenue_share", "--code", "REV-01")
    assert status == 0
    actions = [entry["action"] for entry in payload["audit"]]  # type: ignore[index]
    assert actions == ["revshare.add", "revshare.status", "revshare.status"]
    for argv in (
        ("dualplot", "list"),
        ("dualplot", "compliance", "--as-of", "2026-08-01"),
        ("cropcycle", "list"),
        ("cropcycle", "yield-report"),
        ("lightsched", "list"),
        ("soilrec", "list"),
        ("soilrec", "water-report"),
        ("grazerot", "list"),
        ("revshare", "list"),
        ("revshare", "ledger"),
    ):
        status, _payload, text = seeded(*argv, as_json=False)
        assert status in (0, 1) and text.strip(), argv


def test_agri_cli_surface_and_docs() -> None:
    from tests.conftest import assert_cli_surface

    assert_cli_surface(
        {
            "dualplot add",
            "dualplot status",
            "cropcycle add",
            "cropcycle status",
            "lightsched add",
            "lightsched status",
            "soilrec add",
            "soilrec status",
            "grazerot add",
            "grazerot status",
            "revshare add",
            "revshare status",
        },
        {
            "dualplot list",
            "dualplot show",
            "dualplot compliance",
            "cropcycle list",
            "cropcycle show",
            "cropcycle yield-report",
            "lightsched list",
            "lightsched show",
            "soilrec list",
            "soilrec show",
            "soilrec water-report",
            "grazerot list",
            "grazerot show",
            "revshare list",
            "revshare show",
            "revshare ledger",
        },
    )
