"""Hydrogen export terminals and tanks: envelope and gates."""

from __future__ import annotations

from tests.conftest import Runner, err, ok

TERMINAL = (
    "hxtterm add {code} --site SITE-01 --name ExportTerminal"
    " --product {product} --design-throughput-tonnes-day {throughput}"
    " --annual-export-cap-tonnes {cap}"
    " --conversion-capacity-tonnes-day {conversion}"
    " --storage-capacity-tonnes {storage}"
    " --boiloff-limit-percent {boiloff} --starts-on {starts}{berth}"
)
TANK = (
    "hxttank add {code} --terminal {terminal} --kind {kind}"
    " --capacity-tonnes {capacity} --heel-tonnes {heel}"
    " --design-temp-c {temp} --design-pressure-bar {pressure}"
)


def _terminal_fields(**over: str) -> dict[str, str]:
    fields = {
        "code": "HXT-01",
        "product": "liquid_hydrogen",
        "throughput": "100",
        "cap": "30000",
        "conversion": "90",
        "storage": "1200",
        "boiloff": "0.1",
        "starts": "2026-01-01",
        "berth": " --berth-ref BERTH-3",
    }
    fields.update(over)
    return fields


def add_terminal(run: Runner, code: str = "HXT-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, TERMINAL.format(**_terminal_fields(code=code, **over)))["hxt_terminal"]


def _tank_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "terminal": "HXT-01",
        "kind": "spherical",
        "capacity": "1000",
        "heel": "50",
        "temp": "-253",
        "pressure": "6",
    }
    fields.update(over)
    return fields


