"""Blade register, inspections, damage, campaigns and repair jobs."""

from __future__ import annotations

from tests.conftest import (
    Runner,
    err,
    err_status,
    ok,
    wr_active_blade,
    wr_add_blade,
    wr_add_campaign,
    wr_add_damage,
    wr_add_inspection,
    wr_add_job,
    wr_approved_campaign,
    wr_assessed_damage,
    wr_site_turbine,
    wr_verified_inspection,
)


def test_blade_register_position_and_design_end(run: Runner) -> None:
    blade = wr_active_blade(run)
    assert blade["design_end_on"] == "2030-06-01"
    assert blade["extended_end_on"] == "2030-06-01"
    assert blade["length_milli_m"] == 54650
    # One live blade per rotor position.
    assert (
        err(
            run,
            "blade add BL-02 --asset WT-01 --position 1 --serial SN2"
            " --model V112 --length-m 54.65 --root-diameter-m 2.3"
            " --mass-kg 6500 --design-life-years 20"
            " --installed-on 2010-06-01",
        )
        == "blade_position_taken"
    )
    second = wr_add_blade(run, "BL-02", **{"--position": "2", "--serial": "SN2"})
    assert second["position"] == 2
    listed = ok(run, "blade list --asset WT-01")["blades"]
    assert [row["code"] for row in listed] == ["BL-01", "BL-02"]
    assert err_status(run, "blade show BL-99") == (1, "blade_not_found")


def test_blade_validation_refuses_not_clamps(run: Runner) -> None:
    wr_site_turbine(run)
    assert (
        err(
            run,
            "blade add BL-01 --asset WT-01 --position 4 --serial SN1"
            " --model V112 --length-m 54.65 --root-diameter-m 2.3"
            " --mass-kg 6500 --design-life-years 20"
            " --installed-on 2010-06-01",
        )
        == "position_out_of_range"
    )
    assert (
        err(
            run,
            "blade add BL-01 --asset WT-01 --position 1 --serial SN1"
            " --model V112 --length-m 2 --root-diameter-m 2.3"
            " --mass-kg 6500 --design-life-years 20"
            " --installed-on 2010-06-01",
        )
        == "root_diameter_too_wide"
    )
    assert (
        err(
            run,
            "blade add BL-01 --asset WT-01 --position 1 --serial SN1"
            " --model V112 --length-m 54.65 --root-diameter-m 2.3"
            " --mass-kg 6500 --design-life-years 99"
            " --installed-on 2010-06-01",
        )
        == "design_life_out_of_range"
    )
    # A solar asset is not a turbine.
    ok(run, "site add SOL-01 --name Field --kind solar --grid-limit-kw 500")
    ok(run, "asset add PV-01 --site SOL-01 --kind solar_array" " --name Array --rated-kw 100")
    assert (
        err(
            run,
            "blade add BL-01 --asset PV-01 --position 1 --serial SN1"
            " --model V112 --length-m 54.65 --root-diameter-m 2.3"
            " --mass-kg 6500 --design-life-years 20"
            " --installed-on 2010-06-01",
        )
        == "asset_not_turbine"
    )
    assert (
        err_status(
            run,
            "blade add BL-01 --asset WT-99 --position 1"
            " --serial SN1 --model V112 --length-m 54.65"
            " --root-diameter-m 2.3 --mass-kg 6500"
            " --design-life-years 20 --installed-on 2010-06-01",
        )[0]
        == 1
    )


