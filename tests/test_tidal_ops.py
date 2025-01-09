"""Subsea inspections, marine cleaning, tidal reports, CLI surface."""

from __future__ import annotations

import json
from pathlib import Path

from solvara.schema import SCHEMA_VERSION
from tests.conftest import (
    Runner,
    assert_cli_surface,
    entity_factory,
    err,
    err_status,
    ok,
    report_payload,
)
from tests.test_tidal import active_device, add_cable, verified_output

add_inspection = entity_factory(
    ("subseainspect", "add"),
    {
        "--device": "TD-01",
        "--kind": "cable",
        "--method": "rov",
        "--scheduled-on": "2026-03-10",
        "--cable": "CB-01",
    },
    "subsea_inspection",
    "IN-01",
)
add_cleaning = entity_factory(
    ("marineclean", "add"),
    {"--device": "TD-01", "--method": "rov_brush", "--planned-on": "2026-03-15"},
    "marine_cleaning",
    "CL-01",
)


def completed_inspection(run: Runner) -> dict:  # type: ignore[type-arg]
    active_device(run)
    add_cable(run)
    ok(run, "tidalcable status CB-01 active")
    inspection = add_inspection(run)
    assert inspection["status"] == "scheduled" and inspection["cable"] == "CB-01"
    # The scheduler cannot complete their own inspection.
    status, code = err_status(
        run,
        "subseainspect status IN-01 completed --on 2026-03-10 --result attention"
        " --marine-growth-percent 45 --exposure-m 0.5 --next-due-on 2026-09-10"
        " --finding GrowthAndExposure",
    )
    assert (status, code) == (1, "segregation_of_duties")
    done = ok(
        run,
        "subseainspect status IN-01 completed --on 2026-03-10 --result attention"
        " --marine-growth-percent 45 --exposure-m 0.5 --next-due-on 2026-09-10"
        " --finding GrowthAndExposure",
        actor="qa.lead",
    )["subsea_inspection"]
    assert done["marine_growth_bp"] == 4500 and done["growth_exceeds_trigger"] is True
    assert done["exposure_milli_m"] == 500
    return done


def completed_cleaning(run: Runner) -> dict:  # type: ignore[type-arg]
    completed_inspection(run)
    cleaning = add_cleaning(run)
    assert cleaning["status"] == "planned"
    # Approval is second-person; completion is a third hand.
    assert (
        err_status(run, "marineclean status CL-01 approved --on 2026-03-12")[1]
        == "segregation_of_duties"
    )
    ok(run, "marineclean status CL-01 approved --on 2026-03-12", actor="marine.lead")
    actuals = (
        " --growth-before-percent 45 --growth-after-percent 5"
        " --removed-mass-kg 120.5 --cost-usd 8000 --downtime-minutes 240"
    )
    assert (
        err_status(run, "marineclean status CL-01 completed --on 2026-03-15" + actuals)[1]
        == "segregation_of_duties"
    )
    assert (
        err_status(
            run,
            "marineclean status CL-01 completed --on 2026-03-15" + actuals,
            actor="marine.lead",
        )[1]
        == "segregation_of_duties"
    )
    done = ok(
        run,
        "marineclean status CL-01 completed --on 2026-03-15" + actuals,
        actor="diver.lead",
    )["marine_cleaning"]
    assert done["growth_reduction_bp"] == 4000 and done["was_due"] is True
    assert done["removed_mass_grams"] == 120_500 and done["cost_usd"] == "8000.00"
    return done