def add_tank(run: Runner, code: str = "TANK-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, TANK.format(**_tank_fields(code, **over)))["hxt_tank"]


def operating(run: Runner) -> dict:  # type: ignore[type-arg]
    """An approved, operating terminal with one operating tank."""
    add_terminal(run)
    add_tank(run)
    ok(run, "hxtterm status HXT-01 approved --on 2026-01-10", actor="chief.engineer")
    ok(run, "hxttank status TANK-01 installed")
    ok(run, "hxttank status TANK-01 operating --on 2026-02-01", actor="chief.engineer")
    return ok(run, "hxtterm status HXT-01 operating --on 2026-02-02")["hxt_terminal"]


def test_terminal_envelope_derived_figures(seeded: Runner) -> None:
    terminal = add_terminal(seeded)
    assert terminal["status"] == "draft"
    assert terminal["conversion_cover_bp"] == 9000
    assert terminal["design_storage_days_milli"] == 12_000
    assert terminal["storage_days_milli"] == 0
    assert terminal["cap_utilisation_bp"] == 0
    assert terminal["boiloff_share_bp"] is None
    tank = add_tank(seeded)
    assert tank["usable_g"] == 950_000_000
    assert tank["heel_bp"] == 500
    assert tank["throughput_days_milli"] == 9500
    terminal = ok(seeded, "hxtterm show HXT-01")["hxt_terminal"]
    assert terminal["tanks"] == 1
    assert terminal["usable_g"] == 950_000_000
    assert terminal["storage_days_milli"] == 9500
    assert terminal["tank_cover_bp"] == 8333


def test_terminal_validation_bands(seeded: Runner) -> None:
    cases = [
        ({"cap": "40000"}, "hxt_cap_above_throughput"),
        ({"conversion": "250"}, "hxt_conversion_oversized"),
        ({"storage": "50"}, "hxt_storage_below_a_day"),
        ({"boiloff": "9"}, "hxt_boiloff_limit_out_of_range"),
    ]
    for over, code in cases:
        assert err(seeded, TERMINAL.format(**_terminal_fields(**over))) == code, over


def test_approval_gates_and_segregation(seeded: Runner) -> None:
    add_terminal(seeded, berth="")
    assert (
        err(seeded, "hxtterm status HXT-01 approved", actor="chief.engineer")
        == "hxt_berth_ref_missing"
    )
    add_terminal(seeded, code="HXT-02")
    # No tanks at all: usable storage holds under a week.
    assert (
        err(seeded, "hxtterm status HXT-02 approved", actor="chief.engineer")
        == "hxt_storage_too_small"
    )
    add_tank(seeded, terminal="HXT-02", capacity="600", heel="30")
    assert (
        err(seeded, "hxtterm status HXT-02 approved", actor="chief.engineer")
        == "hxt_storage_too_small"
    )
    add_tank(seeded, code="TANK-02", terminal="HXT-02", capacity="500", heel="25")
    assert err(seeded, "hxtterm status HXT-02 approved") == "segregation_of_duties"
    terminal = ok(seeded, "hxtterm status HXT-02 approved --on 2026-01-10", actor="chief.engineer")[
        "hxt_terminal"
    ]
    assert terminal["status"] == "approved"
    assert terminal["approved_by"] == "chief.engineer"
    # Operating needs an operating tank first.
    assert err(seeded, "hxtterm status HXT-02 operating") == "hxt_no_operating_tank"


def test_conversion_too_small_blocks_approval(seeded: Runner) -> None:
    add_terminal(seeded, conversion="50")
    add_tank(seeded)
    assert (
        err(seeded, "hxtterm status HXT-01 approved", actor="chief.engineer")
        == "hxt_conversion_too_small"
    )


def test_tank_bands_and_envelope(seeded: Runner) -> None:
    add_terminal(seeded)
    cases = [
        ({"heel": "200"}, "hxt_heel_too_large"),
        ({"temp": "-33"}, "hxt_tank_temp_above_product"),
        ({"temp": "-270"}, "hxt_tank_temp_out_of_range"),
        ({"pressure": "40"}, "hxt_tank_pressure_out_of_range"),
    ]
    for over, code in cases:
        assert err(seeded, TANK.format(**_tank_fields("TANK-X", **over))) == code, over
    add_tank(seeded)
    # The farm already holds 1000 of the 1200 tonne envelope.
    assert (
        err(seeded, TANK.format(**_tank_fields("TANK-02", capacity="300", heel="10")))
        == "hxt_tanks_above_envelope"
    )
    # An ammonia terminal accepts the warmer tank liquid hydrogen refuses.
    add_terminal(seeded, code="HXT-02", product="ammonia")
    tank = add_tank(seeded, code="TANK-03", terminal="HXT-02", temp="-33")
    assert tank["terminal_product"] == "ammonia"


def test_tank_commissioning_is_second_person(seeded: Runner) -> None:
    terminal = operating(seeded)
    assert terminal["status"] == "operating"
    assert terminal["operating_tanks"] == 1
    tank = ok(seeded, "hxttank show TANK-01")["hxt_tank"]
    assert tank["commissioned_by"] == "chief.engineer"
    assert tank["commissioned_on"] == "2026-02-01"
    # Retiring the terminal is blocked while the tank operates.
    assert (
        err(seeded, "hxtterm status HXT-01 retired --on 2026-03-01", actor="chief.engineer")
        == "hxt_tanks_operating"
    )
    ok(seeded, "hxttank status TANK-01 maintenance")
    ok(seeded, "hxttank status TANK-01 retired")
    terminal = ok(seeded, "hxtterm status HXT-01 retired --on 2026-03-01", actor="chief.engineer")[
        "hxt_terminal"
    ]
    assert terminal["status"] == "retired"
    assert terminal["retired_by"] == "chief.engineer"
    # A retired terminal takes no new tanks.
    assert (
        err(seeded, TANK.format(**_tank_fields("TANK-09", capacity="100", heel="5")))
        == "hxt_terminal_closed"
    )


def test_list_filters(seeded: Runner) -> None:
    operating(seeded)
    terminals = ok(seeded, "hxtterm list --site SITE-01 --status operating")["hxt_terminals"]
    assert [row["code"] for row in terminals] == ["HXT-01"]
    by_product = ok(seeded, "hxtterm list --product liquid_hydrogen")["hxt_terminals"]
    assert [row["code"] for row in by_product] == ["HXT-01"]
    tanks = ok(seeded, "hxttank list --terminal HXT-01 --kind spherical")["hxt_tanks"]
    assert [row["code"] for row in tanks] == ["TANK-01"]
    assert ok(seeded, "hxttank list --status maintenance")["hxt_tanks"] == []
