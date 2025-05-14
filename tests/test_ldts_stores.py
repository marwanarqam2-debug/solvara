"""Thermal stores and multi-day dispatches: envelope and physics."""

from __future__ import annotations

from tests.conftest import Runner, err, ok

STORE = (
    "ldtsstore add {code} --site {site} --name SaltVault --medium {medium}"
    " --capacity-kwh {capacity} --charge-power-kw {charge}"
    " --discharge-power-kw {discharge} --min-temp-c {mint}"
    " --max-temp-c {maxt} --standing-loss-percent-per-day {loss}"
    " --reserve-floor-percent {reserve}{commissioned}"
)
DISPATCH = (
    "ldtsdispatch add {code} --store {store} --direction {direction}"
    " --source-sink {sink} --starts-on {starts} --ends-on {ends}"
    " --power-kw {power} --energy-kwh {energy}"
    " --start-temp-c {startt} --end-temp-c {endt}"
)


def add_store(
    run: Runner,
    code: str = "TS-01",
    site: str = "SITE-01",
    medium: str = "molten_salt",
    capacity: str = "480000",
    charge: str = "5000",
    discharge: str = "4000",
    mint: str = "290.0",
    maxt: str = "565.0",
    loss: str = "0.20",
    reserve: str = "10",
    commissioned: str = " --commissioned-on 2026-06-01",
):
    return ok(
        run,
        STORE.format(
            code=code,
            site=site,
            medium=medium,
            capacity=capacity,
            charge=charge,
            discharge=discharge,
            mint=mint,
            maxt=maxt,
            loss=loss,
            reserve=reserve,
            commissioned=commissioned,
        ),
    )["ldts_store"]


def active_store(run: Runner, code: str = "TS-01") -> None:
    add_store(run, code=code)
    ok(run, f"ldtsstore status {code} active")


def add_dispatch(
    run: Runner,
    code: str = "DISP-01",
    store: str = "TS-01",
    direction: str = "charge",
    sink: str = "solar_surplus",
    starts: str = "2026-07-01",
    ends: str = "2026-07-11",
    power: str = "4000",
    energy: str = "480000",
    startt: str = "300.0",
    endt: str = "500.0",
):
    return ok(
        run,
        DISPATCH.format(
            code=code,
            store=store,
            direction=direction,
            sink=sink,
            starts=starts,
            ends=ends,
            power=power,
            energy=energy,
            startt=startt,
            endt=endt,
        ),
    )["ldts_dispatch"]


def test_store_envelope_and_duration_gate(seeded: Runner) -> None:
    store = add_store(seeded)
    assert store["status"] == "draft" and store["site"] == "SITE-01"
    assert store["capacity_wh"] == 480_000_000
    assert store["reserve_floor_wh"] == 48_000_000
    assert store["usable_wh"] == 432_000_000
    # 480 MWh at 4 MW discharge is 120 hours: five days of heat.
    assert store["discharge_duration_hours_milli"] == 120_000
    assert store["charge_duration_hours_milli"] == 96_000
    assert store["temp_span_tenths"] == 2750
    # Under 24h at discharge power is a buffer tank, not LDTS.
    short = STORE.format(
        code="TS-02",
        site="SITE-01",
        medium="sand",
        capacity="50000",
        charge="5000",
        discharge="4000",
        mint="100.0",
        maxt="600.0",
        loss="0.20",
        reserve="10",
        commissioned="",
    )
    assert err(seeded, short) == "ldts_duration_too_short"
    inverted = STORE.format(
        code="TS-02",
        site="SITE-01",
        medium="sand",
        capacity="480000",
        charge="5000",
        discharge="4000",
        mint="600.0",
        maxt="100.0",
        loss="0.20",
        reserve="10",
        commissioned="",
    )
    assert err(seeded, inverted) == "ldts_temp_envelope_invalid"
    lossy = STORE.format(
        code="TS-02",
        site="SITE-01",
        medium="sand",
        capacity="480000",
        charge="5000",
        discharge="4000",
        mint="100.0",
        maxt="600.0",
        loss="20",
        reserve="10",
        commissioned="",
    )
    assert err(seeded, lossy) == "ldts_standing_loss_out_of_range"
    listed = ok(seeded, "ldtsstore list --site SITE-01 --medium molten_salt")["ldts_stores"]
    assert [row["code"] for row in listed] == ["TS-01"]
    assert ok(seeded, "ldtsstore show TS-01")["ldts_store"]["medium"] == "molten_salt"
    assert err(seeded, "ldtsstore show TS-99") == "ldts_store_not_found"


