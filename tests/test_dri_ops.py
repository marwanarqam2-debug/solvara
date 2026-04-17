"""Green-steel DRI reduction shafts and hydrogen supply trains.

The envelope gates: feed temperature ceilings, the hydrogen
fraction floor and window, one live shaft reference per line,
second-person approval, source purity floors, one live supply
reference per site and retirement blocked by unverified child
records. Quality lots, safety checks and the shaft report live
in ``test_dri_reports``.
"""

from __future__ import annotations

import pytest

from tests.conftest import Runner, err, ok

SHAFT = (
    "drishaft add {code} --site {site} --line-ref {line}"
    " --shaft-ref {shaft} --feed-kind {feed}"
    " --commissioned-on {commissioned} --capacity-kg-day {capacity}"
    " --max-temp-milli-c {temp} --max-pressure-milli-bar {pressure}"
    " --min-h2-fraction-bp {min_h2} --max-h2-fraction-bp {max_h2}"
)
SUPPLY = (
    "drisupply add {code} --site {site} --supply-ref {supply}"
    " --source-kind {source} --commissioned-on {commissioned}"
    " --capacity-nm3-day {capacity} --purity-bp {purity}"
    " --min-delivery-pressure-milli-bar {pressure}"
    " --min-reserve-hours {reserve}"
)


def _shaft_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "site": "SITE-01",
        "line": "L1",
        "shaft": f"S-{code}",
        "feed": "pellet",
        "commissioned": "2026-01-01",
        "capacity": "2000000",
        "temp": "1000000",
        "pressure": "8000",
        "min_h2": "7000",
        "max_h2": "9500",
    }
    fields.update(over)
    return fields