def test_inspection_kind_and_cable_rules(seeded: Runner) -> None:
    active_device(seeded)
    add_cable(seeded)
    add_cable(seeded, "MR-01", **{"--kind": "mooring_line", "--voltage-kv": "0", "--burial-m": "0"})
    # Mooring/cable inspections must name a matching line/cable.
    assert (
        err(
            seeded,
            "subseainspect add IN-01 --device TD-01 --kind mooring --method rov"
            " --scheduled-on 2026-03-10",
        )
        == "inspection_cable_required"
    )
    assert (
        err_status(
            seeded,
            "subseainspect add IN-01 --device TD-01 --kind mooring --method rov"
            " --scheduled-on 2026-03-10 --cable CB-01",
        )[1]
        == "inspection_cable_kind"
    )
    assert (
        err_status(
            seeded,
            "subseainspect add IN-01 --device TD-01 --kind cable --method rov"
            " --scheduled-on 2026-03-10 --cable MR-01",
        )[1]
        == "inspection_cable_kind"
    )
    mooring = add_inspection(seeded, "IN-01", **{"--kind": "mooring", "--cable": "MR-01"})
    assert mooring["kind"] == "mooring"
    # Completion findings: result, growth, exposure, next due, finding text.
    base = "subseainspect status IN-01 completed --on 2026-03-10"
    assert err(seeded, base, actor="qa.lead") == "findings_required"
    assert (
        err(
            seeded,
            base + " --result fail --marine-growth-percent 10 --exposure-m 0"
            " --next-due-on 2026-09-10",
            actor="qa.lead",
        )
        == "finding_required"
    )
    assert (
        err(
            seeded,
            base + " --result pass --marine-growth-percent 10 --exposure-m 0",
            actor="qa.lead",
        )
        == "next_due_required"
    )
    assert (
        err(
            seeded,
            base + " --result pass --marine-growth-percent 10 --exposure-m 0"
            " --next-due-on 2026-03-10",
            actor="qa.lead",
        )
        == "next_due_not_after"
    )
    done = ok(
        seeded,
        base + " --result pass --marine-growth-percent 10 --exposure-m 0"
        " --next-due-on 2026-09-10",
        actor="qa.lead",
    )["subsea_inspection"]
    assert done["growth_exceeds_trigger"] is False
    assert ok(seeded, "subseainspect list --device TD-01 --result pass")["count"] == 1


def test_cleaning_rules(seeded: Runner) -> None:
    completed_cleaning(seeded)
    # Growth cannot increase; actuals are all required.
    add_cleaning(seeded, "CL-02", **{"--planned-on": "2026-04-01"})
    ok(seeded, "marineclean status CL-02 approved --on 2026-03-20", actor="marine.lead")
    assert (
        err(
            seeded,
            "marineclean status CL-02 completed --on 2026-04-01"
            " --growth-before-percent 10 --growth-after-percent 20"
            " --removed-mass-kg 1 --cost-usd 10 --downtime-minutes 5",
            actor="diver.lead",
        )
        == "growth_increased"
    )
    assert (
        err(
            seeded,
            "marineclean status CL-02 completed --on 2026-04-01" " --growth-before-percent 10",
            actor="diver.lead",
        )
        == "actuals_required"
    )
    # The refused completions left CL-02 approved, not completed.
    assert ok(seeded, "marineclean show CL-02")["marine_cleaning"]["status"] == "approved"
    assert ok(seeded, "marineclean status CL-02 cancelled")["marine_cleaning"]["status"] == (
        "cancelled"
    )
    assert ok(seeded, "marineclean list --device TD-01 --status completed")["count"] == 1


def test_reports(seeded: Runner) -> None:
    verified_output(seeded)
    availability = report_payload(
        seeded, "tidal_availability", "tidaldevice availability --site SITE-01"
    )
    assert availability["verified_records"] == 1
    assert availability["net_energy_wh"] == 1_470_000
    assert availability["time_availability_bp"] == 9500
    assert availability["has_below_target"] is False
    assert availability["by_device"][0]["capture_bp"] == 7350
    # Closed window at 8333 bp of forecast is a shortfall: exit 1.
    resource = report_payload(
        seeded, "tidal_resource", "tidaldevice resource --device TD-01", expect=1
    )
    assert resource["closed_count"] == 1 and resource["forecast_ratio_bp"] == 8333
    assert resource["shortfall_windows"] == ["WN-01"]
    assert resource["by_phase"][0]["phase"] == "flood"
    summary = report_payload(
        seeded, "tidal_summary", "tidaldevice summary --as-of 2026-03-20 --site SITE-01"
    )
    assert summary["active_count"] == 1 and summary["active_rated_kw"] == "400.000"
    assert summary["verified_net_kwh"] == "1470.000" and summary["has_attention"] is False