def test_store_activation_and_retirement_gate(seeded: Runner) -> None:
    add_store(seeded, commissioned="")
    assert err(seeded, "ldtsstore status TS-01 active") == "ldts_store_not_commissioned"
    ok(seeded, "ldtsstore status TS-01 retired")
    assert err(seeded, "ldtsstore status TS-01 active") == "bad_transition"
    active_store(seeded, code="TS-02")
    ok(seeded, "ldtsstore status TS-02 maintenance")
    ok(seeded, "ldtsstore status TS-02 active")


def test_dispatch_physics_validation(seeded: Runner) -> None:
    active_store(seeded)
    dispatch = add_dispatch(seeded)
    assert dispatch["status"] == "planned" and dispatch["window_days"] == 10
    # 480 MWh over 4 MW x 240 h is half utilisation, full capacity.
    assert dispatch["utilization_bp"] == 5000
    assert dispatch["capacity_share_bp"] == 10_000
    too_much = DISPATCH.format(
        code="DISP-02",
        store="TS-01",
        direction="charge",
        sink="waste_heat",
        starts="2026-08-01",
        ends="2026-08-02",
        power="4000",
        energy="200000",
        startt="300.0",
        endt="500.0",
    )
    assert err(seeded, too_much) == "ldts_dispatch_energy_exceeds_power"
    over_power = DISPATCH.format(
        code="DISP-02",
        store="TS-01",
        direction="discharge",
        sink="district_heat",
        starts="2026-08-01",
        ends="2026-08-11",
        power="5000",
        energy="100000",
        startt="500.0",
        endt="300.0",
    )
    assert err(seeded, over_power) == "ldts_dispatch_power_above_limit"
    cooling_charge = DISPATCH.format(
        code="DISP-02",
        store="TS-01",
        direction="charge",
        sink="waste_heat",
        starts="2026-08-01",
        ends="2026-08-11",
        power="4000",
        energy="100000",
        startt="500.0",
        endt="300.0",
    )
    assert err(seeded, cooling_charge) == "ldts_dispatch_temp_direction_invalid"
    outside = DISPATCH.format(
        code="DISP-02",
        store="TS-01",
        direction="charge",
        sink="waste_heat",
        starts="2026-08-01",
        ends="2026-08-11",
        power="4000",
        energy="100000",
        startt="300.0",
        endt="900.0",
    )
    assert err(seeded, outside) == "ldts_temp_out_of_envelope"
    listed = ok(seeded, "ldtsdispatch list --store TS-01 --direction charge")["ldts_dispatches"]
    assert [row["code"] for row in listed] == ["DISP-01"]


def test_dispatch_confirmation_rules(seeded: Runner) -> None:
    active_store(seeded)
    add_dispatch(seeded)
    # Second person, and not before the window starts.
    assert (
        err(seeded, "ldtsdispatch status DISP-01 confirmed --on 2026-07-01")
        == "segregation_of_duties"
    )
    assert (
        err(
            seeded,
            "ldtsdispatch status DISP-01 confirmed --on 2026-06-01",
        )
        == "segregation_of_duties"
    )
    assert (
        err(seeded, "ldtsdispatch status DISP-01 confirmed --on 2026-06-01", actor="ops.two")
        == "ldts_confirmed_before_start"
    )
    confirmed = ok(
        seeded, "ldtsdispatch status DISP-01 confirmed --on 2026-07-01", actor="ops.two"
    )["ldts_dispatch"]
    assert confirmed["confirmed_by"] == "ops.two"
    # Opposite direction over the same window clashes.
    add_dispatch(
        seeded,
        code="DISP-02",
        direction="discharge",
        sink="district_heat",
        starts="2026-07-05",
        ends="2026-07-15",
        energy="100000",
        startt="500.0",
        endt="300.0",
    )
    assert (
        err(seeded, "ldtsdispatch status DISP-02 confirmed --on 2026-07-05", actor="ops.two")
        == "ldts_dispatch_direction_clash"
    )
    # Same direction over the power limit is refused too.
    add_dispatch(
        seeded,
        code="DISP-03",
        starts="2026-07-05",
        ends="2026-07-15",
        power="2000",
        energy="100000",
    )
    assert (
        err(seeded, "ldtsdispatch status DISP-03 confirmed --on 2026-07-05", actor="ops.two")
        == "ldts_dispatch_power_exceeded"
    )
    # Retiring under a confirmed dispatch is refused; completing frees it.
    assert err(seeded, "ldtsstore status TS-01 retired") == "ldts_store_commitments_open"
    ok(seeded, "ldtsdispatch status DISP-01 completed")
    ok(seeded, "ldtsstore status TS-01 retired")
