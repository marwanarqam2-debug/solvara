"""V2G aggregator pools and member enrolment terms."""

from __future__ import annotations

from tests.conftest import Runner, err, ok

POOL = (
    "v2gaggpool add {code} --site SITE-01 --name FlexPool"
    " --market {market} --operator-name AggCo --fee-percent {fee}"
    " --degradation-usd-per-kwh {degradation} --min-members {minimum}"
    "{opened}"
)
MEMBER = (
    "v2gaggmember add {code} --pool {pool} --vehicle {vehicle}"
    " --enrolled-on 2026-01-02 --export-limit-kw {export}"
    " --soc-floor-percent {floor} --availability-target-percent {target}"
)


def add_vehicle(run: Runner, code: str = "EV-01", v2g: bool = True):
    suffix = " --max-discharge-kw 50 --v2g" if v2g else ""
    return ok(
        run,
        f"evvehicle add {code} --fleet NorthDepot --battery-kwh 60" f" --max-charge-kw 100{suffix}",
    )["ev_vehicle"]


def add_pool(
    run: Runner,
    code: str = "POOL-01",
    market: str = "balancing",
    fee: str = "10",
    degradation: str = "0.05",
    minimum: str = "2",
    opened: str = " --opened-on 2026-01-01",
):
    return ok(
        run,
        POOL.format(
            code=code,
            market=market,
            fee=fee,
            degradation=degradation,
            minimum=minimum,
            opened=opened,
        ),
    )["v2gagg_pool"]


def add_member(
    run: Runner,
    code: str = "MEM-01",
    pool: str = "POOL-01",
    vehicle: str = "EV-01",
    export: str = "15",
    floor: str = "30",
    target: str = "80",
):
    return ok(
        run,
        MEMBER.format(
            code=code, pool=pool, vehicle=vehicle, export=export, floor=floor, target=target
        ),
    )["v2gagg_member"]


def active_member(run: Runner, code: str = "MEM-01") -> None:
    ok(run, f"v2gaggmember status {code} active --on 2026-01-03", actor="finance.lead")


def trading_pool(run: Runner) -> None:
    """Pool POOL-01 active with MEM-01/EV-01 and MEM-02/EV-02 active."""
    add_vehicle(run, "EV-01")
    add_vehicle(run, "EV-02")
    add_pool(run)
    add_member(run, "MEM-01", vehicle="EV-01")
    add_member(run, "MEM-02", vehicle="EV-02", export="25")
    active_member(run, "MEM-01")
    active_member(run, "MEM-02")
    ok(run, "v2gaggpool status POOL-01 active")


def test_pool_terms_and_validation(seeded: Runner) -> None:
    pool = add_pool(seeded)
    assert pool["status"] == "draft" and pool["site"] == "SITE-01"
    assert pool["fee_bp"] == 1000 and pool["fee_percent"] == "10.00%"
    assert pool["degradation_micro_cents_per_kwh"] == 5_000_000
    assert pool["active_members"] == 0 and pool["member_shortfall"] == 2
    assert pool["meets_min_members"] is False
    assert err(
        seeded,
        POOL.format(
            code="POOL-02", market="balancing", fee="60", degradation="0.05", minimum="2", opened=""
        ),
    ) == ("v2gagg_fee_out_of_range")
    assert err(
        seeded,
        POOL.format(
            code="POOL-02", market="balancing", fee="10", degradation="0.05", minimum="0", opened=""
        ),
    ) == ("non_positive_value")
    listed = ok(seeded, "v2gaggpool list --site SITE-01 --market balancing")["v2gagg_pools"]
    assert [row["code"] for row in listed] == ["POOL-01"]
    assert err(seeded, "v2gaggpool show POOL-99") == "v2gagg_pool_not_found"


