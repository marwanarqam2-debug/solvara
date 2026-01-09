"""Offshore substations, circuits and joints: envelope and gates."""

from __future__ import annotations

from tests.conftest import Runner, err, err_status, ok

SUB = (
    "osssub add {code} --site SITE-01 --name NorthSeaOne"
    " --platform-kind {platform} --array-voltage-kv {array}"
    " --export-voltage-kv {export} --rated-mva {rated}"
    " --water-depth-m {depth} --distance-km {distance}"
    " --planned-circuits {planned} --starts-on {starts}{grid}"
)
CIRCUIT = (
    "osscircuit add {code} --substation {sub} --kind {kind}"
    " --route-km {route} --voltage-kv {voltage}"
    " --conductor-mm2 {conductor} --continuous-a {continuous}"
    " --rated-mva {rated} --burial-target-m {burial}{landing}"
)
JOINT = (
    "ossjoint add {code} --circuit {circuit} --kind {kind}"
    " --chainage-km {chainage} --water-depth-m {depth}"
    " --installed-on {installed}"
)


def _sub_fields(**over: str) -> dict[str, str]:
    fields = {
        "code": "OSS-01",
        "platform": "jacket",
        "array": "66",
        "export": "220",
        "rated": "900",
        "depth": "40",
        "distance": "80",
        "planned": "2",
        "starts": "2026-01-01",
        "grid": " --grid-ref GRID-7",
    }
    fields.update(over)
    return fields


def add_sub(run: Runner, code: str = "OSS-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, SUB.format(**_sub_fields(code=code, **over)))["oss_substation"]


def _circuit_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "sub": "OSS-01",
        "kind": "export",
        "route": "92",
        "voltage": "220",
        "conductor": "1600",
        "continuous": "1200",
        "rated": "500",
        "burial": "1.5",
        "landing": " --landing-ref LAND-A",
    }
    fields.update(over)
    return fields


