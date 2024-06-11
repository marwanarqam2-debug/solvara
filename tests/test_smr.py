"""SMR modules, licences, cores, fuel assemblies and outages."""

from __future__ import annotations

from tests.conftest import (
    Runner,
    err,
    err_status,
    ok,
    smr_add_assembly,
    smr_add_cask,
    smr_add_core,
    smr_add_licence,
    smr_add_module,
    smr_licensed_module,
    smr_operating_module,
)


def test_module_requires_operating_licence(seeded: Runner) -> None:
    module = smr_add_module(seeded)
    assert module["efficiency_bp"] == 3850
    assert module["electric_power_w"] == 77_000_000
    ok(seeded, "smrmodule status SMR-01 commissioning --on 2026-01-02")
    # No licence yet: operation is refused, not assumed.
    assert (
        err_status(seeded, "smrmodule status SMR-01 operating --on 2026-01-03")[1]
        == "operating_licence_missing"
    )
    smr_add_licence(seeded)
    # Approval is second-person and inside the licence window.
    assert err_status(seeded, "smrlicence status LIC-01 active --on 2026-01-01")[1] == (
        "segregation_of_duties"
    )
    assert (
        err_status(seeded, "smrlicence status LIC-01 active --on 2025-12-31", actor="qa.lead")[1]
        == "licence_outside_window"
    )
    licence = ok(seeded, "smrlicence status LIC-01 active --on 2026-01-01", actor="qa.lead")[
        "smr_licence"
    ]
    assert licence["approved_by"] == "qa.lead" and licence["lapsed"] is False
    module = ok(seeded, "smrmodule status SMR-01 operating --on 2026-01-03")["smr_module"]
    assert module["commissioned_on"] == "2026-01-03"
    assert module["active_licence_count"] == 1
    # Electric beyond thermal is refused whole.
    assert (
        err(
            seeded,
            "smrmodule add SMR-02 --site SITE-01 --name Bad --technology pwr"
            " --thermal-kw 1000 --electric-kw 2000 --design-life-years 60"
            " --refuel-interval-days 730",
        )
        == "electric_exceeds_thermal"
    )
    assert err_status(seeded, "smrmodule show SMR-99")[0] == 1
    listed = ok(seeded, "smrmodule list --status operating")["smr_modules"]
    assert [m["code"] for m in listed] == ["SMR-01"]
    status, _, text = seeded("smrmodule", "list", as_json=False)
    assert status == 0 and "SMR-01" in text


def test_licence_overlap_and_expiry(seeded: Runner) -> None:
    smr_licensed_module(seeded)
    smr_add_licence(seeded, "LIC-02", **{"--issued-on": "2030-01-01"})
    assert (
        err_status(seeded, "smrlicence status LIC-02 active --on 2030-01-01", actor="qa.lead")[1]
        == "licence_overlap"
    )
    # A licence cannot expire before its window runs out.
    assert err_status(seeded, "smrlicence status LIC-01 expired --on 2040-01-01")[1] == (
        "licence_not_ended"
    )
    ok(seeded, "smrlicence status LIC-01 suspended")
    ok(seeded, "smrlicence status LIC-01 active --on 2026-06-01")
    ok(seeded, "smrlicence status LIC-01 expired --on 2046-01-02")
    # Module retirement is blocked by the still-draft second licence.
    ok(seeded, "smrmodule status SMR-01 commissioning --on 2026-01-02")
    ok(seeded, "smrmodule status SMR-01 shutdown --on 2026-01-04")
    assert err_status(seeded, "smrmodule status SMR-01 retired")[1] == "module_licences_live"
    ok(seeded, "smrlicence status LIC-02 revoked")
    module = ok(seeded, "smrmodule status SMR-01 retired")["smr_module"]
    assert module["status"] == "retired"


def test_core_and_fuel_lifecycle(seeded: Runner) -> None:
    smr_operating_module(seeded)
    core = smr_add_core(seeded)
    assert core["in_core_assemblies"] == 0
    assert (
        err_status(
            seeded,
            "smrcore add CORE-02 --module SMR-01 --cycle-number 1"
            " --target-burnup-mwd-per-tonne 45000",
        )[1]
        == "core_cycle_exists"
    )
    assembly = smr_add_assembly(seeded)
    assert assembly["enrichment_bp"] == 495 and assembly["heavy_metal_grams"] == 450_000
    # Enrichment beyond the HALEU cap is refused, not clamped.
    assert (
        err(
            seeded,
            "smrfuel add FA-09 --module SMR-01 --enrichment-percent 25" " --heavy-metal-kg 450",
        )
        == "enrichment_out_of_range"
    )
    # Assemblies load only into a loaded core, at a free position.
    assert (
        err_status(seeded, "smrfuel status FA-01 in_core --core CORE-01 --position A1")[1]
        == "core_not_loaded"
    )
    ok(seeded, "smrcore status CORE-01 loaded --on 2026-01-05")
    ok(seeded, "smrfuel status FA-01 in_core --core CORE-01 --position A1")
    smr_add_assembly(seeded, "FA-02")
    assert (
        err_status(seeded, "smrfuel status FA-02 in_core --core CORE-01 --position A1")[1]
        == "core_position_taken"
    )
    ok(seeded, "smrfuel status FA-02 in_core --core CORE-01 --position A2")
    ok(seeded, "smrcore status CORE-01 operating --on 2026-01-06")
    # A second live core cannot load beside the operating one.
    smr_add_core(seeded, "CORE-02", **{"--cycle-number": "2"})
    assert err_status(seeded, "smrcore status CORE-02 loaded --on 2026-01-07")[1] == (
        "core_already_loaded"
    )
    # Discharge needs burnup and an empty core.
    assert err_status(seeded, "smrfuel status FA-01 spent")[1] == "burnup_required"
    spent = ok(seeded, "smrfuel status FA-01 spent --burnup-mwd-per-tonne 44000")[
        "smr_fuel_assembly"
    ]
    assert spent["burnup_mwd_per_tonne"] == 44000 and spent["position"] == ""
    assert err_status(seeded, "smrcore status CORE-01 discharged --on 2027-01-01")[1] == (
        "core_assemblies_in_core"
    )
    ok(seeded, "smrfuel status FA-02 spent --burnup-mwd-per-tonne 43000")
    core = ok(seeded, "smrcore status CORE-01 discharged --on 2027-01-01")["smr_core"]
    assert core["mean_burnup_mwd_per_tonne"] == 43500
    assert core["burnup_bp_of_target"] == 9667


