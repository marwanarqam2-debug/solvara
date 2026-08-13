"""Ammonia terminals, storage spheres and loading calls.

The envelope gates: transfer-mode berth and loading-rate
caps, storage per berth, role purity floor and water
ceiling, one live terminal reference per corridor,
second-person approval, sphere grade and result derived
against the terminal's promises, off-spec spheres refused
approval, and calls deriving loading rate and A-D grade
under exact sphere-remaining and sphere-purity gates.
Safety checks and the terminal report live in
``test_nh3_reports``.
"""

from __future__ import annotations

from tests.conftest import Runner, err_status, ok

TERMINAL = (
    "nh3terminal add {code} --site {site} --corridor-ref {corridor}"
    " --terminal-ref {ref} --role {role}"
    " --transfer-mode {mode} --commissioned-on {commissioned}"
    " --berth-count {berths} --storage-capacity-tonnes {storage}"
    " --max-loading-rate-tph {rate} --max-turnaround-hours {turnaround}"
    " --min-purity-bp {purity} --max-water-ppm {water}"
)
SPHERE = (
    "nh3sphere add {code} --terminal {terminal} --sphere-ref {ref}"
    " --filled-on {filled} --capacity-tonnes {capacity}"
    " --inventory-tonnes {inventory} --purity-bp {purity}"
    " --water-ppm {water}"
)
CALL = (
    "nh3call add {code} --terminal {terminal} --sphere {sphere}"
    " --call-ref {ref} --loaded-on {loaded}"
    " --loaded-tonnes {tonnes} --duration-hours-milli {duration}"
    " --purity-bp {purity} --water-ppm {water}"
)


def _terminal_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "site": "SITE-01",
        "corridor": "C1",
        "ref": f"T-{code}",
        "role": "export",
        "mode": "marine_arm",
        "commissioned": "2027-01-01",
        "berths": "2",
        "storage": "40000",
        "rate": "2000",
        "turnaround": "48",
        "purity": "9950",
        "water": "200",
    }
    fields.update(over)
    return fields


