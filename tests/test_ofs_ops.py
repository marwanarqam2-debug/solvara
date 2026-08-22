"""Offshore foundations, scour surveys, rock and cable guards.

The gates: gravity bases carry no pile, one live turbine per
site, second-person approval, survey pit shape and gravity
exposure agreement, one live visit per kind and day, rock
mass/area/layer density agreement, two-stone layers, stone
stable in the current, one placement under way per
foundation, cable kind/burial agreement and second-person
verification and closure throughout.
"""

from __future__ import annotations

import json
from pathlib import Path

from tests.conftest import Runner, err, ok

FOUNDATION = (
    "ofsfdn add {code} --site {site} --turbine-ref {turbine}"
    " --kind {kind} --installed-on {installed}"
    " --water-depth-milli-m {depth}"
    " --pile-diameter-milli-m {diameter}"
    " --embedment-milli-m {embedment}"
    " --design-scour-milli-m {design}"
    " --protection-radius-milli-m {radius}"
)
SURVEY = (
    "ofssurvey add {code} --foundation {foundation}"
    " --kind {kind} --surveyed-on {surveyed}"
    " --max-scour-milli-m {scour}"
    " --scour-extent-milli-m {extent}"
    " --exposed-milli-m {exposed} --coverage-bp {coverage}"
)
ROCK = (
    "ofsrock add {code} --foundation {foundation}"
    " --scheduled-on {scheduled} --vessel-ref {vessel}"
    " --d50-milli-m {d50} --mass-kg {mass}"
    " --area-milli-m2 {area} --layer-milli-m {layer}"
    " --current-milli-m-s {current}"
)
CABLE = (
    "ofscable add {code} --foundation {foundation}"
    " --cable-ref {cable} --kind {kind}"
    " --length-milli-m {length} --burial-milli-m {burial}"
)


def _foundation_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "site": "SITE-01",
        "turbine": f"T-{code}",
        "kind": "monopile",
        "installed": "2026-01-10",
        "depth": "30000",
        "diameter": "8000",
        "embedment": "30000",
        "design": "2000",
        "radius": "20000",
    }
    fields.update(over)
    return fields


