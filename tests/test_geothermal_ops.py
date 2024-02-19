"""Geothermal reinjection, workovers, output, heat sales, reports."""

from __future__ import annotations

from tests.conftest import Runner, assert_cli_surface, entity_factory, err, err_status, ok
from tests.test_geothermal import active_plant

add_reinjection = entity_factory(
    ("georeinject", "add"),
    {
        "--plant": "GP-01",
        "--period-start": "2026-03-01",
        "--period-end": "2026-04-01",
        "--produced-kg": "1000000",
        "--reinjected-kg": "960000",
        "--vented-kg": "10000",
    },
    "geo_reinjection_record",
    "RJ-01",
)
add_workover = entity_factory(
    ("geoworkover", "add"),
    {
        "--well": "PW-01",
        "--kind": "scale_removal",
        "--scheduled-on": "2026-05-01",
        "--cost-usd": "250000",
    },
    "geo_workover",
    "WO-GEO-01",
)
add_output = entity_factory(
    ("geooutput", "add"),
    {
        "--plant": "GP-01",
        "--period-start": "2026-03-01",
        "--period-end": "2026-04-01",
        "--electric-kwh": "5000000",
        "--heat-kwh": "20000000",
    },
    "geo_output_record",
    "OUT-GEO-01",
)
add_sale = entity_factory(
    ("geoheatsale", "add"),
    {
        "--output": "OUT-GEO-01",
        "--buyer": "DistrictHeat",
        "--heat-kwh": "10000000",
        "--price-usd-per-kwh": "0.03",
    },
    "geo_heat_sale",
    "HS-01",
)


def confirmed_output(run: Runner) -> dict:  # type: ignore[type-arg]
    output = add_output(run)
    assert output["capacity_factor_bp"] == 6720  # 5 GWh of 10 MW over 31 days
    return ok(run, "geooutput status OUT-GEO-01 confirmed", actor="finance.lead")[
        "geo_output_record"
    ]


def test_reinjection_compliance_and_waiver(seeded: Runner) -> None:
    active_plant(seeded)
    record = add_reinjection(seeded)
    assert record["compliance_bp"] == 9600 and record["meets_target"] is True
    assert record["unaccounted_kg"] == 30000 and record["shortfall_kg"] == 0
    assert err(seeded, "georeinject status RJ-01 confirmed") == "segregation_of_duties"
    confirmed = ok(seeded, "georeinject status RJ-01 confirmed", actor="env.lead")[
        "geo_reinjection_record"
    ]
    assert confirmed["confirmed_on"] == "2026-04-01"
    # Shortfall: confirmation refused without a waiver, allowed with one.
    short = add_reinjection(
        seeded,
        "RJ-02",
        **{
            "--period-start": "2026-04-01",
            "--period-end": "2026-05-01",
            "--reinjected-kg": "900000",
        },
    )
    assert short["meets_target"] is False and short["shortfall_kg"] == 50000
    assert err(seeded, "georeinject status RJ-02 confirmed", actor="env.lead") == (
        "reinjection_shortfall"
    )
    waived = ok(
        seeded,
        "georeinject status RJ-02 confirmed --waiver-reason InjectionWellTrip",
        actor="env.lead",
    )["geo_reinjection_record"]
    assert waived["waiver_reason"] == "InjectionWellTrip"
    # Mass balance and overlap are refused, never clamped.
    status, code = err_status(
        seeded,
        "georeinject add RJ-03 --plant GP-01 --period-start 2026-05-01"
        " --period-end 2026-06-01 --produced-kg 100 --reinjected-kg 90 --vented-kg 20",
    )
    assert (status, code) == (2, "mass_balance_exceeded")
    status, code = err_status(
        seeded,
        "georeinject add RJ-04 --plant GP-01 --period-start 2026-03-15"
        " --period-end 2026-04-15 --produced-kg 100 --reinjected-kg 100",
    )
    assert (status, code) == (1, "reinjection_overlap")


def test_workover_moves_well_and_needs_third_hand(seeded: Runner) -> None:
    active_plant(seeded)
    workover = add_workover(seeded)
    assert workover["cost_cents"] == 25_000_000
    assert err(seeded, "geoworkover status WO-GEO-01 approved") == "segregation_of_duties"
    ok(seeded, "geoworkover status WO-GEO-01 approved --on 2026-04-15", actor="geo.lead")
    # Well is still active: starting is refused and nothing moves.
    assert err(seeded, "geoworkover status WO-GEO-01 in_progress") == "well_not_shut_in"
    assert ok(seeded, "geowell show PW-01")["geo_well"]["status"] == "active"
    ok(seeded, "geowell status PW-01 shut_in")
    ok(seeded, "geoworkover status WO-GEO-01 in_progress")
    assert ok(seeded, "geowell show PW-01")["geo_well"]["status"] == "workover"
    # Creator and approver both refused sign-off; well stays in workover.
    assert err(seeded, "geoworkover status WO-GEO-01 completed --on 2026-05-10") == (
        "segregation_of_duties"
    )
    assert (
        err(seeded, "geoworkover status WO-GEO-01 completed --on 2026-05-10", actor="geo.lead")
        == "segregation_of_duties"
    )
    assert ok(seeded, "geowell show PW-01")["geo_well"]["status"] == "workover"
    done = ok(seeded, "geoworkover status WO-GEO-01 completed --on 2026-05-10", actor="qa.lead")[
        "geo_workover"
    ]
    assert done["completed_by"] == "qa.lead"
    assert ok(seeded, "geowell show PW-01")["geo_well"]["status"] == "shut_in"
    # One open workover per well.
    add_workover(seeded, "WO-GEO-02")
    status, code = err_status(
        seeded,
        "geoworkover add WO-GEO-03 --well PW-01 --kind inspection"
        " --scheduled-on 2026-06-01 --cost-usd 1000",
    )
    assert (status, code) == (1, "workover_already_open")
    ok(seeded, "geoworkover status WO-GEO-02 cancelled")