def add_terminal(run: Runner, code: str = "TM-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, TERMINAL.format(**_terminal_fields(code, **over)))["nh3_terminal"]


def active_terminal(run: Runner, code: str = "TM-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_terminal(run, code, **over)
    return ok(run, f"nh3terminal status {code} active --on 2027-01-02", actor="qa.lead")[
        "nh3_terminal"
    ]


def _sphere_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "terminal": "TM-01",
        "ref": f"SP-{code}",
        "filled": "2027-01-03",
        "capacity": "20000",
        "inventory": "15000",
        "purity": "9990",
        "water": "50",
    }
    fields.update(over)
    return fields


def add_sphere(run: Runner, code: str = "SP-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, SPHERE.format(**_sphere_fields(code, **over)))["nh3_sphere"]


def approved_sphere(run: Runner, code: str = "SP-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_sphere(run, code, **over)
    return ok(run, f"nh3sphere status {code} approved --on 2027-01-04", actor="qa.lead")[
        "nh3_sphere"
    ]


def _call_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "terminal": "TM-01",
        "sphere": "SP-01",
        "ref": f"V-{code}",
        "loaded": "2027-01-10",
        "tonnes": "10000",
        "duration": "5500",
        "purity": "9985",
        "water": "80",
    }
    fields.update(over)
    return fields


def add_call(run: Runner, code: str = "CA-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, CALL.format(**_call_fields(code, **over)))["nh3_call"]


def test_terminal_envelope_caps_and_floors(seeded: Runner) -> None:
    terminal = add_terminal(seeded)
    assert terminal["status"] == "draft" and terminal["approved_by"] is None
    cases = [
        ({"berths": "5", "storage": "40000"}, "nh3_berths_above_mode"),
        (
            {"mode": "flexible_hose", "berths": "3", "rate": "1000"},
            "nh3_berths_above_mode",
        ),
        ({"rate": "3001"}, "nh3_rate_above_mode"),
        ({"mode": "flexible_hose", "rate": "1201"}, "nh3_rate_above_mode"),
        ({"berths": "4", "storage": "19999"}, "nh3_storage_below_berths"),
        ({"purity": "9899"}, "nh3_purity_floor_too_low"),
        ({"role": "import", "purity": "9799"}, "nh3_purity_floor_too_low"),
        ({"water": "301"}, "nh3_water_ceiling_too_high"),
        ({"role": "import", "water": "501"}, "nh3_water_ceiling_too_high"),
        ({"berths": "0"}, "nh3_berth_count_out_of_range"),
        ({"purity": "10001"}, "nh3_min_purity_bp_out_of_range"),
    ]
    for index, (over, code) in enumerate(cases):
        status, error = err_status(
            seeded, TERMINAL.format(**_terminal_fields(f"TM-X{index}", **over))
        )
        assert status == 2 and error == code, over
    # One live terminal reference per corridor per site.
    status, error = err_status(seeded, TERMINAL.format(**_terminal_fields("TM-02", ref="T-TM-01")))
    assert status == 1 and error == "nh3_terminal_duplicate_ref"


def test_terminal_approval_and_retirement_second_person(seeded: Runner) -> None:
    add_terminal(seeded)
    # The registrar may not approve their own terminal.
    status, _ = err_status(seeded, "nh3terminal status TM-01 active --on 2027-01-02")
    assert status == 1
    active = ok(seeded, "nh3terminal status TM-01 active --on 2027-01-02", actor="qa.lead")[
        "nh3_terminal"
    ]
    assert active["approved_by"] == "qa.lead" and active["status"] == "active"
    approved_sphere(seeded)
    # An approved sphere blocks retirement.
    status, error = err_status(
        seeded, "nh3terminal status TM-01 retired --on 2027-02-01", actor="qa.lead"
    )
    assert status == 1 and error == "nh3_terminal_spheres_approved"
    # Quarantine needs a second person and no drawn cargo.
    status, _ = err_status(seeded, "nh3sphere status SP-01 quarantined --on 2027-02-01")
    assert status == 1
    ok(seeded, "nh3sphere status SP-01 quarantined --on 2027-02-01", actor="qa.lead")
    retired = ok(seeded, "nh3terminal status TM-01 retired --on 2027-02-02", actor="qa.lead")[
        "nh3_terminal"
    ]
    assert retired["status"] == "retired" and retired["retired_by"] == "qa.lead"


def test_sphere_grade_result_and_approval_gates(seeded: Runner) -> None:
    active_terminal(seeded)
    sphere = add_sphere(seeded)
    assert sphere["grade"] == "premium" and sphere["result"] == "pass"
    assert sphere["remaining_tonnes"] == 15000 and sphere["fill_bp"] == 7500
    standard = add_sphere(seeded, "SP-02", purity="9960", water="250")
    assert standard["grade"] == "standard" and standard["result"] == "fail"
    # A standard sphere failing the terminal water ceiling
    # may not be approved, even by a second person.
    status, error = err_status(
        seeded, "nh3sphere status SP-02 approved --on 2027-01-04", actor="qa.lead"
    )
    assert status == 1 and error == "nh3_sphere_not_approvable"
    off_spec = add_sphere(seeded, "SP-03", purity="9900", water="50")
    assert off_spec["grade"] == "off_spec"
    cases = [
        ({"inventory": "20001"}, "nh3_sphere_overfilled"),
        ({"capacity": "40001", "inventory": "1"}, "nh3_sphere_above_storage"),
        ({"filled": "2026-12-31"}, "nh3_sphere_before_terminal"),
        ({"purity": "8999"}, "nh3_purity_bp_out_of_range"),
    ]
    for index, (over, code) in enumerate(cases):
        status, error = err_status(seeded, SPHERE.format(**_sphere_fields(f"SP-X{index}", **over)))
        assert status == 2 and error == code, over
    status, error = err_status(seeded, SPHERE.format(**_sphere_fields("SP-04", ref="SP-SP-01")))
    assert status == 1 and error == "nh3_sphere_duplicate_ref"


def test_call_derived_grade_and_exact_gates(seeded: Runner) -> None:
    active_terminal(seeded)
    approved_sphere(seeded)
    call = add_call(seeded)
    # 10000 t in 5.5 h is 1818.182 t/h: inside the 2000
    # ceiling and above nine-tenths of it, so grade A.
    assert call["loading_rate_tph_milli"] == 1818182
    assert call["loading_grade"] == "A" and call["result"] == "pass"
    sphere = ok(seeded, "nh3sphere show SP-01")["nh3_sphere"]
    assert sphere["drawn_tonnes"] == 10000 and sphere["remaining_tonnes"] == 5000
    # The same tonne is never loaded twice.
    status, error = err_status(seeded, CALL.format(**_call_fields("CA-02", tonnes="5001")))
    assert status == 1 and error == "nh3_call_above_remaining"
    # Manifold purity may not beat the sphere assay.
    status, error = err_status(seeded, CALL.format(**_call_fields("CA-03", purity="9991")))
    assert status == 2 and error == "nh3_call_purity_above_sphere"
    # A slow, wet load records but fails every promise it breaks.
    slow = add_call(seeded, "CA-04", tonnes="1000", duration="40000", water="400")
    assert slow["loading_grade"] == "D" and slow["result"] == "fail"
    # Verification is second-person and not before the call.
    status, _ = err_status(seeded, "nh3call status CA-01 verified --on 2027-01-11")
    assert status == 1
    status, error = err_status(
        seeded, "nh3call status CA-01 verified --on 2027-01-09", actor="qa.lead"
    )
    assert status == 2 and error == "nh3_call_verified_before_call"
    verified = ok(seeded, "nh3call status CA-01 verified --on 2027-01-11", actor="qa.lead")[
        "nh3_call"
    ]
    assert verified["verified_by"] == "qa.lead"
    terminal = ok(seeded, "nh3terminal show TM-01")["nh3_terminal"]
    assert terminal["verified_loaded_tonnes"] == 10000 and terminal["failed_calls"] == 1


def test_call_needs_active_terminal_and_approved_sphere(seeded: Runner) -> None:
    add_terminal(seeded)
    add_sphere(seeded)
    status, error = err_status(seeded, CALL.format(**_call_fields("CA-01")))
    assert status == 1 and error == "nh3_terminal_not_active"
    ok(seeded, "nh3terminal status TM-01 active --on 2027-01-02", actor="qa.lead")
    status, error = err_status(seeded, CALL.format(**_call_fields("CA-01")))
    assert status == 1 and error == "nh3_sphere_not_approved"
    listed = ok(seeded, "nh3terminal list --role export")["nh3_terminals"]
    assert [row["code"] for row in listed] == ["TM-01"]
    status, error = err_status(seeded, "nh3terminal show TM-99")
    assert status == 1 and error == "nh3_terminal_not_found"