def add_shaft(run: Runner, code: str = "SH-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, SHAFT.format(**_shaft_fields(code, **over)))["dri_shaft"]


def active_shaft(run: Runner, code: str = "SH-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_shaft(run, code, **over)
    return ok(
        run,
        f"drishaft status {code} active --on 2026-01-02",
        actor="plant.lead",
    )["dri_shaft"]


def _supply_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "site": "SITE-01",
        "supply": f"H-{code}",
        "source": "electrolyser",
        "commissioned": "2026-01-01",
        "capacity": "1500000",
        "purity": "9950",
        "pressure": "6000",
        "reserve": "48",
    }
    fields.update(over)
    return fields


def add_supply(run: Runner, code: str = "HS-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, SUPPLY.format(**_supply_fields(code, **over)))["dri_supply"]


def active_supply(run: Runner, code: str = "HS-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_supply(run, code, **over)
    return ok(
        run,
        f"drisupply status {code} active --on 2026-01-02",
        actor="plant.lead",
    )["dri_supply"]


def test_shaft_envelope_and_derived_figures(seeded: Runner) -> None:
    shaft = add_shaft(seeded)
    assert shaft["status"] == "draft"
    assert shaft["site"] == "SITE-01"
    assert shaft["feed_kind"] == "pellet"
    assert shaft["max_temp_c"] == "1000.000"
    assert shaft["max_pressure_bar"] == "8.000"
    assert shaft["h2_window_bp"] == 2500
    assert shaft["temp_headroom_milli_c"] == 50000
    assert shaft["capacity_tonnes_day"] == 2000
    assert shaft["lots"] == 0
    assert shaft["verified_output_kg"] == 0
    assert shaft["prime_share_bp"] is None
    assert shaft["reject_bp"] is None
    assert shaft["specific_h2_milli_nm3_per_kg"] is None
    assert shaft["safety_checks"] == 0
    assert shaft["last_checked_on"] is None
    assert shaft["approved_by"] is None


def test_shaft_feed_temperature_ceilings(seeded: Runner) -> None:
    ceilings = {
        "pellet": 1050000,
        "lump": 1000000,
        "fines": 950000,
        "blend": 1025000,
    }
    for index, (feed, ceiling) in enumerate(ceilings.items()):
        edge = add_shaft(
            seeded,
            f"SH-E{index}",
            feed=feed,
            temp=str(ceiling),
            shaft=f"S-E{index}",
        )
        assert edge["temp_headroom_milli_c"] == 0
        code = err(
            seeded,
            SHAFT.format(
                **_shaft_fields(
                    f"SH-X{index}",
                    feed=feed,
                    temp=str(ceiling + 1),
                    shaft=f"S-X{index}",
                )
            ),
        )
        assert code == "dri_temp_above_feed_ceiling"


def test_shaft_hydrogen_window_gates(seeded: Runner) -> None:
    assert (
        err(seeded, SHAFT.format(**_shaft_fields("SH-A", min_h2="4999")))
        == "dri_h2_fraction_below_floor"
    )
    assert (
        err(
            seeded,
            SHAFT.format(**_shaft_fields("SH-B", min_h2="9500", max_h2="9500")),
        )
        == "dri_h2_window_inverted"
    )
    assert (
        err(
            seeded,
            SHAFT.format(**_shaft_fields("SH-C", min_h2="9600", max_h2="9500")),
        )
        == "dri_h2_window_inverted"
    )
    floor = add_shaft(seeded, "SH-D", min_h2="5000", max_h2="10000")
    assert floor["h2_window_bp"] == 5000


def test_shaft_range_gates(seeded: Runner) -> None:
    cases = [
        ("capacity", "999", "dri_capacity_kg_day_out_of_range"),
        ("capacity", "10000001", "dri_capacity_kg_day_out_of_range"),
        ("temp", "699999", "dri_max_temp_milli_c_out_of_range"),
        ("temp", "1200001", "dri_max_temp_milli_c_out_of_range"),
        ("pressure", "999", "dri_max_pressure_milli_bar_out_of_range"),
        ("pressure", "20001", "dri_max_pressure_milli_bar_out_of_range"),
        ("min_h2", "-1", "dri_min_h2_fraction_bp_out_of_range"),
        ("max_h2", "10001", "dri_max_h2_fraction_bp_out_of_range"),
    ]
    for index, (field, value, expected) in enumerate(cases):
        code = err(
            seeded,
            SHAFT.format(**_shaft_fields(f"SH-R{index}", **{field: value})),
        )
        assert code == expected, (field, value)


def test_shaft_duplicate_live_ref_and_reuse_after_retire(seeded: Runner) -> None:
    add_shaft(seeded, "SH-01", shaft="S-1")
    assert (
        err(seeded, SHAFT.format(**_shaft_fields("SH-02", shaft="S-1")))
        == "dri_shaft_duplicate_ref"
    )
    ok(seeded, "drishaft status SH-01 retired --on 2026-02-01", actor="plant.lead")
    reused = add_shaft(seeded, "SH-02", shaft="S-1")
    assert reused["status"] == "draft"
    # A different line may reuse the shaft reference while live.
    other = add_shaft(seeded, "SH-03", line="L2", shaft="S-1")
    assert other["line_ref"] == "L2"


def test_shaft_approval_is_second_person_and_dated(seeded: Runner) -> None:
    add_shaft(seeded)
    assert err(seeded, "drishaft status SH-01 active --on 2026-01-02") != ""
    assert (
        err(
            seeded,
            "drishaft status SH-01 active --on 2025-12-31",
            actor="plant.lead",
        )
        == "dri_shaft_activated_before_commissioned"
    )
    active = ok(seeded, "drishaft status SH-01 active --on 2026-01-02", actor="plant.lead")
    assert active["dri_shaft"]["approved_by"] == "plant.lead"
    assert active["dri_shaft"]["approved_on"] == "2026-01-02"
    # Suspend and reactivate without a second approval.
    ok(seeded, "drishaft status SH-01 suspended --on 2026-01-03")
    back = ok(seeded, "drishaft status SH-01 active --on 2026-01-04")
    assert back["dri_shaft"]["approved_on"] == "2026-01-02"


def test_shaft_invalid_transitions(seeded: Runner) -> None:
    add_shaft(seeded)
    assert err(seeded, "drishaft status SH-01 suspended --on 2026-01-02") != ""
    assert err(seeded, "drishaft status SH-01 draft --on 2026-01-02") != ""
    ok(seeded, "drishaft status SH-01 retired --on 2026-01-05", actor="plant.lead")
    assert err(seeded, "drishaft status SH-01 active --on 2026-01-06", actor="plant.lead") != ""


def test_supply_derived_figures(seeded: Runner) -> None:
    supply = add_supply(seeded)
    assert supply["status"] == "draft"
    assert supply["source_kind"] == "electrolyser"
    assert supply["min_delivery_pressure_bar"] == "6.000"
    assert supply["purity_class"] == "ultra"
    assert supply["purity_headroom_bp"] == 50
    assert supply["reserve_nm3"] == 3000000
    assert supply["hourly_capacity_nm3"] == 62500
    assert supply["lots"] == 0
    assert supply["verified_h2_nm3"] == 0
    assert supply["largest_lot_bp"] == 0


def test_supply_purity_floors_by_source(seeded: Runner) -> None:
    floors = {
        "electrolyser": 9900,
        "storage": 9500,
        "pipeline": 9000,
        "blend": 8000,
    }
    for index, (source, floor) in enumerate(floors.items()):
        edge = add_supply(
            seeded,
            f"HS-E{index}",
            source=source,
            purity=str(floor),
            supply=f"H-E{index}",
        )
        assert edge["purity_headroom_bp"] == 0
        code = err(
            seeded,
            SUPPLY.format(
                **_supply_fields(
                    f"HS-X{index}",
                    source=source,
                    purity=str(floor - 1),
                    supply=f"H-X{index}",
                )
            ),
        )
        assert code == "dri_purity_below_source_floor"


def test_supply_range_gates(seeded: Runner) -> None:
    cases = [
        ("capacity", "999", "dri_capacity_nm3_day_out_of_range"),
        ("capacity", "10000001", "dri_capacity_nm3_day_out_of_range"),
        ("purity", "4999", "dri_purity_bp_out_of_range"),
        ("purity", "10001", "dri_purity_bp_out_of_range"),
        ("pressure", "999", "dri_min_delivery_pressure_milli_bar_out_of_range"),
        ("pressure", "20001", "dri_min_delivery_pressure_milli_bar_out_of_range"),
        ("reserve", "0", "dri_min_reserve_hours_out_of_range"),
        ("reserve", "721", "dri_min_reserve_hours_out_of_range"),
    ]
    for index, (field, value, expected) in enumerate(cases):
        code = err(
            seeded,
            SUPPLY.format(**_supply_fields(f"HS-R{index}", **{field: value})),
        )
        assert code == expected, (field, value)


def test_supply_duplicate_live_ref(seeded: Runner) -> None:
    add_supply(seeded, "HS-01", supply="H-1")
    assert (
        err(seeded, SUPPLY.format(**_supply_fields("HS-02", supply="H-1")))
        == "dri_supply_duplicate_ref"
    )
    ok(seeded, "drisupply status HS-01 retired --on 2026-02-01", actor="plant.lead")
    assert add_supply(seeded, "HS-02", supply="H-1")["status"] == "draft"


def test_supply_approval_second_person(seeded: Runner) -> None:
    add_supply(seeded)
    assert err(seeded, "drisupply status HS-01 active --on 2026-01-02") != ""
    assert (
        err(
            seeded,
            "drisupply status HS-01 active --on 2025-12-31",
            actor="plant.lead",
        )
        == "dri_supply_activated_before_commissioned"
    )
    active = active_supply(seeded, "HS-02")
    assert active["approved_by"] == "plant.lead"


def test_shaft_and_supply_listing_filters(seeded: Runner) -> None:
    active_shaft(seeded, "SH-01")
    add_shaft(seeded, "SH-02", feed="fines", temp="900000", line="L2")
    add_supply(seeded, "HS-01")
    add_supply(seeded, "HS-02", source="blend", purity="8500")
    shafts = ok(seeded, "drishaft list --feed-kind pellet")["dri_shafts"]
    assert [row["code"] for row in shafts] == ["SH-01"]
    shafts = ok(seeded, "drishaft list --status draft")["dri_shafts"]
    assert [row["code"] for row in shafts] == ["SH-02"]
    supplies = ok(seeded, "drisupply list --source-kind blend")["dri_supplies"]
    assert [row["code"] for row in supplies] == ["HS-02"]
    shown = ok(seeded, "drishaft show SH-01")["dri_shaft"]
    assert shown["status"] == "active"
    assert err(seeded, "drishaft show SH-99") == "dri_shaft_not_found"
    assert err(seeded, "drisupply show HS-99") == "dri_supply_not_found"


@pytest.mark.parametrize("feed", ["pellet", "lump", "fines", "blend"])
def test_every_feed_kind_registers(seeded: Runner, feed: str) -> None:
    shaft = add_shaft(seeded, feed=feed, temp="900000")
    assert shaft["feed_kind"] == feed