def test_output_caps_and_heat_sale_settlement(seeded: Runner) -> None:
    active_plant(seeded)
    status, code = err_status(
        seeded,
        "geooutput add OUT-GEO-09 --plant GP-01 --period-start 2026-03-01"
        " --period-end 2026-04-01 --electric-kwh 99999999 --heat-kwh 1",
    )
    assert (status, code) == (2, "output_exceeds_rated")
    output = add_output(seeded)
    assert output["heat_unsold_wh"] == 20_000_000_000
    # Heat cannot be sold against draft output.
    status, code = err_status(
        seeded,
        "geoheatsale add HS-09 --output OUT-GEO-01 --buyer Town"
        " --heat-kwh 1000 --price-usd-per-kwh 0.03",
    )
    assert (status, code) == (1, "output_not_confirmed")
    assert err(seeded, "geooutput status OUT-GEO-01 confirmed") == "segregation_of_duties"
    ok(seeded, "geooutput status OUT-GEO-01 confirmed", actor="finance.lead")
    sale = add_sale(seeded)
    assert sale["amount_cents"] == 30_000_000 and sale["share_of_output_bp"] == 5000
    # Overselling confirmed heat is refused whole.
    status, code = err_status(
        seeded,
        "geoheatsale add HS-02 --output OUT-GEO-01 --buyer Town"
        " --heat-kwh 10000001 --price-usd-per-kwh 0.03",
    )
    assert (status, code) == (1, "heat_oversold")
    assert err(seeded, "geoheatsale status HS-01 confirmed") == "segregation_of_duties"
    ok(seeded, "geoheatsale status HS-01 confirmed --on 2026-04-05", actor="finance.lead")
    assert (
        err(seeded, "geoheatsale status HS-01 settled --on 2026-04-20", actor="finance.lead")
        == "segregation_of_duties"
    )
    settled = ok(seeded, "geoheatsale status HS-01 settled --on 2026-04-20", actor="treasury")[
        "geo_heat_sale"
    ]
    assert settled["status"] == "settled"
    shown = ok(seeded, "geooutput show OUT-GEO-01")["geo_output_record"]
    assert shown["heat_sold_wh"] == 10_000_000_000
    assert shown["heat_unsold_wh"] == 10_000_000_000


def _verified_reading(run: Runner, code: str, at: str, pressure: str) -> None:
    ok(
        run,
        f"georeading add {code} --well PW-01 --read-at {at} --pressure-bar {pressure}"
        " --temp-c 245 --flow-kg-s 55 --enthalpy-kj-kg 1000",
    )
    ok(run, f"georeading status {code} verified", actor="geo.lead")


def test_decline_report_flags_fast_decline(seeded: Runner) -> None:
    active_plant(seeded)
    _verified_reading(seeded, "RD-01", "2025-03-01T00:00:00Z", "40")
    _verified_reading(seeded, "RD-02", "2026-03-01T00:00:00Z", "36")
    status, payload, _ = seeded("georeport", "decline", "--plant", "GP-01")
    assert status == 1
    report = payload["geo_decline"]  # type: ignore[index]
    well = next(w for w in report["wells"] if w["well"] == "PW-01")
    assert well["pressure_change_bp"] == -1000
    assert well["annualised_pressure_decline_bp"] == 1000
    assert well["concern"] is True and report["has_concern"] is True
    # A looser threshold clears the concern (still above min pressure).
    status, payload, _ = seeded(
        "georeport", "decline", "--plant", "GP-01", "--decline-threshold-percent", "15"
    )
    assert status == 0
    assert payload["geo_decline"]["has_concern"] is False  # type: ignore[index]


