"""Inventory readings, seasonal campaigns and dispatch inventory guard."""

from __future__ import annotations

from tests.conftest import Runner, err, ok
from tests.test_ldts_stores import active_store, add_dispatch

READING = (
    "ldtsreading add {code} --store {store} --recorded-on {on}"
    " --stored-kwh {stored} --mean-temp-c {temp}"
    " --stratification-percent {strat} --standing-loss-kwh {loss}"
)
CAMPAIGN = (
    "ldtscampaign add {code} --store {store} --kind {kind}"
    " --starts-on {starts} --ends-on {ends}"
    " --target-stored-kwh {target} --reserve-floor-kwh {reserve}"
    " --max-dispatch-power-kw {power}"
)


def add_reading(
    run: Runner,
    code: str = "READ-01",
    store: str = "TS-01",
    on: str = "2026-07-01",
    stored: str = "240000",
    temp: str = "450.0",
    strat: str = "70",
    loss: str = "960",
):
    return ok(
        run,
        READING.format(
            code=code,
            store=store,
            on=on,
            stored=stored,
            temp=temp,
            strat=strat,
            loss=loss,
        ),
    )["ldts_reading"]


def verified_reading(run: Runner, code: str = "READ-01", **over: str) -> None:
    add_reading(run, code=code, **over)
    ok(
        run,
        f"ldtsreading status {code} verified --on {over.get('on', '2026-07-01')}",
        actor="ops.two",
    )


def add_campaign(
    run: Runner,
    code: str = "CAMP-01",
    store: str = "TS-01",
    kind: str = "summer_charge",
    starts: str = "2026-07-01",
    ends: str = "2026-09-30",
    target: str = "400000",
    reserve: str = "48000",
    power: str = "4000",
):
    return ok(
        run,
        CAMPAIGN.format(
            code=code,
            store=store,
            kind=kind,
            starts=starts,
            ends=ends,
            target=target,
            reserve=reserve,
            power=power,
        ),
    )["ldts_campaign"]


def test_reading_derivations_and_verification(seeded: Runner) -> None:
    active_store(seeded)
    reading = add_reading(seeded)
    assert reading["status"] == "recorded"
    assert reading["state_of_charge_bp"] == 5000
    assert reading["reserve_floor_wh"] == 48_000_000
    assert reading["usable_above_reserve_wh"] == 192_000_000
    assert reading["below_reserve"] is False
    # 192 MWh above reserve at 4 MW discharge is 48 hours.
    assert reading["discharge_hours_milli"] == 48_000
    assert (
        err(seeded, "ldtsreading status READ-01 verified --on 2026-07-01")
        == "segregation_of_duties"
    )
    assert (
        err(seeded, "ldtsreading status READ-01 verified --on 2026-06-01", actor="ops.two")
        == "ldts_verified_before_reading"
    )
    verified = ok(seeded, "ldtsreading status READ-01 verified --on 2026-07-02", actor="ops.two")[
        "ldts_reading"
    ]
    assert verified["verified_by"] == "ops.two"
    over = READING.format(
        code="READ-02",
        store="TS-01",
        on="2026-07-03",
        stored="999999",
        temp="450.0",
        strat="70",
        loss="0",
    )
    assert err(seeded, over) == "ldts_stored_above_capacity"
    cold = READING.format(
        code="READ-02",
        store="TS-01",
        on="2026-07-03",
        stored="1000",
        temp="100.0",
        strat="70",
        loss="0",
    )
    assert err(seeded, cold) == "ldts_temp_out_of_envelope"
    listed = ok(seeded, "ldtsreading list --store TS-01 --status verified")["ldts_readings"]
    assert [row["code"] for row in listed] == ["READ-01"]