def add_foundation(run: Runner, code: str = "FDN-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, FOUNDATION.format(**_foundation_fields(code, **over)))["ofs_foundation"]


def active_foundation(run: Runner, code: str = "FDN-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_foundation(run, code, **over)
    return ok(
        run,
        f"ofsfdn status {code} active --on 2026-01-15",
        actor="chief.engineer",
    )["ofs_foundation"]


def _survey_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "foundation": "FDN-01",
        "kind": "multibeam",
        "surveyed": "2026-06-01",
        "scour": "1200",
        "extent": "9000",
        "exposed": "300",
        "coverage": "9200",
    }
    fields.update(over)
    return fields


def add_survey(run: Runner, code: str = "SUR-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, SURVEY.format(**_survey_fields(code, **over)))["ofs_survey"]


def verified_survey(run: Runner, code: str = "SUR-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_survey(run, code, **over)
    return ok(
        run,
        f"ofssurvey status {code} verified --on 2026-06-02",
        actor="chief.engineer",
    )["ofs_survey"]


def _rock_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "foundation": "FDN-01",
        "scheduled": "2026-07-01",
        "vessel": "VES-1",
        "d50": "300",
        "mass": "1400000",
        "area": "1000000",
        "layer": "1000",
        "current": "1500",
    }
    fields.update(over)
    return fields


def add_rock(run: Runner, code: str = "ROCK-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, ROCK.format(**_rock_fields(code, **over)))["ofs_rock_placement"]


def _cable_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "foundation": "FDN-01",
        "cable": "ARR-1",
        "kind": "mattress",
        "length": "30000",
        "burial": "800",
    }
    fields.update(over)
    return fields


def add_cable(run: Runner, code: str = "CAB-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, CABLE.format(**_cable_fields(code, **over)))["ofs_cable_protection"]


def verified_cable(run: Runner, code: str = "CAB-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_cable(run, code, **over)
    ok(run, f"ofscable status {code} installed --on 2026-02-01")
    return ok(
        run,
        f"ofscable status {code} verified --on 2026-02-03",
        actor="chief.engineer",
    )["ofs_cable_protection"]


def test_foundation_lifecycle_and_derived_figures(seeded: Runner) -> None:
    foundation = add_foundation(seeded)
    assert foundation["status"] == "draft"
    assert foundation["site"] == "SITE-01"
    assert foundation["water_depth_m"] == "30.000"
    assert foundation["pile_diameter_m"] == "8.000"
    assert foundation["design_scour_m"] == "2.000"
    assert foundation["protection_radius_m"] == "20.000"
    assert foundation["protection_area_milli_m2"] == 1256637
    assert foundation["embedment_ratio_bp"] == 10000
    assert foundation["design_scour_share_bp"] == 667
    assert foundation["pile_slenderness_bp"] == 37500
    assert foundation["radius_multiple_bp"] == 25000
    assert foundation["surveys"] == 0
    assert foundation["latest_scour_milli_m"] is None
    assert foundation["rock_kg_total"] == 0
    # Approval is second-person.
    assert err(seeded, "ofsfdn status FDN-01 active --on 2026-01-15") == "segregation_of_duties"
    active = ok(
        seeded,
        "ofsfdn status FDN-01 active --on 2026-01-15",
        actor="chief.engineer",
    )["ofs_foundation"]
    assert active["status"] == "active"
    assert active["approved_by"] == "chief.engineer"
    assert active["approved_on"] == "2026-01-15"
    suspended = ok(seeded, "ofsfdn status FDN-01 suspended --on 2026-03-01")["ofs_foundation"]
    assert suspended["status"] == "suspended"
    resumed = ok(seeded, "ofsfdn status FDN-01 active --on 2026-03-05")["ofs_foundation"]
    assert resumed["status"] == "active"
    assert resumed["approved_by"] == "chief.engineer"
    shown = ok(seeded, "ofsfdn show FDN-01")["ofs_foundation"]
    assert shown["code"] == "FDN-01"
    listed = ok(seeded, "ofsfdn list --site SITE-01 --kind monopile")
    assert listed["count"] == 1
    assert ok(seeded, "ofsfdn list --kind jacket")["count"] == 0
    assert ok(seeded, "ofsfdn list --status active")["count"] == 1
    assert ok(seeded, "ofsfdn list --turbine-ref T-FDN-01")["count"] == 1


def test_gravity_foundation_has_no_pile(seeded: Runner) -> None:
    gravity = add_foundation(seeded, "FDN-G", kind="gravity", diameter="0", embedment="0")
    assert gravity["pile_slenderness_bp"] is None
    assert gravity["radius_multiple_bp"] is None
    assert gravity["embedment_ratio_bp"] == 0
    assert (
        err(
            seeded,
            FOUNDATION.format(**_foundation_fields("FDN-G2", kind="gravity", embedment="0")),
        )
        == "ofs_gravity_pile_diameter"
    )
    assert (
        err(
            seeded,
            FOUNDATION.format(**_foundation_fields("FDN-G3", kind="gravity", diameter="0")),
        )
        == "ofs_gravity_embedment"
    )
    assert (
        err(
            seeded,
            FOUNDATION.format(**_foundation_fields("FDN-M2", diameter="0")),
        )
        == "ofs_pile_diameter_missing"
    )
    assert (
        err(
            seeded,
            FOUNDATION.format(**_foundation_fields("FDN-M3", embedment="0")),
        )
        == "ofs_embedment_missing"
    )


def test_foundation_range_and_shape_gates(seeded: Runner) -> None:
    cases = [
        ({"depth": "2999"}, "ofs_water_depth_milli_m_out_of_range"),
        ({"depth": "120001"}, "ofs_water_depth_milli_m_out_of_range"),
        ({"diameter": "15001"}, "ofs_pile_diameter_milli_m_out_of_range"),
        ({"embedment": "60001"}, "ofs_embedment_milli_m_out_of_range"),
        ({"design": "99"}, "ofs_design_scour_milli_m_out_of_range"),
        ({"design": "8001"}, "ofs_design_scour_milli_m_out_of_range"),
        ({"radius": "4999"}, "ofs_protection_radius_milli_m_out_of_range"),
        ({"radius": "60001"}, "ofs_protection_radius_milli_m_out_of_range"),
        ({"depth": "3000", "design": "4000"}, "ofs_design_scour_above_depth"),
        ({"design": "3000", "radius": "5999"}, "ofs_protection_radius_too_small"),
    ]
    for index, (over, code) in enumerate(cases):
        assert (
            err(
                seeded,
                FOUNDATION.format(**_foundation_fields(f"FDN-X{index}", **over)),
            )
            == code
        ), over
    # Exactly twice the design depth is enough radius.
    edge = add_foundation(seeded, "FDN-EDGE", design="3000", radius="6000")
    assert edge["protection_radius_milli_m"] == 6000


def test_foundation_duplicate_turbine_and_unknown_site(seeded: Runner) -> None:
    add_foundation(seeded)
    assert (
        err(
            seeded,
            FOUNDATION.format(**_foundation_fields("FDN-02", turbine="T-FDN-01")),
        )
        == "ofs_foundation_duplicate_turbine"
    )
    assert (
        err(
            seeded,
            FOUNDATION.format(**_foundation_fields("FDN-03", site="NOPE-01")),
        )
        == "site_not_found"
    )
    assert err(seeded, "ofsfdn show FDN-99") == "ofs_foundation_not_found"


def test_foundation_activation_and_retirement_dates(seeded: Runner) -> None:
    add_foundation(seeded)
    assert (
        err(
            seeded,
            "ofsfdn status FDN-01 active --on 2026-01-09",
            actor="chief.engineer",
        )
        == "ofs_foundation_activated_before_installed"
    )
    assert err(seeded, "ofsfdn status FDN-01 retired --on 2026-02-01") == "segregation_of_duties"
    assert (
        err(
            seeded,
            "ofsfdn status FDN-01 retired --on 2026-01-09",
            actor="chief.engineer",
        )
        == "ofs_foundation_retired_before_installed"
    )
    retired = ok(
        seeded,
        "ofsfdn status FDN-01 retired --on 2026-02-01",
        actor="chief.engineer",
    )["ofs_foundation"]
    assert retired["status"] == "retired"
    assert retired["retired_by"] == "chief.engineer"
    # A retired turbine position may be registered again.
    again = add_foundation(seeded, "FDN-02", turbine="T-FDN-01")
    assert again["status"] == "draft"
    # Retired foundations take no child records.
    assert err(seeded, SURVEY.format(**_survey_fields("SUR-09"))) == "ofs_foundation_retired"


def test_survey_derived_severity_and_verification(seeded: Runner) -> None:
    active_foundation(seeded)
    survey = add_survey(seeded)
    assert survey["status"] == "recorded"
    assert survey["severity"] == "watch"
    assert survey["scour_ratio_bp"] == 6000
    assert survey["coverage_grade"] == "sound"
    assert survey["extent_ratio_bp"] == 4500
    assert survey["exposed_share_bp"] == 2500
    assert survey["remaining_allowance_milli_m"] == 800
    assert survey["max_scour_m"] == "1.200"
    assert (
        err(seeded, "ofssurvey status SUR-01 verified --on 2026-06-02") == "segregation_of_duties"
    )
    assert (
        err(
            seeded,
            "ofssurvey status SUR-01 verified --on 2026-05-31",
            actor="chief.engineer",
        )
        == "ofs_survey_verified_before_surveyed"
    )
    verified = ok(
        seeded,
        "ofssurvey status SUR-01 verified --on 2026-06-02",
        actor="chief.engineer",
    )["ofs_survey"]
    assert verified["status"] == "verified"
    foundation = ok(seeded, "ofsfdn show FDN-01")["ofs_foundation"]
    assert foundation["surveys"] == 1
    assert foundation["verified_surveys"] == 1
    assert foundation["deepest_scour_milli_m"] == 1200
    assert foundation["latest_scour_milli_m"] == 1200
    assert foundation["latest_coverage_bp"] == 9200
    assert foundation["latest_surveyed_on"] == "2026-06-01"
    assert ok(seeded, "ofssurvey list --foundation FDN-01")["count"] == 1
    assert ok(seeded, "ofssurvey list --kind rov")["count"] == 0
    assert ok(seeded, "ofssurvey list --status verified")["count"] == 1
    assert ok(seeded, "ofssurvey show SUR-01")["ofs_survey"]["code"] == "SUR-01"


def test_survey_severity_bands(seeded: Runner) -> None:
    active_foundation(seeded)
    bands = [
        ("SUR-S", "1000", "stable"),
        ("SUR-W", "2000", "watch"),
        ("SUR-A", "3000", "action"),
        ("SUR-C", "3001", "critical"),
    ]
    for index, (code, scour, severity) in enumerate(bands):
        survey = add_survey(
            seeded,
            code,
            surveyed=f"2026-06-0{index + 1}",
            scour=scour,
            extent="9000",
            exposed="0",
        )
        assert survey["severity"] == severity, code


def test_survey_gates(seeded: Runner) -> None:
    active_foundation(seeded)
    cases = [
        ({"scour": "12001"}, "ofs_max_scour_milli_m_out_of_range"),
        ({"extent": "80001"}, "ofs_scour_extent_milli_m_out_of_range"),
        ({"exposed": "12001"}, "ofs_exposed_milli_m_out_of_range"),
        ({"coverage": "10001"}, "ofs_coverage_bp_out_of_range"),
        ({"exposed": "1201"}, "ofs_survey_exposed_above_pit"),
        ({"scour": "0", "exposed": "0"}, "ofs_survey_pit_shape"),
        ({"extent": "0"}, "ofs_survey_pit_shape"),
        ({"surveyed": "2026-01-09"}, "ofs_survey_before_installed"),
        ({"foundation": "FDN-99"}, "ofs_foundation_not_found"),
    ]
    for index, (over, code) in enumerate(cases):
        assert err(seeded, SURVEY.format(**_survey_fields(f"SUR-X{index}", **over))) == code, over
    add_survey(seeded)
    assert err(seeded, SURVEY.format(**_survey_fields("SUR-02"))) == "ofs_survey_duplicate_visit"
    # A different kind on the same day is a different visit.
    rov = add_survey(seeded, "SUR-03", kind="rov")
    assert rov["kind"] == "rov"
    # Voiding frees the visit slot.
    ok(seeded, "ofssurvey status SUR-01 void --on 2026-06-03")
    replacement = add_survey(seeded, "SUR-04")
    assert replacement["status"] == "recorded"


def test_gravity_survey_exposes_nothing(seeded: Runner) -> None:
    active_foundation(seeded, kind="gravity", diameter="0", embedment="0")
    assert err(seeded, SURVEY.format(**_survey_fields("SUR-G1"))) == "ofs_survey_gravity_exposed"
    survey = add_survey(seeded, "SUR-G2", exposed="0")
    assert survey["exposed_share_bp"] == 0


def test_rock_placement_lifecycle(seeded: Runner) -> None:
    active_foundation(seeded)
    rock = add_rock(seeded)
    assert rock["status"] == "planned"
    assert rock["placed_density_kg_m3"] == 1400
    assert rock["density_grade"] == "placed"
    assert rock["mass_per_area_milli_kg_m2"] == 1400000
    assert rock["layer_stones_bp"] == 33333
    assert rock["required_d50_milli_m"] == 150
    assert rock["stability_margin_bp"] == 20000
    assert (
        err(seeded, "ofsrock status ROCK-01 placing --on 2026-06-30")
        == "ofs_placement_before_scheduled"
    )
    placing = ok(seeded, "ofsrock status ROCK-01 placing --on 2026-07-01")["ofs_rock_placement"]
    assert placing["status"] == "placing"
    add_rock(seeded, "ROCK-02", scheduled="2026-07-02")
    assert (
        err(seeded, "ofsrock status ROCK-02 placing --on 2026-07-02")
        == "ofs_placement_already_placing"
    )
    assert (
        err(seeded, "ofsrock status ROCK-01 completed --on 2026-07-05") == "segregation_of_duties"
    )
    completed = ok(
        seeded,
        "ofsrock status ROCK-01 completed --on 2026-07-05",
        actor="chief.engineer",
    )["ofs_rock_placement"]
    assert completed["status"] == "completed"
    assert completed["closed_by"] == "chief.engineer"
    foundation = ok(seeded, "ofsfdn show FDN-01")["ofs_foundation"]
    assert foundation["placements"] == 2
    assert foundation["completed_placements"] == 1
    assert foundation["rock_kg_total"] == 1400000
    assert ok(seeded, "ofsrock list --foundation FDN-01")["count"] == 2
    assert ok(seeded, "ofsrock list --vessel-ref VES-1")["count"] == 2
    assert ok(seeded, "ofsrock list --status planned")["count"] == 1
    assert ok(seeded, "ofsrock show ROCK-01")["ofs_rock_placement"]["code"] == ("ROCK-01")


def test_rock_gates(seeded: Runner) -> None:
    active_foundation(seeded)
    cases = [
        ({"d50": "49"}, "ofs_d50_milli_m_out_of_range"),
        ({"mass": "999"}, "ofs_mass_kg_out_of_range"),
        ({"area": "9999"}, "ofs_area_milli_m2_out_of_range"),
        ({"layer": "99"}, "ofs_layer_milli_m_out_of_range"),
        ({"current": "4001"}, "ofs_current_milli_m_s_out_of_range"),
        ({"mass": "800000"}, "ofs_placement_density"),
        ({"mass": "2300000"}, "ofs_placement_density"),
        ({"d50": "600"}, "ofs_placement_layer_thin"),
        ({"d50": "100", "layer": "1000"}, "ofs_placement_stone_unstable"),
        ({"scheduled": "2026-01-09"}, "ofs_placement_before_installed"),
    ]
    for index, (over, code) in enumerate(cases):
        assert err(seeded, ROCK.format(**_rock_fields(f"ROCK-X{index}", **over))) == code, over


def test_rock_needs_active_foundation(seeded: Runner) -> None:
    add_foundation(seeded)
    assert err(seeded, ROCK.format(**_rock_fields("ROCK-01"))) == ("ofs_foundation_not_active")
    ok(
        seeded,
        "ofsfdn status FDN-01 active --on 2026-01-15",
        actor="chief.engineer",
    )
    add_rock(seeded)
    ok(seeded, "ofsfdn status FDN-01 suspended --on 2026-06-01")
    assert (
        err(seeded, "ofsrock status ROCK-01 placing --on 2026-07-01") == "ofs_foundation_not_active"
    )
    # A planned campaign may be voided; closure dates are checked.
    ok(seeded, "ofsfdn status FDN-01 active --on 2026-06-02")
    ok(seeded, "ofsrock status ROCK-01 placing --on 2026-07-01")
    assert (
        err(
            seeded,
            "ofsrock status ROCK-01 aborted --on 2026-06-30",
            actor="chief.engineer",
        )
        == "ofs_placement_closed_before_scheduled"
    )
    aborted = ok(
        seeded,
        "ofsrock status ROCK-01 aborted --on 2026-07-03",
        actor="chief.engineer",
    )["ofs_rock_placement"]
    assert aborted["status"] == "aborted"


def test_cable_protection_lifecycle(seeded: Runner) -> None:
    active_foundation(seeded)
    cable = add_cable(seeded)
    assert cable["status"] == "planned"
    assert cable["installed_on"] is None
    assert cable["burial_grade"] == "buried"
    assert cable["length_ratio_bp"] == 15000
    assert cable["length_m"] == "30.000"
    assert (
        err(seeded, "ofscable status CAB-01 installed --on 2026-01-09")
        == "ofs_cable_before_foundation"
    )
    installed = ok(seeded, "ofscable status CAB-01 installed --on 2026-02-01")[
        "ofs_cable_protection"
    ]
    assert installed["installed_on"] == "2026-02-01"
    assert err(seeded, "ofscable status CAB-01 verified --on 2026-02-03") == "segregation_of_duties"
    assert (
        err(
            seeded,
            "ofscable status CAB-01 verified --on 2026-01-31",
            actor="chief.engineer",
        )
        == "ofs_cable_verified_before_installed"
    )
    verified = ok(
        seeded,
        "ofscable status CAB-01 verified --on 2026-02-03",
        actor="chief.engineer",
    )["ofs_cable_protection"]
    assert verified["status"] == "verified"
    foundation = ok(seeded, "ofsfdn show FDN-01")["ofs_foundation"]
    assert foundation["cable_protections"] == 1
    assert foundation["verified_cables"] == 1
    assert ok(seeded, "ofscable list --foundation FDN-01")["count"] == 1
    assert ok(seeded, "ofscable list --kind shells")["count"] == 0
    assert ok(seeded, "ofscable list --cable-ref ARR-1")["count"] == 1
    assert (
        err(seeded, "ofscable status CAB-01 removed --on 2026-01-31")
        == "ofs_cable_removed_before_installed"
    )
    removed = ok(seeded, "ofscable status CAB-01 removed --on 2026-09-01")["ofs_cable_protection"]
    assert removed["status"] == "removed"
    # Removal frees the guard slot for a replacement mattress.
    replacement = add_cable(seeded, "CAB-02")
    assert replacement["status"] == "planned"


def test_cable_gates(seeded: Runner) -> None:
    active_foundation(seeded)
    cases = [
        ({"length": "999"}, "ofs_length_milli_m_out_of_range"),
        ({"burial": "4001"}, "ofs_burial_milli_m_out_of_range"),
        (
            {"kind": "split_pipe", "burial": "100"},
            "ofs_cable_split_pipe_burial",
        ),
        (
            {"kind": "rock_berm", "burial": "0"},
            "ofs_cable_berm_burial_missing",
        ),
    ]
    for index, (over, code) in enumerate(cases):
        assert err(seeded, CABLE.format(**_cable_fields(f"CAB-X{index}", **over))) == code, over
    pipe = add_cable(seeded, "CAB-P", kind="split_pipe", burial="0")
    assert pipe["burial_grade"] == "exposed"
    add_cable(seeded)
    assert err(seeded, CABLE.format(**_cable_fields("CAB-02"))) == "ofs_cable_duplicate_guard"
    # A second kind on the same cable is a second guard, allowed.
    berm = add_cable(seeded, "CAB-03", kind="rock_berm", burial="1200")
    assert berm["burial_grade"] == "buried"


def test_retirement_blockers(seeded: Runner) -> None:
    active_foundation(seeded)
    add_survey(seeded)
    assert (
        err(
            seeded,
            "ofsfdn status FDN-01 retired --on 2026-08-01",
            actor="chief.engineer",
        )
        == "ofs_foundation_surveys_unverified"
    )
    ok(
        seeded,
        "ofssurvey status SUR-01 verified --on 2026-06-02",
        actor="chief.engineer",
    )
    add_cable(seeded)
    ok(seeded, "ofscable status CAB-01 installed --on 2026-02-01")
    assert (
        err(
            seeded,
            "ofsfdn status FDN-01 retired --on 2026-08-01",
            actor="chief.engineer",
        )
        == "ofs_foundation_cables_unverified"
    )
    ok(
        seeded,
        "ofscable status CAB-01 verified --on 2026-02-03",
        actor="chief.engineer",
    )
    add_rock(seeded)
    ok(seeded, "ofsrock status ROCK-01 placing --on 2026-07-01")
    assert (
        err(
            seeded,
            "ofsfdn status FDN-01 retired --on 2026-08-01",
            actor="chief.engineer",
        )
        == "ofs_foundation_placement_placing"
    )
    ok(
        seeded,
        "ofsrock status ROCK-01 completed --on 2026-07-05",
        actor="chief.engineer",
    )
    retired = ok(
        seeded,
        "ofsfdn status FDN-01 retired --on 2026-08-01",
        actor="chief.engineer",
    )["ofs_foundation"]
    assert retired["status"] == "retired"


def test_export_carries_ofs_tables(seeded: Runner, tmp_path: Path) -> None:
    active_foundation(seeded)
    verified_survey(seeded)
    add_rock(seeded)
    verified_cable(seeded)
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    tables = document["tables"]
    expected = {
        "ofs_foundations": ["FDN-01"],
        "ofs_surveys": ["SUR-01"],
        "ofs_rock_placements": ["ROCK-01"],
        "ofs_cable_protections": ["CAB-01"],
    }
    for table, codes in expected.items():
        assert [row["code"] for row in tables[table]] == codes, table