def test_compliance_and_summary_reports(seeded: Runner) -> None:
    active_plant(seeded)
    add_reinjection(seeded)
    ok(seeded, "georeinject status RJ-01 confirmed", actor="env.lead")
    status, payload, _ = seeded("georeport", "compliance")
    assert status == 0
    plant = payload["geo_compliance"]["plants"][0]  # type: ignore[index]
    assert plant["compliance_bp"] == 9600 and plant["compliant"] is True
    # A verified high-risk brine sample breaks compliance.
    ok(
        seeded,
        "geobrine add BR-01 --well PW-01 --sampled-on 2026-03-02 --ph 6.5"
        " --silica-mg-l 600 --chloride-mg-l 1000 --tds-mg-l 6000 --scaling-index 0.2",
    )
    ok(seeded, "geobrine status BR-01 verified --on 2026-03-03", actor="lab.lead")
    status, payload, _ = seeded("georeport", "compliance")
    assert status == 1
    assert payload["geo_compliance"]["has_violations"] is True  # type: ignore[index]
    # Summary: overdue planned workover exits 1.
    confirmed_output(seeded)
    add_workover(seeded)
    status, payload, _ = seeded("georeport", "summary", "--as-of", "2026-06-01")
    assert status == 1
    summary = payload["geo_summary"]  # type: ignore[index]
    assert summary["plant_count"] == 1 and summary["well_count"] == 3
    assert summary["confirmed_electric_wh"] == 5_000_000_000
    assert summary["overdue_workover_count"] == 1


def test_cli_surface_and_schema(seeded: Runner) -> None:
    from solvara.schema import SCHEMA_VERSION
    from solvara.tables import TABLE_ORDER

    assert SCHEMA_VERSION >= 43
    assert SCHEMA_VERSION >= 41
    for table in (
        "geo_plants",
        "geo_wells",
        "geo_reservoir_readings",
        "geo_brine_samples",
        "geo_reinjection_records",
        "geo_workovers",
        "geo_output_records",
        "geo_heat_sales",
    ):
        assert table in TABLE_ORDER
    groups = (
        "geoplant",
        "geowell",
        "georeading",
        "geobrine",
        "georeinject",
        "geoworkover",
        "geooutput",
        "geoheatsale",
    )
    assert_cli_surface(
        {f"{g} {a}" for g in groups for a in ("add", "status")},
        {f"{g} {a}" for g in groups for a in ("list", "show")}
        | {"georeport decline", "georeport compliance", "georeport summary"},
    )
    # Text mode renders without JSON.
    active_plant(seeded)
    status, _, text = seeded("geoplant", "list", as_json=False)
    assert status == 0 and "GP-01" in text


def test_output_period_zero_heat_and_overlap_guards(seeded: Runner) -> None:
    active_plant(seeded)
    base = "geooutput add OUT-GEO-01 --plant GP-01"
    assert (
        err(
            seeded,
            f"{base} --period-start 2026-04-01 --period-end 2026-03-01"
            " --electric-kwh 1 --heat-kwh 1",
        )
        == "bad_period"
    )
    assert (
        err(
            seeded,
            f"{base} --period-start 2026-03-01 --period-end 2026-04-01"
            " --electric-kwh 0 --heat-kwh 0",
        )
        == "zero_output"
    )
    # 80 MW thermal over 31 days caps heat at 59,520,000 kWh.
    assert (
        err(
            seeded,
            f"{base} --period-start 2026-03-01 --period-end 2026-04-01"
            " --electric-kwh 1 --heat-kwh 59520001",
        )
        == "heat_exceeds_capacity"
    )
    add_output(seeded)
    assert (
        err(
            seeded,
            "geooutput add OUT-GEO-02 --plant GP-01 --period-start 2026-03-15"
            " --period-end 2026-04-15 --electric-kwh 1 --heat-kwh 1",
        )
        == "output_overlap"
    )
    assert (
        err(
            seeded,
            "geooutput status OUT-GEO-01 confirmed --on 2026-03-15",
            actor="finance.lead",
        )
        == "confirmed_before_period_end"
    )


def test_output_void_draft_only(seeded: Runner) -> None:
    active_plant(seeded)
    add_output(seeded)
    voided = ok(seeded, "geooutput status OUT-GEO-01 void")["geo_output_record"]
    assert voided["status"] == "void"
    # Once confirmed (and therefore saleable) an output cannot void.
    add_output(
        seeded,
        "OUT-GEO-02",
        **{"--period-start": "2026-04-01", "--period-end": "2026-05-01"},
    )
    ok(seeded, "geooutput status OUT-GEO-02 confirmed", actor="finance.lead")
    assert err(seeded, "geooutput status OUT-GEO-02 void") == "bad_transition"


def test_heat_sale_settled_before_confirmed(seeded: Runner) -> None:
    active_plant(seeded)
    confirmed_output(seeded)
    add_sale(seeded)
    ok(seeded, "geoheatsale status HS-01 confirmed --on 2026-04-05", actor="finance.lead")
    assert (
        err(
            seeded,
            "geoheatsale status HS-01 settled --on 2026-04-01",
            actor="treasury",
        )
        == "settled_before_confirmed"
    )
    settled = ok(seeded, "geoheatsale status HS-01 settled --on 2026-04-05", actor="treasury")[
        "geo_heat_sale"
    ]
    assert settled["status"] == "settled" and settled["settled_on"] == "2026-04-05"