def test_dispatch_inventory_guard(seeded: Runner) -> None:
    active_store(seeded)
    verified_reading(seeded)  # 240 MWh stored, 48 MWh reserve floor
    # Charging 300 MWh would overflow the 480 MWh store.
    add_dispatch(seeded, energy="300000", power="4000")
    assert (
        err(seeded, "ldtsdispatch status DISP-01 confirmed --on 2026-07-01", actor="ops.two")
        == "ldts_dispatch_would_overflow"
    )
    ok(seeded, "ldtsdispatch status DISP-01 cancelled")
    # Discharging 200 MWh would drain below the reserve floor.
    add_dispatch(
        seeded,
        code="DISP-02",
        direction="discharge",
        sink="district_heat",
        energy="200000",
        startt="500.0",
        endt="300.0",
    )
    assert (
        err(seeded, "ldtsdispatch status DISP-02 confirmed --on 2026-07-01", actor="ops.two")
        == "ldts_dispatch_below_reserve"
    )
    # Discharging exactly to the floor confirms.
    add_dispatch(
        seeded,
        code="DISP-03",
        direction="discharge",
        sink="district_heat",
        energy="192000",
        startt="500.0",
        endt="300.0",
    )
    confirmed = ok(
        seeded, "ldtsdispatch status DISP-03 confirmed --on 2026-07-01", actor="ops.two"
    )["ldts_dispatch"]
    assert confirmed["status"] == "confirmed"


def test_campaign_lifecycle_and_target(seeded: Runner) -> None:
    active_store(seeded)
    campaign = add_campaign(seeded)
    assert campaign["status"] == "draft" and campaign["window_days"] == 91
    assert campaign["target_share_bp"] == 8333
    assert (
        err(seeded, "ldtscampaign status CAMP-01 active --on 2026-07-01") == "segregation_of_duties"
    )
    ok(seeded, "ldtscampaign status CAMP-01 active --on 2026-07-01", actor="ops.two")
    # A second active campaign over the window is refused.
    add_campaign(seeded, code="CAMP-02", kind="shoulder_hold")
    assert (
        err(seeded, "ldtscampaign status CAMP-02 active --on 2026-07-01", actor="ops.two")
        == "ldts_campaign_overlap"
    )
    # Completion needs verified inventory at or above target.
    assert err(seeded, "ldtscampaign status CAMP-01 completed") == (
        "ldts_campaign_no_verified_reading"
    )
    verified_reading(seeded, stored="240000")
    assert err(seeded, "ldtscampaign status CAMP-01 completed") == ("ldts_campaign_target_not_met")
    verified_reading(seeded, code="READ-02", on="2026-09-01", stored="420000")
    done = ok(seeded, "ldtscampaign status CAMP-01 completed")["ldts_campaign"]
    assert done["status"] == "completed"
    listed = ok(seeded, "ldtscampaign list --store TS-01 --kind summer_charge")["ldts_campaigns"]
    assert [row["code"] for row in listed] == ["CAMP-01"]


def test_campaign_validation(seeded: Runner) -> None:
    active_store(seeded)
    bad_reserve = CAMPAIGN.format(
        code="CAMP-01",
        store="TS-01",
        kind="summer_charge",
        starts="2026-07-01",
        ends="2026-09-30",
        target="400000",
        reserve="450000",
        power="4000",
    )
    assert err(seeded, bad_reserve) == "ldts_campaign_reserve_above_target"
    over_power = CAMPAIGN.format(
        code="CAMP-01",
        store="TS-01",
        kind="winter_discharge",
        starts="2026-11-01",
        ends="2027-02-28",
        target="100000",
        reserve="48000",
        power="9000",
    )
    assert err(seeded, over_power) == "ldts_campaign_power_above_limit"
    over_target = CAMPAIGN.format(
        code="CAMP-01",
        store="TS-01",
        kind="winter_discharge",
        starts="2026-11-01",
        ends="2027-02-28",
        target="999999",
        reserve="48000",
        power="4000",
    )
    assert err(seeded, over_target) == "ldts_campaign_above_capacity"
