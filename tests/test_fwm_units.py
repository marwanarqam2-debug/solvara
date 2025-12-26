"""Floating wind units and mooring lines: envelope and gates."""

from __future__ import annotations

from tests.conftest import Runner, err, ok

UNIT = (
    "fwmunit add {code} --site SITE-01 --name FloatOne"
    " --platform-kind {platform} --anchor-kind {anchor}"
    " --water-depth-m {depth} --rated-kw {rated}"
    " --rotor-diameter-m {rotor} --hub-height-m {hub}"
    " --design-tension-kn {design} --watch-circle-m {watch}"
    " --planned-lines {planned} --starts-on {starts}{array}"
)
LINE = (
    "fwmline add {code} --unit {unit} --kind {kind}"
    " --length-m {length} --diameter-mm {diameter}"
    " --min-breaking-kn {breaking} --pretension-kn {pretension}"
    " --azimuth-deg {azimuth}"
)


def _unit_fields(**over: str) -> dict[str, str]:
    fields = {
        "code": "FWM-01",
        "platform": "semi_submersible",
        "anchor": "drag_embedment",
        "depth": "200",
        "rated": "15000",
        "rotor": "240",
        "hub": "150",
        "design": "5000",
        "watch": "50",
        "planned": "3",
        "starts": "2026-01-01",
        "array": " --array-ref FW-ARRAY-7",
    }
    fields.update(over)
    return fields


def add_unit(run: Runner, code: str = "FWM-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, UNIT.format(**_unit_fields(code=code, **over)))["fwm_unit"]


def _line_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "unit": "FWM-01",
        "kind": "chain",
        "length": "800",
        "diameter": "120",
        "breaking": "12000",
        "pretension": "3000",
        "azimuth": "0",
    }
    fields.update(over)
    return fields


