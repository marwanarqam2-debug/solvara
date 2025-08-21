"""Water movements: conservation, implied efficiency, band on confirm."""

from __future__ import annotations

from tests.conftest import Runner, err, ok
from tests.test_phc_caverns import operating_cavern

MOVE = (
    "phcmove add {code} --unit {unit} --kind {kind} --occurred-on {occurred}"
    " --duration-hours {duration} --volume-m3 {volume}{energy}"
)


def add_movement(run: Runner, code: str = "MOV-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "code": code,
        "unit": "UNIT-01",
        "kind": "pump",
        "occurred": "2026-01-10",
        "duration": "3",
        "volume": "360000",
        "energy": " --energy-kwh 460000",
    }
    fields.update(over)
    return ok(run, MOVE.format(**fields))["phc_movement"]


def confirmed_movement(run: Runner, code: str = "MOV-01", **over: str) -> dict:  # type: ignore[type-arg]
    confirm_on = over.pop("confirm_on", "2026-01-11")
    add_movement(run, code=code, **over)
    return ok(run, f"phcmove status {code} confirmed --on {confirm_on}", actor="qa.lead")[
        "phc_movement"
    ]


def cavern_volume(run: Runner) -> int:
    return int(ok(run, "phccavern show CAV-01")["phc_cavern"]["current_volume_m3"])


def test_pump_then_generate_conserves_inventory(seeded: Runner) -> None:
    operating_cavern(seeded)
    pump = confirmed_movement(seeded)
    # 360,000 m3 under 400 m is 392.4 MWh of potential; pumping it
    # to the upper reservoir empties the cavern by that volume.
    assert pump["potential_wh"] == 392_400_000
    assert pump["signed_volume_m3"] == -360_000
    assert pump["avg_flow_milli_m3s"] == 33_333
    assert pump["implied_efficiency_bp"] == 8530
    assert pump["confirmed_by"] == "qa.lead"
    assert cavern_volume(seeded) == 640_000
    generate = confirmed_movement(
        seeded,
        code="MOV-02",
        kind="generate",
        occurred="2026-01-12",
        confirm_on="2026-01-13",
        energy=" --energy-kwh 340000",
    )
    assert generate["signed_volume_m3"] == 360_000
    assert generate["implied_efficiency_bp"] == 8665
    # The same water back in: inventory returns exactly to initial.
    assert cavern_volume(seeded) == 1_000_000
    listed = ok(seeded, "phcmove list --cavern CAV-01 --status confirmed")
    assert [row["code"] for row in listed["phc_movements"]] == ["MOV-01", "MOV-02"]


def test_makeup_and_drain_move_water_without_energy(seeded: Runner) -> None:
    operating_cavern(seeded)
    makeup = confirmed_movement(seeded, kind="makeup", duration="1", volume="10000", energy="")
    assert makeup["implied_efficiency_bp"] is None
    assert cavern_volume(seeded) == 1_010_000
    confirmed_movement(seeded, code="MOV-02", kind="drain", duration="1", volume="10000", energy="")
    assert cavern_volume(seeded) == 1_000_000
    assert (
        err(
            seeded,
            MOVE.format(**_move_fields(code="MOV-03", kind="makeup", volume="1000")),
        )
        == "phc_movement_energy_forbidden"
    )
    assert err(seeded, MOVE.format(**_move_fields(code="MOV-03", energy=""))) == (
        "phc_movement_energy_required"
    )


def _move_fields(**over: str) -> dict[str, str]:
    fields = {
        "code": "MOV-01",
        "unit": "UNIT-01",
        "kind": "pump",
        "occurred": "2026-01-10",
        "duration": "3",
        "volume": "360000",
        "energy": " --energy-kwh 460000",
    }
    fields.update(over)
    return fields