def test_inspection_methods_limits_and_second_person(run: Runner) -> None:
    wr_active_blade(run)
    # Drone above its wind limit is refused whole.
    status, code = err_status(
        run,
        "bladeinspect add IN-01 --blade BL-01 --method drone"
        " --inspected-on 2026-01-10 --inspector tech.a"
        " --coverage-percent 95 --findings-count 2 --wind-ms 15.1"
        " --crew-count 2",
    )
    assert (status, code) == (2, "drone_wind_limit")
    # Lone rope worker refused; coverage past 100% refused, not clamped.
    assert (
        err(
            run,
            "bladeinspect add IN-01 --blade BL-01 --method rope"
            " --inspected-on 2026-01-10 --inspector tech.a"
            " --coverage-percent 80 --findings-count 0 --wind-ms 5"
            " --crew-count 1",
        )
        == "rope_crew_too_small"
    )
    assert (
        err(
            run,
            "bladeinspect add IN-01 --blade BL-01 --method drone"
            " --inspected-on 2026-01-10 --inspector tech.a"
            " --coverage-percent 101 --findings-count 0 --wind-ms 5"
            " --crew-count 2",
        )
        == "coverage_out_of_range"
    )
    inspection = wr_add_inspection(run)
    assert inspection["coverage_bp"] == 9500
    # Same blade/day/method cannot be recorded twice.
    assert (
        err(
            run,
            "bladeinspect add IN-02 --blade BL-01 --method drone"
            " --inspected-on 2026-01-10 --inspector tech.b"
            " --coverage-percent 90 --findings-count 1 --wind-ms 5"
            " --crew-count 2",
        )
        == "inspection_exists"
    )
    # Verification is second-person and not before the inspection.
    assert err(run, "bladeinspect status IN-01 verified --on 2026-01-11") == (
        "segregation_of_duties"
    )
    assert (
        err(run, "bladeinspect status IN-01 verified --on 2026-01-09", actor="ops.two")
        == "verified_before_inspected"
    )
    verified = ok(run, "bladeinspect status IN-01 verified --on 2026-01-11", actor="ops.two")[
        "blade_inspection"
    ]
    assert verified["verified_by"] == "ops.two"
    blade = ok(run, "blade show BL-01")["blade"]
    assert blade["verified_inspections"] == 1
    assert blade["latest_inspection_method"] == "drone"
    # Voiding frees the day/method slot.
    wr_add_inspection(run, "IN-03", **{"--method": "rope", "--crew-count": "3"})
    ok(run, "bladeinspect status IN-03 void")
    wr_add_inspection(run, "IN-04", **{"--method": "rope", "--crew-count": "3"})


def test_damage_from_verified_inspection_and_tip_bound(run: Runner) -> None:
    wr_active_blade(run)
    wr_add_inspection(run)
    # Damage from an unverified inspection is refused.
    assert (
        err(
            run,
            "bladedamage add DM-01 --blade BL-01 --inspection IN-01"
            " --damage-class crack --severity major --radial-m 40"
            " --length-m 3.5 --width-m 0.2 --reported-on 2026-01-12"
            " --due-on 2026-06-01",
        )
        == "inspection_not_verified"
    )
    ok(run, "bladeinspect status IN-01 verified --on 2026-01-11", actor="ops.two")
    damage = ok(
        run,
        "bladedamage add DM-01 --blade BL-01 --inspection IN-01"
        " --damage-class leading_edge_erosion --severity major"
        " --radial-m 40 --length-m 3.5 --width-m 0.2"
        " --reported-on 2026-01-12 --due-on 2026-06-01",
    )["blade_damage"]
    assert damage["radial_bp"] == 7319
    assert damage["area_milli_m2"] == 700
    # Past the tip is refused, never clamped to the tip.
    assert (
        err(
            run,
            "bladedamage add DM-02 --blade BL-01"
            " --damage-class tip --severity minor --radial-m 53"
            " --length-m 3 --width-m 0.2 --reported-on 2026-01-12"
            " --due-on 2026-06-01",
        )
        == "damage_past_tip"
    )
    assert (
        err(
            run,
            "bladedamage add DM-02 --blade BL-01"
            " --damage-class tip --severity minor --radial-m 53"
            " --length-m 1 --width-m 0.2 --reported-on 2026-06-02"
            " --due-on 2026-06-01",
        )
        == "due_before_reported"
    )
    # Lifecycle: no skipping, no declaring repaired/closed bare.
    assert err(run, "bladedamage status DM-01 planned") == "bad_transition"
    ok(run, "bladedamage status DM-01 assessed")
    assert err(run, "bladedamage status DM-01 repaired") == "bad_transition"
    ok(run, "bladedamage status DM-01 deferred")
    ok(run, "bladedamage status DM-01 assessed")
    blade = ok(run, "blade show BL-01")["blade"]
    assert blade["open_damage"] == 1 and blade["serious_damage"] == 1
    # Retirement is refused while damage is open.
    assert err(run, "blade status BL-01 retired") == "blade_damage_open"


