"""Transmission lines and span sensors: envelope and calibration."""

from __future__ import annotations

from tests.conftest import Runner, err, ok

LINE = (
    "dlrline add {code} --site {site} --name NorthRidge --from-node NodeA"
    " --to-node NodeB --voltage-kv 400 --conductor htls --length-m 42000"
    " --static-rating-kw {static} --emergency-rating-kw {emergency}"
    " --max-conductor-temp-c 100.0{commissioned}"
)
SENSOR = (
    "dlrsensor add {code} --line {line} --kind {kind} --span-ref Span-7"
    " --installed-on 2026-01-01 --calibration-due-on {due}"
    " --accuracy-percent 98.5"
)


def add_line(
    run: Runner,
    code: str = "LINE-01",
    site: str = "SITE-01",
    static: str = "200000",
    emergency: str = "260000",
    commissioned: str = " --commissioned-on 2026-06-01",
):
    return ok(
        run,
        LINE.format(
            code=code,
            site=site,
            static=static,
            emergency=emergency,
            commissioned=commissioned,
        ),
    )["dlr_line"]


def active_line(run: Runner, code: str = "LINE-01") -> None:
    add_line(run, code=code)
    ok(run, f"dlrline status {code} active")


def add_sensor(
    run: Runner,
    code: str = "SEN-01",
    line: str = "LINE-01",
    kind: str = "weather_station",
    due: str = "2028-01-01",
):
    return ok(run, SENSOR.format(code=code, line=line, kind=kind, due=due))["dlr_sensor"]


def test_line_envelope_validation(seeded: Runner) -> None:
    line = add_line(seeded)
    assert line["status"] == "draft" and line["site"] == "SITE-01"
    assert line["static_rating_w"] == 200_000_000
    assert line["emergency_rating_kw"] == "260000.000"
    assert line["max_conductor_temp_c"] == "100.0"
    # Emergency below static is not an envelope, it is a typo.
    assert (
        err(seeded, LINE.format(code="LINE-02", site="SITE-01", static="200000",
                                emergency="150000", commissioned=""))
        == "dlr_emergency_below_static"
    )
    assert (
        err(seeded, LINE.format(code="LINE-02", site="NOPE-01", static="1",
                                emergency="2", commissioned=""))
        == "site_not_found"
    )
    # Same node at both ends, out-of-range voltage and conductor temp.
    same = LINE.format(code="LINE-02", site="SITE-01", static="1", emergency="2",
                       commissioned="").replace("NodeB", "NodeA")
    assert err(seeded, same) == "dlr_line_endpoints_invalid"
    hot = LINE.format(code="LINE-02", site="SITE-01", static="1", emergency="2",
                      commissioned="").replace("100.0", "300.0")
    assert err(seeded, hot) == "dlr_conductor_temp_out_of_range"
    listed = ok(seeded, "dlrline list --site SITE-01 --status draft")["dlr_lines"]
    assert [row["code"] for row in listed] == ["LINE-01"]
    assert ok(seeded, "dlrline show LINE-01")["dlr_line"]["conductor"] == "htls"
    assert err(seeded, "dlrline show LINE-99") == "dlr_line_not_found"


def test_line_activation_needs_commissioning(seeded: Runner) -> None:
    add_line(seeded, commissioned="")
    assert err(seeded, "dlrline status LINE-01 active") == "dlr_line_not_commissioned"
    ok(seeded, "dlrline status LINE-01 retired")
    assert err(seeded, "dlrline status LINE-01 active") == "bad_transition"
    active_line(seeded, code="LINE-02")
    ok(seeded, "dlrline status LINE-02 suspended")
    ok(seeded, "dlrline status LINE-02 active")


def test_sensor_calibration_gate(seeded: Runner) -> None:
    active_line(seeded)
    sensor = add_sensor(seeded)
    assert sensor["status"] == "planned" and sensor["accuracy_percent"] == "98.50%"
    ok(seeded, "dlrsensor status SEN-01 active")
    ok(seeded, "dlrsensor status SEN-01 maintenance")
    ok(seeded, "dlrsensor status SEN-01 active")
    # Calibration already expired: activation is refused.
    add_sensor(seeded, code="SEN-02", kind="sag_tension", due="2026-06-01")
    assert err(seeded, "dlrsensor status SEN-02 active") == (
        "dlr_sensor_calibration_expired"
    )
    # Calibration due before installation is a window error.
    assert (
        err(seeded, SENSOR.format(code="SEN-03", line="LINE-01", kind="ice",
                                  due="2025-01-01"))
        == "dlr_calibration_window_invalid"
    )
    assert (
        err(seeded, SENSOR.format(code="SEN-03", line="LINE-99", kind="ice",
                                  due="2028-01-01"))
        == "dlr_line_not_found"
    )
    listed = ok(seeded, "dlrsensor list --line LINE-01 --status active")["dlr_sensors"]
    assert [row["code"] for row in listed] == ["SEN-01"]