def add_line(run: Runner, code: str = "LINE-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, LINE.format(**_line_fields(code, **over)))["fwm_line"]


def add_spread(run: Runner) -> None:
    for code, azimuth in (("LINE-01", "0"), ("LINE-02", "120"), ("LINE-03", "240")):
        add_line(run, code, azimuth=azimuth)


def operating(run: Runner) -> dict:  # type: ignore[type-arg]
    """An approved, operating unit with its full spread operating."""
    add_unit(run)
    add_spread(run)
    ok(run, "fwmunit status FWM-01 approved --on 2026-01-10", actor="chief.engineer")
    for code in ("LINE-01", "LINE-02", "LINE-03"):
        ok(run, f"fwmline status {code} installed")
        ok(run, f"fwmline status {code} operating --on 2026-02-01", actor="chief.engineer")
    return ok(run, "fwmunit status FWM-01 operating --on 2026-02-02")["fwm_unit"]


def test_unit_envelope_derived_figures(seeded: Runner) -> None:
    unit = add_unit(seeded)
    assert unit["status"] == "draft"
    assert unit["tip_clearance_milli_m"] == 30_000
    assert unit["watch_circle_bp_of_depth"] == 2500
    assert unit["line_cover_bp"] == 0
    assert unit["weakest_safety_factor_bp"] is None
    assert unit["peak_tension_bp_of_design"] is None
    line = add_line(seeded)
    assert line["scope_bp"] == 40_000
    assert line["pretension_bp_of_design"] == 6000
    assert line["safety_factor_bp"] == 40_000
    assert line["breaking_bp_of_design"] == 24_000
    add_line(seeded, "LINE-02", azimuth="120")
    add_line(seeded, "LINE-03", azimuth="240")
    unit = ok(seeded, "fwmunit show FWM-01")["fwm_unit"]
    assert unit["lines"] == 3
    assert unit["line_length_milli_m"] == 2_400_000
    assert unit["weakest_breaking_milli_kn"] == 12_000_000
    assert unit["weakest_safety_factor_bp"] == 24_000
    assert unit["line_cover_bp"] == 10_000


def test_unit_validation_bands(seeded: Runner) -> None:
    assert err(seeded, UNIT.format(**_unit_fields(depth="5"))) == "fwm_depth_out_of_range"
    assert err(seeded, UNIT.format(**_unit_fields(hub="125"))) == "fwm_tip_clearance_too_small"
    assert err(seeded, UNIT.format(**_unit_fields(watch="250"))) == "fwm_watch_circle_above_depth"
    assert err(seeded, UNIT.format(**_unit_fields(planned="2"))) == "fwm_planned_lines_out_of_range"


def test_line_validation_bands(seeded: Runner) -> None:
    add_unit(seeded)
    assert (
        err(seeded, LINE.format(**_line_fields("LINE-01", length="150")))
        == "fwm_line_shorter_than_depth"
    )
    assert (
        err(seeded, LINE.format(**_line_fields("LINE-01", length="3000"))) == "fwm_scope_too_large"
    )
    assert (
        err(seeded, LINE.format(**_line_fields("LINE-01", pretension="6000", breaking="15000")))
        == "fwm_pretension_above_design"
    )
    assert (
        err(seeded, LINE.format(**_line_fields("LINE-01", breaking="5000")))
        == "fwm_breaking_below_pretension_factor"
    )
    assert (
        err(seeded, LINE.format(**_line_fields("LINE-01", diameter="500")))
        == "fwm_diameter_out_of_range"
    )
    add_line(seeded)
    assert err(seeded, LINE.format(**_line_fields("LINE-02"))) == "fwm_azimuth_duplicate"
    add_line(seeded, "LINE-02", azimuth="120")
    add_line(seeded, "LINE-03", azimuth="240")
    assert err(seeded, LINE.format(**_line_fields("LINE-04", azimuth="60"))) == "fwm_spread_full"


def test_approval_gates_and_segregation(seeded: Runner) -> None:
    add_unit(seeded, array="")
    assert (
        err(seeded, "fwmunit status FWM-01 approved", actor="chief.engineer")
        == "fwm_array_ref_missing"
    )
    add_unit(seeded, code="FWM-02")
    assert (
        err(seeded, "fwmunit status FWM-02 approved", actor="chief.engineer")
        == "fwm_spread_incomplete"
    )
    # Weakest line below twice design tension blocks approval.
    add_unit(seeded, code="FWM-03")
    for code, azimuth in (("LINE-31", "0"), ("LINE-32", "120"), ("LINE-33", "240")):
        add_line(seeded, code, unit="FWM-03", azimuth=azimuth, breaking="9000")
    assert (
        err(seeded, "fwmunit status FWM-03 approved", actor="chief.engineer")
        == "fwm_weakest_line_under_strength"
    )
    for code, azimuth in (("LINE-21", "0"), ("LINE-22", "120"), ("LINE-23", "240")):
        add_line(seeded, code, unit="FWM-02", azimuth=azimuth)
    # Creator cannot approve their own unit.
    assert err(seeded, "fwmunit status FWM-02 approved", actor="ops.lead") != ""
    unit = ok(seeded, "fwmunit status FWM-02 approved --on 2026-01-10", actor="chief.engineer")[
        "fwm_unit"
    ]
    assert unit["status"] == "approved"
    assert unit["approved_by"] == "chief.engineer"


def test_operating_needs_full_spread_and_retire_guards(seeded: Runner) -> None:
    add_unit(seeded)
    add_spread(seeded)
    ok(seeded, "fwmunit status FWM-01 approved --on 2026-01-10", actor="chief.engineer")
    assert err(seeded, "fwmunit status FWM-01 operating") == "fwm_lines_not_operating"
    for code in ("LINE-01", "LINE-02", "LINE-03"):
        ok(seeded, f"fwmline status {code} installed")
        ok(seeded, f"fwmline status {code} operating --on 2026-02-01", actor="chief.engineer")
    unit = ok(seeded, "fwmunit status FWM-01 operating --on 2026-02-02")["fwm_unit"]
    assert unit["operating_lines"] == 3
    assert unit["operating_line_cover_bp"] == 10_000
    assert unit["operating_pretension_milli_kn"] == 9_000_000
    assert (
        err(seeded, "fwmunit status FWM-01 retired --on 2026-03-01", actor="chief.engineer")
        == "fwm_lines_operating"
    )
    for code in ("LINE-01", "LINE-02", "LINE-03"):
        ok(seeded, f"fwmline status {code} retired")
    unit = ok(seeded, "fwmunit status FWM-01 retired --on 2026-03-01", actor="chief.engineer")[
        "fwm_unit"
    ]
    assert unit["status"] == "retired"
    assert err(seeded, LINE.format(**_line_fields("LINE-09", azimuth="60"))) == "fwm_unit_closed"


def test_line_commissioning_is_second_person(seeded: Runner) -> None:
    add_unit(seeded)
    add_line(seeded)
    ok(seeded, "fwmline status LINE-01 installed")
    assert err(seeded, "fwmline status LINE-01 operating", actor="ops.lead") != ""
    line = ok(seeded, "fwmline status LINE-01 operating --on 2026-02-01", actor="chief.engineer")[
        "fwm_line"
    ]
    assert line["commissioned_by"] == "chief.engineer"
    listed = ok(seeded, "fwmline list --unit FWM-01 --status operating")["fwm_lines"]
    assert [row["code"] for row in listed] == ["LINE-01"]
    units = ok(seeded, "fwmunit list --site SITE-01 --platform-kind semi_submersible")["fwm_units"]
    assert [row["code"] for row in units] == ["FWM-01"]