def test_cask_loading_limits_and_sealing(seeded: Runner) -> None:
    smr_operating_module(seeded)
    smr_add_core(seeded)
    ok(seeded, "smrcore status CORE-01 loaded --on 2026-01-05")
    for code, position in (("FA-01", "A1"), ("FA-02", "A2"), ("FA-03", "A3")):
        smr_add_assembly(seeded, code)
        ok(seeded, f"smrfuel status {code} in_core --core CORE-01 --position {position}")
        ok(seeded, f"smrfuel status {code} spent --burnup-mwd-per-tonne 44000")
    cask = smr_add_cask(seeded)
    assert cask["loaded_assemblies"] == 0 and cask["fill_bp"] == 0
    # Assemblies load only into a loading cask.
    assert err_status(seeded, "smrfuel status FA-01 in_cask --cask CASK-01")[1] == (
        "cask_not_loading"
    )
    ok(seeded, "smrcask status CASK-01 loading")
    ok(seeded, "smrfuel status FA-01 in_cask --cask CASK-01")
    ok(seeded, "smrfuel status FA-02 in_cask --cask CASK-01")
    cask = ok(seeded, "smrcask show CASK-01")["smr_waste_cask"]
    assert cask["loaded_assemblies"] == 2 and cask["fill_bp"] == 10000
    assert cask["decay_heat_w"] == 4000 and cask["heat_bp"] == 8000
    # Capacity is a hard wall: the third assembly is refused whole.
    assert err_status(seeded, "smrfuel status FA-03 in_cask --cask CASK-01")[1] == (
        "cask_capacity_exceeded"
    )
    # Sealing is second-person; shipping needs a destination.
    assert err_status(seeded, "smrcask status CASK-01 sealed --on 2027-02-01")[1] == (
        "segregation_of_duties"
    )
    ok(seeded, "smrcask status CASK-01 sealed --on 2027-02-01", actor="qa.lead")
    ok(seeded, "smrcask status CASK-01 stored")
    assert err_status(seeded, "smrcask status CASK-01 shipped")[1] == "destination_required"
    cask = ok(seeded, "smrcask status CASK-01 shipped --destination Repository")["smr_waste_cask"]
    assert cask["destination"] == "Repository"
    # Heat limit binds before capacity on a roomy but cool cask.
    smr_add_cask(seeded, "CASK-02", **{"--capacity-assemblies": "10", "--heat-limit-kw": "1"})
    ok(seeded, "smrcask status CASK-02 loading")
    assert err_status(seeded, "smrfuel status FA-03 in_cask --cask CASK-02")[1] == (
        "cask_heat_exceeded"
    )


def test_outages_overlap_and_approval(seeded: Runner) -> None:
    smr_operating_module(seeded)
    outage = ok(
        seeded,
        "smroutage add OUT-01 --module SMR-01 --kind refuelling"
        " --starts-on 2027-03-01 --ends-on 2027-03-21",
    )["smr_outage"]
    assert outage["planned_days"] == 20 and outage["overdue"] is False
    assert (
        err_status(
            seeded,
            "smroutage add OUT-02 --module SMR-01 --kind maintenance"
            " --starts-on 2027-03-10 --ends-on 2027-03-15",
        )[1]
        == "outage_overlap"
    )
    # Touching windows do not overlap.
    ok(
        seeded,
        "smroutage add OUT-02 --module SMR-01 --kind maintenance"
        " --starts-on 2027-03-21 --ends-on 2027-03-25",
    )
    assert err_status(seeded, "smroutage status OUT-01 approved --on 2027-02-01")[1] == (
        "segregation_of_duties"
    )
    ok(seeded, "smroutage status OUT-01 approved --on 2027-02-01", actor="qa.lead")
    assert err_status(seeded, "smroutage status OUT-01 in_progress --on 2027-02-15")[1] == (
        "outage_not_started"
    )
    ok(seeded, "smroutage status OUT-01 in_progress --on 2027-03-01")
    done = ok(seeded, "smroutage status OUT-01 completed --on 2027-03-19")["smr_outage"]
    assert done["actual_ends_on"] == "2027-03-19"
    assert (
        err(
            seeded,
            "smroutage add OUT-03 --module SMR-01 --kind forced"
            " --starts-on 2027-04-10 --ends-on 2027-04-10",
        )
        == "outage_window_invalid"
    )