def test_campaign_job_completion_repairs_and_closes(run: Runner) -> None:
    wr_active_blade(run)
    wr_verified_inspection(run)
    wr_assessed_damage(run)
    wr_add_campaign(run)
    # Jobs need an approved campaign; approval is second-person.
    assert (
        err(
            run,
            "repairjob add RJ-01 --campaign RC-01 --damage DM-01"
            " --technique lep_shell --planned-start-on 2026-03-10"
            " --planned-end-on 2026-03-20"
            " --estimated-usd 12000",
        )
        == "campaign_not_open"
    )
    assert err(run, "repaircampaign status RC-01 approved") == "segregation_of_duties"
    ok(run, "repaircampaign status RC-01 approved --on 2026-02-01", actor="ops.two")
    # Job window outside the campaign is refused, not clamped.
    assert (
        err(
            run,
            "repairjob add RJ-01 --campaign RC-01 --damage DM-01"
            " --technique lep_shell --planned-start-on 2026-03-10"
            " --planned-end-on 2026-06-20"
            " --estimated-usd 12000",
        )
        == "job_outside_campaign"
    )
    job = wr_add_job(run)
    assert job["damage_status"] == "planned"
    assert ok(run, "bladedamage show DM-01")["blade_damage"]["status"] == "planned"
    # One open job per damage case.
    assert (
        err(
            run,
            "repairjob add RJ-02 --campaign RC-01 --damage DM-01"
            " --technique gelcoat --planned-start-on 2026-03-10"
            " --planned-end-on 2026-03-20"
            " --estimated-usd 100",
        )
        == "damage_job_open"
    )
    # Campaign cannot complete with an open job.
    ok(run, "repaircampaign status RC-01 in_progress")
    assert err(run, "repaircampaign status RC-01 completed") == "campaign_jobs_open"
    ok(run, "repairjob status RJ-01 in_progress")
    # Completion needs the actual cost.
    assert err(run, "repairjob status RJ-01 completed --on 2026-03-18") == ("actual_cost_required")
    done = ok(
        run,
        "repairjob status RJ-01 completed --on 2026-03-18" " --actual-usd 11500 --downtime-h 40.5",
    )["repair_job"]
    assert done["variance_cents"] == -50000
    assert done["damage_status"] == "repaired"
    campaign = ok(run, "repaircampaign show RC-01")["repair_campaign"]
    assert campaign["spent_cents"] == 1150000
    assert campaign["budget_headroom_cents"] == 3850000
    assert campaign["blades_touched"] == 1
    assert campaign["downtime_tenths_h"] == 405
    ok(run, "repaircampaign status RC-01 completed")
    # Closing damage is second-person.
    assert err(run, "bladedamage status DM-01 closed --on 2026-03-25") == ("segregation_of_duties")
    closed = ok(run, "bladedamage status DM-01 closed --on 2026-03-25", actor="ops.two")[
        "blade_damage"
    ]
    assert closed["status"] == "closed"
    assert closed["repair_spend_cents"] == 1150000


def test_job_cancel_defers_damage_and_over_budget_flags(run: Runner) -> None:
    wr_active_blade(run)
    wr_assessed_damage(run)
    wr_approved_campaign(run, **{"--budget-usd": "1000"})
    wr_add_job(run)
    ok(run, "repairjob status RJ-01 cancelled")
    assert ok(run, "bladedamage show DM-01")["blade_damage"]["status"] == "deferred"
    ok(run, "bladedamage status DM-01 assessed")
    wr_add_job(run, "RJ-02")
    ok(run, "repairjob status RJ-02 in_progress")
    ok(run, "repairjob status RJ-02 completed --on 2026-03-18 --actual-usd 1500")
    campaign = ok(run, "repaircampaign show RC-01")["repair_campaign"]
    # Over-budget spend is evidence, flagged rather than refused.
    assert campaign["over_budget"] is True
    assert campaign["budget_headroom_cents"] == -50000
    status, payload, _ = run("repaircampaign", "report", "--as-of", "2026-04-01")
    assert status == 1
    assert payload["repair_campaign_report"]["over_budget_count"] == 1  # type: ignore[index]


def test_blade_report_concern_exit(run: Runner) -> None:
    wr_active_blade(run)
    wr_add_damage(run, **{"--due-on": "2026-02-01"})
    status, payload, _ = run("blade", "report", "--as-of", "2026-03-01")
    assert status == 1
    report = payload["blade_report"]  # type: ignore[index]
    assert report["serious_damage"] == 1
    assert report["overdue_damage_count"] == 1
    assert report["never_inspected_count"] == 1
    assert report["has_blade_concern"] is True
    status, _, _ = run("blade", "report", "--site", "WIND-99")
    assert status == 1
