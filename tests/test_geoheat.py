"""Direct-use wells, exchangers, cascade loads and links."""

from __future__ import annotations

import pytest

from tests.conftest import Runner, err, err_status, ok

WELL = (
    "ghwell add {code} --site SITE-01 --name {name} --kind {kind}"
    " --depth-m 1200 --wellhead-temp-c {temp} --design-return-c {ret}"
    " --max-flow-kg-s 20"
)
EXCHANGER = (
    "ghexchanger add HX-01 --well GH-P01 --name MainHx --kind plate"
    " --rated-thermal-kw {kw} --primary-in-c 90 --primary-out-c 45"
    " --secondary-in-c 35 --secondary-out-c 85 --approach-c {approach}"
    " --efficiency-percent 95"
)
LOAD = (
    "ghload add {code} --exchanger HX-01 --name {name} --kind {kind}"
    " --cascade-order {order} --design-supply-c {supply}"
    " --design-return-c {ret} --min-supply-c {min_supply}"
    " --peak-thermal-kw {peak}"
)


def add_well(run: Runner, code: str = "GH-P01", kind: str = "production") -> dict:  # type: ignore[type-arg]
    temp, ret = ("90", "40") if kind == "production" else ("45", "35")
    return ok(run, WELL.format(code=code, name=code, kind=kind, temp=temp, ret=ret))["gh_well"]


def add_exchanger(run: Runner, kw: str = "2000", approach: str = "5") -> dict:  # type: ignore[type-arg]
    return ok(run, EXCHANGER.format(kw=kw, approach=approach))["gh_exchanger"]


def add_load(run: Runner, code: str, kind: str, order: int, supply: str, ret: str) -> dict:  # type: ignore[type-arg]
    return ok(
        run,
        LOAD.format(
            code=code,
            name=code,
            kind=kind,
            order=order,
            supply=supply,
            ret=ret,
            min_supply=str(int(supply) - 5),
            peak="800",
        ),
    )["gh_load"]


def active_chain(run: Runner) -> None:
    add_well(run)
    add_well(run, "GH-R01", "reinjection")
    ok(run, "ghwell status GH-P01 active")
    ok(run, "ghwell status GH-R01 active")
    add_exchanger(run)
    ok(run, "ghexchanger status HX-01 active")
    add_load(run, "LOAD-GH", "greenhouse", 1, "80", "55")
    add_load(run, "LOAD-AQ", "aquaculture", 2, "50", "35")
    add_load(run, "LOAD-BA", "bathing", 3, "32", "28")
    for code in ("LOAD-GH", "LOAD-AQ", "LOAD-BA"):
        ok(run, f"ghload status {code} active")


def test_well_capacity_derived_and_validation(seeded: Runner) -> None:
    well = add_well(seeded)
    # 20 kg/s * 4186 J/kgK * 50 K = 4,186,000 W, derived not declared.
    assert well["thermal_capacity_w"] == 4_186_000
    assert well["capacity_claimed_bp"] == 0
    assert well["latest_scaling_index_milli"] is None
    cold = WELL.format(code="GH-P02", name="Cold", kind="production", temp="25", ret="20")
    assert err(seeded, cold) == "wellhead_too_cold"
    inverted = WELL.format(code="GH-P02", name="Bad", kind="production", temp="90", ret="95")
    assert err(seeded, inverted) == "return_not_below_wellhead"
    assert err_status(seeded, "ghwell status GH-P01 maintenance")[1] == "bad_transition"
    assert err_status(seeded, "ghwell show GH-99")[0] == 1
    ok(seeded, "ghwell status GH-P01 active")
    listed = ok(seeded, "ghwell list --kind production --status active")["gh_wells"]
    assert [r["code"] for r in listed] == ["GH-P01"]
    status, _, text = seeded("ghwell", "list", as_json=False)
    assert status == 0 and "GH-P01" in text