def test_movement_efficiency_and_power_caps(seeded: Runner) -> None:
    operating_cavern(seeded)
    # Generating 360 MWh from 392.4 MWh of potential beats the
    # declared 90 percent turbine efficiency.
    over_efficient = _move_fields(kind="generate", energy=" --energy-kwh 360000")
    assert err(seeded, MOVE.format(**over_efficient)) == "phc_generate_above_efficiency"
    # Pumping with only 430 MWh beats the 88 percent pump efficiency.
    cheap_pump = _move_fields(energy=" --energy-kwh 430000")
    assert err(seeded, MOVE.format(**cheap_pump)) == "phc_pump_above_efficiency"
    # Half the potential vanishing is a typo, not a bad day.
    wasteful = _move_fields(kind="generate", energy=" --energy-kwh 100000")
    assert err(seeded, MOVE.format(**wasteful)) == "phc_implied_efficiency_too_low"
    # 340 MWh in two hours exceeds 150 MW of rated power.
    over_rated = _move_fields(kind="generate", duration="2", energy=" --energy-kwh 340000")
    assert err(seeded, MOVE.format(**over_rated)) == "phc_generate_above_rated"
    # 800 MWh in three hours exceeds 230 MW of pump power.
    over_pump = _move_fields(energy=" --energy-kwh 800000")
    assert err(seeded, MOVE.format(**over_pump)) == "phc_pump_above_power"


def test_movement_flow_volume_and_timing_caps(seeded: Runner) -> None:
    operating_cavern(seeded)
    # 360,000 m3 in one hour averages 100 m3/s, twice the unit cap.
    fast = _move_fields(duration="1")
    assert err(seeded, MOVE.format(**fast)) == "phc_flow_above_unit"
    # The operating band holds 1,600,000 m3; one run may not pass it.
    huge = _move_fields(duration="10", volume="1600001", energy=" --energy-kwh 2000000")
    assert err(seeded, MOVE.format(**huge)) == "phc_volume_above_band"
    long_run = _move_fields(duration="25")
    assert err(seeded, MOVE.format(**long_run)) == "phc_movement_too_long"
    early = _move_fields(occurred="2026-01-01")
    assert err(seeded, MOVE.format(**early)) == "phc_movement_before_commissioning"
    ok(seeded, "phcunit status UNIT-01 maintenance")
    assert err(seeded, MOVE.format(**_move_fields())) == "phc_unit_not_active"


def test_confirmation_second_person_and_band(seeded: Runner) -> None:
    operating_cavern(seeded)
    # A 900,000 m3 generate run would leave 1,900,000 m3, above
    # the 1,800,000 m3 band ceiling, so confirmation is refused
    # until a pump run first makes room.
    add_movement(
        seeded,
        code="MOV-GEN",
        kind="generate",
        duration="6",
        volume="900000",
        energy=" --energy-kwh 850000",
    )
    assert err(seeded, "phcmove status MOV-GEN confirmed --on 2026-01-11") != ""
    assert (
        err(seeded, "phcmove status MOV-GEN confirmed --on 2026-01-09", actor="qa.lead")
        == "phc_confirmed_before_movement"
    )
    assert (
        err(seeded, "phcmove status MOV-GEN confirmed --on 2026-01-11", actor="qa.lead")
        == "phc_inventory_outside_band"
    )
    assert cavern_volume(seeded) == 1_000_000
    confirmed_movement(seeded, code="MOV-PUMP")
    assert cavern_volume(seeded) == 640_000
    ok(seeded, "phcmove status MOV-GEN confirmed --on 2026-01-12", actor="qa.lead")
    assert cavern_volume(seeded) == 1_540_000
    # Confirmed movements are the inventory; they never void.
    assert err(seeded, "phcmove status MOV-GEN void", actor="qa.lead") != ""
    add_movement(seeded, code="MOV-VOID", occurred="2026-01-13")
    ok(seeded, "phcmove status MOV-VOID void")
    assert cavern_volume(seeded) == 1_540_000