def test_inspection_and_cleaning_reports(seeded: Runner) -> None:
    completed_inspection(seeded)
    # Growth above trigger with no cleaning since: device is due.
    cleaning = report_payload(
        seeded, "marine_cleaning_report", "marineclean report --as-of 2026-03-20", expect=1
    )
    assert cleaning["due_devices"] == ["TD-01"] and cleaning["has_due"] is True
    # An overdue scheduled inspection makes the inspection report exit 1.
    add_inspection(
        seeded,
        "IN-02",
        **{"--kind": "device", "--cable": "", "--scheduled-on": "2026-03-05"},
    )
    report = report_payload(
        seeded, "subsea_inspection_report", "subseainspect report --as-of 2026-03-20", expect=1
    )
    assert report["overdue_inspections"] == ["IN-02"]
    assert report["attention_inspections"] == ["IN-01"]
    assert report["growth_exceedance_count"] == 1 and report["max_growth_bp"] == 4500
    # Completing the cleaning clears the due flag.
    add_cleaning(seeded)
    ok(seeded, "marineclean status CL-01 approved --on 2026-03-12", actor="marine.lead")
    ok(
        seeded,
        "marineclean status CL-01 completed --on 2026-03-15"
        " --growth-before-percent 45 --growth-after-percent 5"
        " --removed-mass-kg 120.5 --cost-usd 8000 --downtime-minutes 240",
        actor="diver.lead",
    )
    cleaning = report_payload(
        seeded, "marine_cleaning_report", "marineclean report --as-of 2026-03-20"
    )
    assert cleaning["has_due"] is False and cleaning["completed_count"] == 1
    assert cleaning["cost_cents"] == 800_000 and cleaning["removed_mass_grams"] == 120_500
    assert cleaning["by_method"][0]["method"] == "rov_brush"


def test_cli_surface_export_and_text(seeded: Runner, tmp_path: Path) -> None:
    assert_cli_surface(
        {
            "tidaldevice add",
            "tidaldevice status",
            "tidalcable add",
            "tidalcable status",
            "tidalwindow add",
            "tidalwindow status",
            "tidaloutput add",
            "tidaloutput status",
            "subseainspect add",
            "subseainspect status",
            "marineclean add",
            "marineclean status",
        },
        {
            "tidaldevice list",
            "tidaldevice show",
            "tidaldevice availability",
            "tidaldevice resource",
            "tidaldevice summary",
            "tidalcable list",
            "tidalcable show",
            "tidalwindow list",
            "tidalwindow show",
            "tidaloutput list",
            "tidaloutput show",
            "subseainspect list",
            "subseainspect show",
            "subseainspect report",
            "marineclean list",
            "marineclean show",
            "marineclean report",
        },
    )
    verified_output(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == SCHEMA_VERSION  # type: ignore[index]
    assert SCHEMA_VERSION == 66
    assert SCHEMA_VERSION == 66
    assert SCHEMA_VERSION == 66
    assert SCHEMA_VERSION == 66
    path = tmp_path / "export.json"
    assert seeded("export", str(path))[0] == 0
    document = json.loads(path.read_text())
    assert document["schema_version"] == SCHEMA_VERSION
    for table in (
        "tidal_devices",
        "tidal_cables",
        "tidal_windows",
        "tidal_output",
        "subsea_inspections",
        "marine_cleanings",
    ):
        assert table in document["tables"], table
    assert document["tables"]["tidal_devices"][0]["code"] == "TD-01"
    assert seeded("verify", str(path))[0] == 0
    # Text mode renders the declarative report lines.
    status, _payload, text = seeded(
        "tidaldevice", "availability", "--site", "SITE-01", as_json=False
    )
    assert status == 0 and "verified records" in text and "TD-01" in text
    status, _payload, text = seeded("tidaldevice", "list", as_json=False)
    assert status == 0 and "TD-01" in text