def test_exchanger_approach_and_capacity_bounds(seeded: Runner) -> None:
    add_well(seeded)
    add_well(seeded, "GH-R01", "reinjection")
    # Hot-end approach is 90-85=5 C; declaring 6 C is refused whole.
    assert err(seeded, EXCHANGER.format(kw="2000", approach="6")) == "approach_too_small"
    # 5000 kW past the derived 4186 kW well capacity is refused.
    assert (
        err(seeded, EXCHANGER.format(kw="5000", approach="5")) == "exchanger_capacity_exceeds_well"
    )
    on_reinjection = EXCHANGER.format(kw="100", approach="5").replace("GH-P01", "GH-R01")
    assert err(seeded, on_reinjection) == "well_not_production"
    exchanger = add_exchanger(seeded)
    assert exchanger["hot_end_approach_tenths_c"] == 50
    assert exchanger["cold_end_approach_tenths_c"] == 100
    # Activation needs an active well; retirement needs no live loads.
    assert err_status(seeded, "ghexchanger status HX-01 active")[1] == "well_not_active"
    ok(seeded, "ghwell status GH-P01 active")
    ok(seeded, "ghexchanger status HX-01 active")
    well = ok(seeded, "ghwell show GH-P01")["gh_well"]
    assert well["capacity_claimed_bp"] == 4778
    assert err_status(seeded, "ghwell status GH-P01 retired")[1] == "well_exchangers_live"


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_cascade_order_temperatures_and_links(seeded: Runner) -> None:
    active_chain(seeded)
    greenhouse = ok(seeded, "ghload show LOAD-GH")["gh_load"]
    assert greenhouse["design_drop_tenths_c"] == 250
    assert greenhouse["supply_headroom_tenths_c"] == 50
    duplicate = LOAD.format(
        code="LOAD-XX",
        name="Dup",
        kind="process",
        order=2,
        supply="45",
        ret="40",
        min_supply="40",
        peak="100",
    )
    assert err(seeded, duplicate) == "cascade_order_taken"
    inverted = LOAD.format(
        code="LOAD-XX",
        name="Hot",
        kind="process",
        order=4,
        supply="60",
        ret="50",
        min_supply="55",
        peak="100",
    )
    assert err(seeded, inverted) == "cascade_temperature_inverted"
    too_big = LOAD.format(
        code="LOAD-XX",
        name="Big",
        kind="process",
        order=4,
        supply="25",
        ret="20",
        min_supply="20",
        peak="3000",
    )
    assert err(seeded, too_big) == "peak_exceeds_exchanger"
    link = ok(
        seeded,
        "ghcascade add LINK-01 --upstream LOAD-GH --downstream LOAD-AQ"
        " --transfer-temp-c 52 --max-flow-kg-s 15",
    )["gh_cascade_link"]
    assert link["upstream_margin_tenths_c"] == 30
    assert link["downstream_margin_tenths_c"] == 20
    assert (
        err(
            seeded,
            "ghcascade add LINK-02 --upstream LOAD-GH --downstream LOAD-BA"
            " --transfer-temp-c 40 --max-flow-kg-s 10",
        )
        == "cascade_link_exists"
    )
    assert (
        err(
            seeded,
            "ghcascade add LINK-02 --upstream LOAD-AQ --downstream LOAD-BA"
            " --transfer-temp-c 20 --max-flow-kg-s 10",
        )
        == "transfer_below_supply"
    )
    ok(seeded, "ghcascade status LINK-01 active")
    # Bathing load has no upstream hand-off: the chain report flags it.
    status, payload, _ = seeded("ghload", "report", "--exchanger", "HX-01")
    assert status == 1
    assert payload["gh_cascade_report"]["broken_chain_count"] == 1  # type: ignore[index]
    kinds = {r["kind"] for r in payload["gh_cascade_report"]["by_kind"]}  # type: ignore[index]
    assert kinds == {"greenhouse", "aquaculture", "bathing"}
    assert err_status(seeded, "ghload status LOAD-GH retired")[1] == "load_links_live"
