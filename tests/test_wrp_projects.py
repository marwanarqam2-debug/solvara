"""Wind repowering projects and turbines: envelope, geometry, gates."""

from __future__ import annotations

from tests.conftest import Runner, err, ok

PROJECT = (
    "wrpproj add {code} --site SITE-01 --name RidgeRepower"
    " --grid-export-cap-kw {cap} --baseline-annual-kwh {baseline}"
    " --target-annual-kwh {target} --starts-on {starts}"
    " --target-cod-on {cod}{permit}"
)
TURBINE = (
    "wrpturb add {code} --project {project} --role {role} --model {model}"
    " --rated-kw {rated} --rotor-m {rotor} --hub-m {hub}"
    " --foundation {foundation}"
)


def _project_fields(**over: str) -> dict[str, str]:
    fields = {
        "code": "WRP-01",
        "cap": "12000",
        "baseline": "18000000",
        "target": "32000000",
        "starts": "2026-03-01",
        "cod": "2026-12-01",
        "permit": " --permit-ref PERMIT-77",
    }
    fields.update(over)
    return fields


def add_project(run: Runner, code: str = "WRP-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, PROJECT.format(**_project_fields(code=code, **over)))["wrp_project"]


def _turbine_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "project": "WRP-01",
        "role": "old",
        "model": "V66",
        "rated": "1650",
        "rotor": "66",
        "hub": "67",
        "foundation": "existing",
    }
    fields.update(over)
    return fields


def add_turbine(run: Runner, code: str, **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, TURBINE.format(**_turbine_fields(code, **over)))["wrp_turbine"]


def add_new(run: Runner, code: str, **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "role": "new",
        "model": "V162",
        "rated": "6000",
        "rotor": "162",
        "hub": "119",
        "foundation": "extended",
    }
    fields.update(over)
    return add_turbine(run, code, **fields)


def layout(run: Runner) -> None:
    """Three 1.65 MW old turbines replaced by two 6 MW new ones."""
    add_project(run)
    for code in ("OLD-01", "OLD-02", "OLD-03"):
        add_turbine(run, code)
    for code in ("NEW-01", "NEW-02"):
        add_new(run, code)


def test_project_derivations_from_layout(seeded: Runner) -> None:
    layout(seeded)
    project = ok(seeded, "wrpproj show WRP-01")["wrp_project"]
    assert project["status"] == "draft" and project["site"] == "SITE-01"
    assert project["old_turbines"] == 3 and project["new_turbines"] == 2
    assert project["count_reduction"] == 1
    assert project["old_capacity_w"] == 4_950_000
    assert project["new_capacity_w"] == 12_000_000
    assert project["capacity_uplift_bp"] == 24242
    assert project["grid_headroom_w"] == 0 and project["grid_claimed_bp"] == 10000
    assert project["energy_uplift_bp"] == 17778
    assert project["baseline_cf_bp"] == 4151 and project["target_cf_bp"] == 3044
    listed = ok(seeded, "wrpproj list --site SITE-01 --status draft")
    assert [row["code"] for row in listed["wrp_projects"]] == ["WRP-01"]
    assert err(seeded, "wrpproj show WRP-99") == "wrp_project_not_found"
    turbines = ok(seeded, "wrpturb list --project WRP-01 --role new")
    assert [row["code"] for row in turbines["wrp_turbines"]] == ["NEW-01", "NEW-02"]


def test_project_envelope_guards(seeded: Runner) -> None:
    cases = [
        ({"target": "18000000"}, "wrp_target_not_above_baseline"),
        # 12 MW cap carries at most 105,120,000 kWh in a year.
        ({"target": "105120001"}, "wrp_target_above_grid_cap"),
        ({"cod": "2026-03-01"}, "wrp_cod_not_after_start"),
    ]
    for over, code in cases:
        assert err(seeded, PROJECT.format(**_project_fields(**over))) == code


def test_turbine_geometry_and_specific_power(seeded: Runner) -> None:
    add_project(seeded)
    old = add_turbine(seeded, "OLD-01")
    assert old["tip_height_milli_m"] == 100_000
    assert old["blade_clearance_milli_m"] == 34_000
    assert old["specific_power_milli_w_m2"] == 482_288
    new = add_new(seeded, "NEW-01")
    assert new["tip_height_milli_m"] == 200_000
    assert new["specific_power_milli_w_m2"] == 291_093
    cases = [
        ({"foundation": "new"}, "wrp_foundation_role_mismatch"),
        ({"hub": "35"}, "wrp_blade_clearance_too_low"),
        # 6 MW on a 66 m rotor is far past any real specific power.
        ({"rated": "6000"}, "wrp_specific_power_out_of_band"),
        ({"rated": "100"}, "wrp_specific_power_out_of_band"),
    ]
    for over, code in cases:
        fields = _turbine_fields("OLD-02", **over)
        assert err(seeded, TURBINE.format(**fields)) == code


def test_new_layout_may_not_claim_past_grid_cap(seeded: Runner) -> None:
    add_project(seeded)
    add_new(seeded, "NEW-01")
    add_new(seeded, "NEW-02")
    fields = _turbine_fields(
        "NEW-03",
        role="new",
        model="V162",
        rated="6000",
        rotor="162",
        hub="119",
        foundation="new",
    )
    assert err(seeded, TURBINE.format(**fields)) == "wrp_new_layout_above_grid_cap"


def test_approval_gates_and_layout_lock(seeded: Runner) -> None:
    add_project(seeded, permit="")
    add_turbine(seeded, "OLD-01")
    add_new(seeded, "NEW-01")
    approve = "wrpproj status WRP-01 approved --on 2026-02-15"
    # The drafter may not approve their own project.
    assert err(seeded, approve) == "segregation_of_duties"
    assert err(seeded, approve, actor="chief.engineer") == "wrp_permit_ref_missing"


def test_approval_needs_uplift_then_locks_layout(seeded: Runner) -> None:
    add_project(seeded)
    approve = "wrpproj status WRP-01 approved --on 2026-02-15"
    assert err(seeded, approve, actor="chief.engineer") == "wrp_layout_incomplete"
    add_turbine(seeded, "OLD-01", rated="1650")
    add_turbine(seeded, "OLD-02")
    add_turbine(seeded, "OLD-03")
    add_turbine(seeded, "OLD-04")
    add_new(seeded, "NEW-01", rated="6000")
    # 6 MW new does not beat 6.6 MW old.
    assert err(seeded, approve, actor="chief.engineer") == "wrp_no_capacity_uplift"
    add_new(seeded, "NEW-02")
    project = ok(seeded, approve, actor="chief.engineer")["wrp_project"]
    assert project["status"] == "approved"
    assert project["approved_by"] == "chief.engineer"
    fields = _turbine_fields("OLD-05")
    assert err(seeded, TURBINE.format(**fields)) == "wrp_layout_locked"
    assert err(seeded, "wrpturb status OLD-01 void") == "wrp_layout_locked"
    # Turbine events are driven by works, never typed directly.
    assert err(seeded, "wrpturb status OLD-01 removed") == "wrp_turbine_event_via_work"


def test_void_planned_turbine_while_draft(seeded: Runner) -> None:
    add_project(seeded)
    add_turbine(seeded, "OLD-01")
    add_turbine(seeded, "OLD-02")
    voided = ok(seeded, "wrpturb status OLD-02 void")["wrp_turbine"]
    assert voided["status"] == "void"
    project = ok(seeded, "wrpproj show WRP-01")["wrp_project"]
    assert project["old_turbines"] == 1 and project["old_capacity_w"] == 1_650_000
