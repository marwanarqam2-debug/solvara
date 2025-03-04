"""WEC device envelope, approval gates and mooring station-keeping."""

from __future__ import annotations

from tests.conftest import Runner, err_status, ok

DEVICE = (
    "wecdevice add {code} --site SITE-01 --device-type {dtype}"
    " --array-ref {array} --position-ref {position}"
    " --rated-kw {rated} --capture-width-tenths-m {capture}"
    " --water-depth-m {depth} --operating-hs-tenths {operating}"
    " --survival-hs-tenths {survival} --commissioned-on {commissioned}"
)
MOORING = (
    "wecmooring add {code} --device {device} --line-ref {line}"
    " --line-type {ltype} --anchor-type {anchor}"
    " --design-load-kn {design} --pretension-kn {pretension}"
    " --planned-on {planned} --inspection-due-on {due}"
)
PTO = (
    "wecpto add {code} --device {device} --pto-type {ptype}"
    " --rated-pressure-bar {rated} --relief-pressure-bar {relief}"
    " --commissioned-on {commissioned}{extra}"
)


def _device_fields(**over: str) -> dict[str, str]:
    fields = {
        "code": "WEC-01",
        "dtype": "point_absorber",
        "array": "ARRAY-A",
        "position": "POS-01",
        "rated": "750",
        "capture": "120",
        "depth": "60",
        "operating": "40",
        "survival": "90",
        "commissioned": "2025-01-01",
    }
    fields.update(over)
    return fields


def add_device(run: Runner, code: str = "WEC-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, DEVICE.format(**_device_fields(code=code, **over)))["wec_device"]


def _mooring_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "device": "WEC-01",
        "line": "LEG-1",
        "ltype": "chain",
        "anchor": "drag",
        "design": "3000",
        "pretension": "800",
        "planned": "2025-01-03",
        "due": "2026-01-03",
    }
    fields.update(over)
    return fields