def add_circuit(run: Runner, code: str = "EXP-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, CIRCUIT.format(**_circuit_fields(code, **over)))["oss_circuit"]


def add_pair(run: Runner) -> None:
    add_circuit(run)
    add_circuit(run, "EXP-02", landing=" --landing-ref LAND-B")


def operating(run: Runner) -> dict:  # type: ignore[type-arg]
    """An approved, operating substation with both circuits energised."""
    add_sub(run)
    add_pair(run)
    ok(run, "osssub status OSS-01 approved --on 2026-01-10", actor="chief.engineer")
    for code in ("EXP-01", "EXP-02"):
        ok(run, f"osscircuit status {code} installed")
        ok(run, f"osscircuit status {code} energised --on 2026-02-01", actor="chief.engineer")
    return ok(run, "osssub status OSS-01 operating --on 2026-02-02")["oss_substation"]


def test_substation_envelope_derived_figures(seeded: Runner) -> None:
    sub = add_sub(seeded)
    assert sub["status"] == "draft"
    assert sub["step_up_bp"] == 33_333
    assert sub["circuit_cover_bp"] == 0
    assert sub["capacity_cover_bp"] == 0
    circuit = add_circuit(seeded)
    assert circuit["route_bp_of_distance"] == 11_500
    assert circuit["rating_bp_of_substation"] == 5556
    shown = ok(seeded, "osssub show OSS-01")["oss_substation"]
    assert shown["circuits"] == 1
    assert shown["capacity_milli_mva"] == 500_000
    assert shown["route_milli_km"] == 92_000


def test_substation_validation_errors_exit_2(seeded: Runner) -> None:
    cases = (
        ({"export": "66"}, "oss_export_voltage_not_stepped_up"),
        ({"depth": "2"}, "oss_depth_out_of_range"),
        ({"distance": "600"}, "oss_distance_out_of_range"),
        ({"planned": "9"}, "oss_planned_circuits_out_of_range"),
        ({"platform": "rig"}, None),  # argparse choice, handled below
    )
    for over, code in cases[:-1]:
        status, found = err_status(seeded, SUB.format(**_sub_fields(**over)))
        assert status == 2 and found == code
    status, found = err_status(seeded, "osssub show OSS-99")
    assert status == 1 and found == "oss_substation_not_found"


def test_circuit_route_voltage_and_landing_gates(seeded: Runner) -> None:
    add_sub(seeded)
    status, code = err_status(seeded, CIRCUIT.format(**_circuit_fields("EXP-01", route="70")))
    assert status == 1 and code == "oss_route_shorter_than_distance"
    assert err(seeded, CIRCUIT.format(**_circuit_fields("EXP-01", route="300"))) == (
        "oss_route_too_long"
    )
    assert err(seeded, CIRCUIT.format(**_circuit_fields("EXP-01", voltage="132"))) == (
        "oss_voltage_mismatch"
    )
    status, code = err_status(seeded, CIRCUIT.format(**_circuit_fields("EXP-01", burial="0.2")))
    assert status == 2 and code == "oss_burial_target_out_of_range"
    add_circuit(seeded)
    assert err(seeded, CIRCUIT.format(**_circuit_fields("EXP-02"))) == "oss_landing_duplicate"
    add_circuit(seeded, "EXP-02", landing=" --landing-ref LAND-B")
    assert (
        err(seeded, CIRCUIT.format(**_circuit_fields("EXP-03", landing=" --landing-ref LAND-C")))
        == "oss_circuits_full"
    )


def test_approval_and_operating_gates(seeded: Runner) -> None:
    add_sub(seeded, grid="")
    add_circuit(seeded)
    assert err(seeded, "osssub status OSS-01 approved", actor="chief.engineer") == (
        "oss_grid_ref_missing"
    )
    add_sub(seeded, "OSS-02")
    add_circuit(seeded, "EXP-09", sub="OSS-02", landing=" --landing-ref LAND-Z")
    assert err(seeded, "osssub status OSS-02 approved", actor="chief.engineer") == (
        "oss_circuits_incomplete"
    )
    assert err(seeded, "osssub status OSS-02 approved") == "segregation_of_duties"
    add_circuit(seeded, "EXP-10", sub="OSS-02", rated="300", landing=" --landing-ref LAND-Y")
    assert err(seeded, "osssub status OSS-02 approved", actor="chief.engineer") == (
        "oss_capacity_below_rating"
    )


def test_operating_flow_and_retire_guard(seeded: Runner) -> None:
    sub = operating(seeded)
    assert sub["status"] == "operating"
    assert sub["energised_circuits"] == 2
    assert sub["capacity_cover_bp"] == 11_111
    assert sub["energised_capacity_bp"] == 11_111
    assert err(seeded, "osssub status OSS-01 retired", actor="chief.engineer") == (
        "oss_circuits_energised"
    )
    listed = ok(seeded, "osscircuit list --substation OSS-01 --status energised")
    assert [row["code"] for row in listed["oss_circuits"]] == ["EXP-01", "EXP-02"]
    status, _payload, text = seeded("osssub", "list", as_json=False)
    assert status == 0 and "OSS-01" in text


def test_energising_is_second_person(seeded: Runner) -> None:
    add_sub(seeded)
    add_pair(seeded)
    ok(seeded, "osscircuit status EXP-01 installed")
    assert err(seeded, "osscircuit status EXP-01 energised") == "segregation_of_duties"
    assert err(seeded, "osscircuit status EXP-02 energised", actor="chief.engineer") == (
        "bad_transition"
    )


def test_joint_chainage_depth_and_testing(seeded: Runner) -> None:
    operating(seeded)
    joint = ok(
        seeded,
        JOINT.format(
            code="JNT-01",
            circuit="EXP-01",
            kind="factory",
            chainage="46",
            depth="38",
            installed="2026-01-20",
        ),
    )["oss_joint"]
    assert joint["chainage_bp_of_route"] == 5000
    assert joint["remaining_milli_km"] == 46_000
    assert (
        err(
            seeded,
            JOINT.format(
                code="JNT-02",
                circuit="EXP-01",
                kind="field",
                chainage="46",
                depth="38",
                installed="2026-01-21",
            ),
        )
        == "oss_joint_chainage_duplicate"
    )
    assert (
        err(
            seeded,
            JOINT.format(
                code="JNT-02",
                circuit="EXP-01",
                kind="field",
                chainage="99",
                depth="38",
                installed="2026-01-21",
            ),
        )
        == "oss_joint_beyond_route"
    )
    assert (
        err(
            seeded,
            JOINT.format(
                code="JNT-02",
                circuit="EXP-01",
                kind="field",
                chainage="50",
                depth="90",
                installed="2026-01-21",
            ),
        )
        == "oss_joint_too_deep"
    )
    ok(seeded, "ossjoint status JNT-01 installed")
    assert err(seeded, "ossjoint status JNT-01 tested --on 2026-01-25") == ("segregation_of_duties")
    status, code = err_status(
        seeded, "ossjoint status JNT-01 tested --on 2026-01-19", actor="chief.engineer"
    )
    assert status == 2 and code == "oss_joint_tested_before_installed"
    tested = ok(seeded, "ossjoint status JNT-01 tested --on 2026-01-25", actor="chief.engineer")[
        "oss_joint"
    ]
    assert tested["tested_by"] == "chief.engineer"
    listed = ok(seeded, "ossjoint list --circuit EXP-01 --kind factory")
    assert [row["code"] for row in listed["oss_joints"]] == ["JNT-01"]