def test_member_terms_and_enrolment_guards(seeded: Runner) -> None:
    add_vehicle(seeded, "EV-01")
    add_vehicle(seeded, "EV-03", v2g=False)
    add_pool(seeded)
    member = add_member(seeded)
    assert member["status"] == "enrolled" and member["pool"] == "POOL-01"
    # 60 kWh battery, 30% floor: 18 kWh kept for the driver, 42 tradable.
    assert member["soc_floor_wh"] == 18_000 and member["tradable_wh"] == 42_000
    assert member["export_headroom_w"] == 35_000
    over = MEMBER.format(
        code="MEM-02", pool="POOL-01", vehicle="EV-01", export="60", floor="30", target="80"
    )
    assert err(seeded, over) == "v2gagg_export_above_vehicle_rating"
    plain = MEMBER.format(
        code="MEM-02", pool="POOL-01", vehicle="EV-03", export="10", floor="30", target="80"
    )
    assert err(seeded, plain) == "v2gagg_vehicle_not_v2g"
    deep = MEMBER.format(
        code="MEM-02", pool="POOL-01", vehicle="EV-01", export="10", floor="95", target="80"
    )
    assert err(seeded, deep) == "v2gagg_soc_floor_out_of_range"
    # The same battery cannot be sold through two pools.
    add_pool(seeded, code="POOL-02", minimum="1")
    elsewhere = MEMBER.format(
        code="MEM-09", pool="POOL-02", vehicle="EV-01", export="10", floor="30", target="80"
    )
    assert err(seeded, elsewhere) == "v2gagg_vehicle_already_enrolled"
    listed = ok(seeded, "v2gaggmember list --pool POOL-01 --vehicle EV-01")["v2gagg_members"]
    assert [row["code"] for row in listed] == ["MEM-01"]


def test_activation_gates_and_second_person(seeded: Runner) -> None:
    add_vehicle(seeded, "EV-01")
    add_vehicle(seeded, "EV-02")
    add_pool(seeded, opened="")
    add_member(seeded, "MEM-01", vehicle="EV-01")
    # Enroller cannot activate their own enrolment.
    assert err(seeded, "v2gaggmember status MEM-01 active --on 2026-01-03") == (
        "segregation_of_duties"
    )
    assert (
        err(seeded, "v2gaggmember status MEM-01 active --on 2026-01-01", actor="finance.lead")
        == "v2gagg_confirmed_before_enrolment"
    )
    active_member(seeded, "MEM-01")
    # No opened_on date yet, and only one of two required members.
    assert err(seeded, "v2gaggpool status POOL-01 active") == "v2gagg_pool_not_opened"
    add_member(seeded, "MEM-02", vehicle="EV-02")
    active_member(seeded, "MEM-02")
    pool = ok(seeded, "v2gaggpool show POOL-01")["v2gagg_pool"]
    assert pool["active_members"] == 2 and pool["meets_min_members"] is True
    assert pool["active_export_limit_w"] == 30_000


def test_pool_lifecycle_and_member_withdrawal(seeded: Runner) -> None:
    trading_pool(seeded)
    pool = ok(seeded, "v2gaggpool show POOL-01")["v2gagg_pool"]
    assert pool["status"] == "active" and pool["active_export_limit_kw"] == "40.000"
    ok(seeded, "v2gaggpool status POOL-01 suspended")
    add_vehicle(seeded, "EV-03")
    paused = MEMBER.format(
        code="MEM-03", pool="POOL-01", vehicle="EV-03", export="10", floor="30", target="80"
    )
    assert err(seeded, paused) == "v2gagg_pool_not_active"
    ok(seeded, "v2gaggpool status POOL-01 active")
    ok(seeded, "v2gaggmember status MEM-02 suspended --on 2026-02-01", actor="finance.lead")
    withdrawn = ok(seeded, "v2gaggmember status MEM-02 withdrawn")["v2gagg_member"]
    assert withdrawn["status"] == "withdrawn"
    assert (
        err(seeded, "v2gaggmember status MEM-02 active --on 2026-02-02", actor="finance.lead")
        == "bad_transition"
    )
    ok(seeded, "v2gaggpool status POOL-01 closed")
    assert err(seeded, "v2gaggpool status POOL-01 active") == "bad_transition"