def add_mooring(run: Runner, code: str = "MOOR-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, MOORING.format(**_mooring_fields(code, **over)))["wec_mooring"]


def installed_mooring(run: Runner, code: str = "MOOR-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_mooring(run, code, **over)
    return ok(
        run,
        f"wecmooring status {code} installed --on 2025-01-04",
        actor="chief.engineer",
    )["wec_mooring"]


def _pto_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "device": "WEC-01",
        "ptype": "hydraulic",
        "rated": "250",
        "relief": "300",
        "commissioned": "2025-01-05",
        "extra": " --fluid-ref HYD-ISO46 --accumulator-litres 800",
    }
    fields.update(over)
    return fields


def add_pto(run: Runner, code: str = "PTO-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, PTO.format(**_pto_fields(code, **over)))["wec_pto_system"]


def active_pto(run: Runner, code: str = "PTO-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_pto(run, code, **over)
    return ok(
        run,
        f"wecpto status {code} active --on 2025-01-06",
        actor="chief.engineer",
    )["wec_pto_system"]


def active_device(run: Runner) -> dict:  # type: ignore[type-arg]
    add_device(run)
    installed_mooring(run)
    active_pto(run)
    return ok(
        run,
        "wecdevice status WEC-01 active --on 2025-01-07",
        actor="chief.engineer",
    )["wec_device"]


def test_device_envelope_and_derived_figures(seeded: Runner) -> None:
    device = add_device(seeded)
    assert device["status"] == "draft"
    assert device["site"] == "SITE-01"
    assert device["installed_moorings"] == 0
    assert device["active_pto_systems"] == 0
    assert device["latest_efficiency_bp"] is None
    assert device["survival_margin_tenths"] == 50
    assert device["rated_kw_per_capture_m"] == 62
    assert device["worst_survival_hs_tenths"] == 0


def test_device_validation_bands(seeded: Runner) -> None:
    cases = [
        ({"rated": "5"}, "wec_rated_kw_out_of_range"),
        ({"rated": "6000"}, "wec_rated_kw_out_of_range"),
        ({"capture": "5"}, "wec_capture_width_out_of_range"),
        ({"depth": "2"}, "wec_water_depth_out_of_range"),
        ({"depth": "400"}, "wec_water_depth_out_of_range"),
        ({"operating": "2"}, "wec_operating_hs_out_of_range"),
        ({"survival": "300"}, "wec_survival_hs_out_of_range"),
        ({"operating": "80", "survival": "80"}, "wec_survival_not_above_operating"),
        ({"operating": "70", "survival": "60"}, "wec_survival_not_above_operating"),
    ]
    for over, code in cases:
        status, found = err_status(seeded, DEVICE.format(**_device_fields(**over)))
        assert (status, found) == (2, code), over


def test_device_position_occupied_and_freed_by_retirement(
    seeded: Runner,
) -> None:
    add_device(seeded)
    status, code = err_status(seeded, DEVICE.format(**_device_fields(code="WEC-02")))
    assert (status, code) == (1, "wec_position_occupied")
    # A neighbouring position in the same array is a second hull.
    other = add_device(seeded, code="WEC-03", position="POS-02")
    assert other["position_ref"] == "POS-02"
    # Retiring the draft frees its position for a replacement.
    ok(
        seeded,
        "wecdevice status WEC-01 retired --on 2025-02-01",
        actor="chief.engineer",
    )
    replacement = add_device(seeded, code="WEC-04")
    assert replacement["position_ref"] == "POS-01"


def test_device_approval_needs_mooring_pto_and_second_person(
    seeded: Runner,
) -> None:
    add_device(seeded)
    # Same actor cannot approve their own draft.
    status, _code = err_status(seeded, "wecdevice status WEC-01 active --on 2025-01-02")
    assert status == 1
    # Second person, but nothing moors the hull yet.
    status, code = err_status(
        seeded,
        "wecdevice status WEC-01 active --on 2025-01-02",
        actor="chief.engineer",
    )
    assert (status, code) == (1, "wec_no_installed_mooring")
    installed_mooring(seeded)
    # Moored, but nothing converts the motion yet.
    status, code = err_status(
        seeded,
        "wecdevice status WEC-01 active --on 2025-01-05",
        actor="chief.engineer",
    )
    assert (status, code) == (1, "wec_no_active_pto")
    active_pto(seeded)
    device = ok(
        seeded,
        "wecdevice status WEC-01 active --on 2025-01-07",
        actor="chief.engineer",
    )["wec_device"]
    assert device["status"] == "active"
    assert device["approved_by"] == "chief.engineer"
    assert device["installed_moorings"] == 1
    assert device["mooring_design_load_kn"] == 3000
    assert device["active_pto_systems"] == 1


def test_device_approval_before_commissioned(seeded: Runner) -> None:
    add_device(seeded)
    installed_mooring(seeded)
    active_pto(seeded)
    status, code = err_status(
        seeded,
        "wecdevice status WEC-01 active --on 2024-12-31",
        actor="chief.engineer",
    )
    assert (status, code) == (2, "wec_approved_before_commissioned")


def test_mooring_derived_margin_and_interval(seeded: Runner) -> None:
    add_device(seeded)
    mooring = add_mooring(seeded)
    assert mooring["status"] == "planned"
    assert mooring["load_margin_kn"] == 2200
    assert mooring["pretension_bp"] == 2667
    assert mooring["inspection_interval_days"] == 365
    assert mooring["installed_on"] is None


def test_mooring_validation_guards(seeded: Runner) -> None:
    add_device(seeded)
    cases = [
        ({"design": "50"}, "wec_design_load_out_of_range"),
        ({"pretension": "0"}, "wec_pretension_out_of_range"),
        ({"pretension": "3000"}, "wec_pretension_above_design_load"),
        ({"pretension": "3500"}, "wec_pretension_above_design_load"),
        ({"due": "2025-01-03"}, "wec_inspection_not_after_planned"),
        ({"due": "2031-01-03"}, "wec_inspection_interval_too_long"),
        ({"planned": "2024-12-01", "due": "2025-12-01"}, "wec_mooring_before_device"),
    ]
    for over, code in cases:
        status, _found = err_status(seeded, MOORING.format(**_mooring_fields("MOOR-01", **over)))
        assert (status, code) == (2, code), over


def test_mooring_line_duplicate_and_installation_gates(
    seeded: Runner,
) -> None:
    add_device(seeded)
    add_mooring(seeded)
    status, code = err_status(seeded, MOORING.format(**_mooring_fields("MOOR-02")))
    assert (status, code) == (1, "wec_mooring_line_duplicate")
    # Installation is confirmed second-person.
    status, _code = err_status(seeded, "wecmooring status MOOR-01 installed --on 2025-01-04")
    assert status == 1
    # Not before the planned date, not after inspection falls due.
    status, code = err_status(
        seeded,
        "wecmooring status MOOR-01 installed --on 2025-01-02",
        actor="chief.engineer",
    )
    assert (status, code) == (2, "wec_installed_before_planned")
    status, code = err_status(
        seeded,
        "wecmooring status MOOR-01 installed --on 2026-01-03",
        actor="chief.engineer",
    )
    assert (status, code) == (2, "wec_installed_after_inspection_due")
    mooring = ok(
        seeded,
        "wecmooring status MOOR-01 installed --on 2025-01-04",
        actor="chief.engineer",
    )["wec_mooring"]
    assert mooring["installed_on"] == "2025-01-04"
    assert mooring["confirmed_by"] == "chief.engineer"
    # A second leg of the spread registers alongside the first.
    leg = add_mooring(seeded, "MOOR-03", line="LEG-2", anchor="suction")
    assert leg["anchor_type"] == "suction"


def test_failed_mooring_blocks_approval_and_return(seeded: Runner) -> None:
    add_device(seeded)
    installed_mooring(seeded)
    installed_mooring(seeded, "MOOR-02", line="LEG-2")
    active_pto(seeded)
    ok(seeded, "wecmooring status MOOR-02 failed --on 2025-01-06")
    status, code = err_status(
        seeded,
        "wecdevice status WEC-01 active --on 2025-01-07",
        actor="chief.engineer",
    )
    assert (status, code) == (1, "wec_failed_mooring")
    # Retire the failed leg and approval proceeds on the sound one.
    ok(seeded, "wecmooring status MOOR-02 retired --on 2025-01-07")
    ok(
        seeded,
        "wecdevice status WEC-01 active --on 2025-01-08",
        actor="chief.engineer",
    )
    # Failure while operating blocks the return from maintenance.
    installed_mooring(seeded, "MOOR-03", line="LEG-3")
    ok(seeded, "wecdevice status WEC-01 maintenance --on 2025-02-01")
    ok(seeded, "wecmooring status MOOR-03 failed --on 2025-02-02")
    status, code = err_status(seeded, "wecdevice status WEC-01 active --on 2025-02-03")
    assert (status, code) == (1, "wec_failed_mooring")


def test_last_installed_mooring_cannot_retire_under_operating_device(
    seeded: Runner,
) -> None:
    active_device(seeded)
    status, code = err_status(seeded, "wecmooring status MOOR-01 retired --on 2025-02-01")
    assert (status, code) == (1, "wec_last_installed_mooring")
    # With a second installed leg the first may retire.
    installed_mooring(seeded, "MOOR-02", line="LEG-2")
    retired = ok(seeded, "wecmooring status MOOR-01 retired --on 2025-02-02")["wec_mooring"]
    assert retired["status"] == "retired"
    device = ok(seeded, "wecdevice show WEC-01")["wec_device"]
    assert device["installed_moorings"] == 1


def test_device_retirement_blocked_by_live_children(seeded: Runner) -> None:
    active_device(seeded)
    status, code = err_status(
        seeded,
        "wecdevice status WEC-01 retired --on 2025-03-01",
        actor="chief.engineer",
    )
    assert (status, code) == (1, "wec_pto_live")
    ok(seeded, "wecpto status PTO-01 isolated --on 2025-03-01")
    status, code = err_status(
        seeded,
        "wecdevice status WEC-01 retired --on 2025-03-02",
        actor="chief.engineer",
    )
    assert (status, code) == (1, "wec_pto_live")
    ok(seeded, "wecpto status PTO-01 retired --on 2025-03-02")
    status, code = err_status(
        seeded,
        "wecdevice status WEC-01 retired --on 2025-03-03",
        actor="chief.engineer",
    )
    assert (status, code) == (1, "wec_mooring_live")
    # Maintenance first: the last mooring may then retire, and so
    # may the device, second-person.
    ok(seeded, "wecdevice status WEC-01 maintenance --on 2025-03-03")
    ok(seeded, "wecmooring status MOOR-01 retired --on 2025-03-04")
    device = ok(
        seeded,
        "wecdevice status WEC-01 retired --on 2025-03-05",
        actor="chief.engineer",
    )["wec_device"]
    assert device["status"] == "retired"
    assert device["retired_by"] == "chief.engineer"
    # A retired device takes no new children.
    status, code = err_status(seeded, MOORING.format(**_mooring_fields("MOOR-09", line="LEG-9")))
    assert (status, code) == (1, "wec_device_retired")


def test_device_list_filters(seeded: Runner) -> None:
    active_device(seeded)
    add_device(
        seeded,
        code="WEC-02",
        position="POS-02",
        dtype="attenuator",
        array="ARRAY-B",
    )
    listed = ok(seeded, "wecdevice list --status active")
    assert [row["code"] for row in listed["wec_devices"]] == ["WEC-01"]
    listed = ok(seeded, "wecdevice list --device-type attenuator")
    assert [row["code"] for row in listed["wec_devices"]] == ["WEC-02"]
    listed = ok(seeded, "wecdevice list --array-ref ARRAY-B")
    assert len(listed["wec_devices"]) == 1
    listed = ok(seeded, "wecmooring list --device WEC-01 --status installed")
    assert len(listed["wec_moorings"]) == 1
