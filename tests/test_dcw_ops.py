"""Data-centre waste-heat recovery plants, exchangers and runs.

The envelope gates: source rated/flow/supply-promise caps and
the efficiency-promise floor, return below supply, one live
plant reference per hall, second-person approval, exchanger
grade and result derived from measured evidence, degraded or
failed units refused approval, and delivery runs deriving
recovered power, energy, efficiency share and grade under
exact flow, temperature, rating and IT-load gates. Water
checks and the plant report live in ``test_dcw_reports``.
"""

from __future__ import annotations

import pytest

from tests.conftest import Runner, err, ok

PLANT = (
    "dcwplant add {code} --site {site} --hall-ref {hall}"
    " --plant-ref {ref} --source-kind {source}"
    " --sink-kind {sink} --commissioned-on {commissioned}"
    " --rated-recovery-kw-milli {rated}"
    " --max-flow-l-s-milli {flow}"
    " --min-supply-temp-milli-c {supply}"
    " --max-return-temp-milli-c {ret}"
    " --min-efficiency-bp {efficiency}"
)
EXCHANGER = (
    "dcwexchanger add {code} --plant {plant}"
    " --exchanger-ref {ref} --exchanger-kind {kind}"
    " --installed-on {installed} --rated-kw-milli {rated}"
    " --effectiveness-bp {effectiveness}"
    " --approach-temp-milli-c {approach}"
    " --pressure-drop-milli-bar {drop}"
)
RUN = (
    "dcwrun add {code} --plant {plant} --exchanger {exchanger}"
    " --sink-ref {sink} --run-ref {ref} --ran-on {ran}"
    " --duration-minutes {duration} --flow-l-s-milli {flow}"
    " --supply-temp-milli-c {supply}"
    " --return-temp-milli-c {ret} --it-load-kw-milli {load}"
)


def _plant_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "site": "SITE-01",
        "hall": "H1",
        "ref": f"P-{code}",
        "source": "liquid_loop",
        "sink": "greenhouse",
        "commissioned": "2026-01-01",
        "rated": "50000000",
        "flow": "500000",
        "supply": "45000",
        "ret": "35000",
        "efficiency": "5000",
    }
    fields.update(over)
    return fields


def add_plant(run: Runner, code: str = "DCW-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, PLANT.format(**_plant_fields(code, **over)))["dcw_plant"]


def active_plant(run: Runner, code: str = "DCW-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_plant(run, code, **over)
    return ok(run, f"dcwplant status {code} active --on 2026-01-02", actor="qa.lead")["dcw_plant"]


def _exchanger_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "plant": "DCW-01",
        "ref": f"HX-{code}",
        "kind": "plate",
        "installed": "2026-01-03",
        "rated": "40000000",
        "effectiveness": "9200",
        "approach": "2500",
        "drop": "60000",
    }
    fields.update(over)
    return fields


def add_exchanger(run: Runner, code: str = "HX-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, EXCHANGER.format(**_exchanger_fields(code, **over)))["dcw_exchanger"]


def approved_exchanger(run: Runner, code: str = "HX-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_exchanger(run, code, **over)
    return ok(run, f"dcwexchanger status {code} approved --on 2026-01-04", actor="qa.lead")[
        "dcw_exchanger"
    ]


def _run_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "plant": "DCW-01",
        "exchanger": "HX-01",
        "sink": "GH-01",
        "ref": f"RUN-{code}",
        "ran": "2026-01-05",
        "duration": "600",
        "flow": "100000",
        "supply": "50000",
        "ret": "30000",
        "load": "12000000",
    }
    fields.update(over)
    return fields


def add_run(run: Runner, code: str = "RUN-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, RUN.format(**_run_fields(code, **over)))["dcw_run"]


def test_plant_envelope_and_second_person_approval(seeded: Runner) -> None:
    plant = add_plant(seeded)
    assert plant["status"] == "draft"
    assert plant["approved_by"] is None
    assert plant["runs"] == 0 and plant["unverified_count"] == 0
    # The creator may not approve their own plant.
    assert err(seeded, "dcwplant status DCW-01 active --on 2026-01-02") == "segregation_of_duties"
    active = ok(seeded, "dcwplant status DCW-01 active --on 2026-01-02", actor="qa.lead")[
        "dcw_plant"
    ]
    assert active["status"] == "active" and active["approved_by"] == "qa.lead"
    # One live plant reference per hall.
    assert (
        err(seeded, PLANT.format(**_plant_fields("DCW-02", ref="P-DCW-01")))
        == "dcw_plant_duplicate_ref"
    )


@pytest.mark.parametrize(
    ("over", "code"),
    [
        ({"source": "crac_air", "rated": "20000001"}, "dcw_rated_above_source"),
        (
            {
                "source": "crac_air",
                "rated": "10000000",
                "flow": "200001",
                "supply": "40000",
                "efficiency": "3000",
            },
            "dcw_flow_above_source",
        ),
        ({"supply": "60001"}, "dcw_supply_promise_too_hot"),
        (
            {
                "source": "crac_air",
                "rated": "10000000",
                "flow": "100000",
                "supply": "45001",
                "efficiency": "3000",
            },
            "dcw_supply_promise_too_hot",
        ),
        ({"ret": "45000"}, "dcw_return_not_below_supply"),
        ({"efficiency": "3999"}, "dcw_efficiency_promise_too_low"),
        ({"source": "immersion", "efficiency": "4999"}, "dcw_efficiency_promise_too_low"),
        ({"rated": "999"}, "dcw_rated_recovery_kw_milli_out_of_range"),
        ({"flow": "99"}, "dcw_max_flow_l_s_milli_out_of_range"),
        ({"supply": "19999"}, "dcw_min_supply_temp_milli_c_out_of_range"),
        ({"efficiency": "9501"}, "dcw_min_efficiency_bp_out_of_range"),
    ],
)
def test_plant_envelope_gates(seeded: Runner, over: dict[str, str], code: str) -> None:
    assert err(seeded, PLANT.format(**_plant_fields("DCW-09", **over))) == code


def test_plant_activation_before_commissioned(seeded: Runner) -> None:
    add_plant(seeded)
    assert (
        err(seeded, "dcwplant status DCW-01 active --on 2025-12-31", actor="qa.lead")
        == "dcw_plant_activated_before_commissioned"
    )


def test_exchanger_grade_result_and_approval(seeded: Runner) -> None:
    active_plant(seeded)
    prime = add_exchanger(seeded)
    assert prime["grade"] == "prime" and prime["result"] == "pass" and prime["passed"]
    assert (
        err(seeded, "dcwexchanger status HX-01 approved --on 2026-01-04") == "segregation_of_duties"
    )
    approved = ok(seeded, "dcwexchanger status HX-01 approved --on 2026-01-04", actor="qa.lead")[
        "dcw_exchanger"
    ]
    assert approved["status"] == "approved" and approved["approved_by"] == "qa.lead"
    # Degraded on approach alone still passes service, but may
    # not be approved.
    degraded = add_exchanger(seeded, "HX-02", approach="7000")
    assert degraded["grade"] == "degraded" and degraded["result"] == "pass"
    assert (
        err(seeded, "dcwexchanger status HX-02 approved --on 2026-01-04", actor="qa.lead")
        == "dcw_exchanger_not_approvable"
    )
    # Standard for its kind yet failing the service floors.
    failed = add_exchanger(
        seeded, "HX-03", kind="air_coil", effectiveness="7200", approach="11000", drop="70000"
    )
    assert failed["grade"] == "standard" and failed["result"] == "fail"
    assert (
        err(seeded, "dcwexchanger status HX-03 approved --on 2026-01-04", actor="qa.lead")
        == "dcw_exchanger_not_approvable"
    )
    assert (
        err(seeded, EXCHANGER.format(**_exchanger_fields("HX-04", ref="HX-HX-01")))
        == "dcw_exchanger_duplicate_ref"
    )
    assert (
        err(seeded, EXCHANGER.format(**_exchanger_fields("HX-05", rated="50000001")))
        == "dcw_exchanger_above_plant_rating"
    )
    assert (
        err(seeded, EXCHANGER.format(**_exchanger_fields("HX-06", installed="2025-12-31")))
        == "dcw_exchanger_before_plant"
    )


def test_run_derives_recovered_energy_and_grade(seeded: Runner) -> None:
    active_plant(seeded)
    approved_exchanger(seeded)
    run = add_run(seeded)
    # 100 l/s lifted 20 K carries 100 x 20 x 4.186 = 8372 kW;
    # over 600 minutes that is 83,720 kWh.
    assert run["recovered_power_kw_milli"] == 8_372_000
    assert run["recovered_energy_kwh_milli"] == 83_720_000
    assert run["delta_t_milli_c"] == 20_000
    assert run["efficiency_bp"] == 6977
    assert run["efficiency_grade"] == "B"
    assert run["result"] == "pass" and run["passed"]
    assert run["status"] == "recorded"
    # The creator may not verify their own run.
    assert err(seeded, "dcwrun status RUN-01 verified --on 2026-01-06") == "segregation_of_duties"
    verified = ok(seeded, "dcwrun status RUN-01 verified --on 2026-01-06", actor="qa.lead")[
        "dcw_run"
    ]
    assert verified["status"] == "verified" and verified["verified_by"] == "qa.lead"
    plant = ok(seeded, "dcwplant show DCW-01")["dcw_plant"]
    assert plant["verified_runs"] == 1
    assert plant["verified_recovered_kwh_milli"] == 83_720_000
    assert plant["last_run_on"] == "2026-01-05"
    exchanger = ok(seeded, "dcwexchanger show HX-01")["dcw_exchanger"]
    assert exchanger["verified_recovered_kwh_milli"] == 83_720_000


def test_run_efficiency_grades_and_failed_promise(seeded: Runner) -> None:
    active_plant(seeded)
    approved_exchanger(seeded)
    grade_a = add_run(seeded, "RUN-A", load="10000000")
    assert grade_a["efficiency_bp"] == 8372 and grade_a["efficiency_grade"] == "A"
    # Same heat against a larger IT load misses the 50% promise.
    failed = add_run(seeded, "RUN-F", load="20000000")
    assert failed["efficiency_bp"] == 4186 and failed["efficiency_grade"] == "C"
    assert failed["result"] == "fail" and not failed["passed"]


@pytest.mark.parametrize(
    ("over", "code"),
    [
        ({"flow": "500001"}, "dcw_run_flow_above_cap"),
        ({"supply": "44999"}, "dcw_run_supply_below_promise"),
        ({"ret": "35001"}, "dcw_run_return_above_ceiling"),
        ({"supply": "30000"}, "dcw_run_no_lift"),
        ({"ran": "2025-12-31"}, "dcw_run_before_plant"),
        ({"ran": "2026-01-02"}, "dcw_run_before_exchanger"),
        ({"load": "8000000"}, "dcw_run_power_above_it_load"),
        ({"duration": "0"}, "dcw_duration_minutes_out_of_range"),
        ({"flow": "0"}, "dcw_flow_l_s_milli_out_of_range"),
    ],
)
def test_run_gates(seeded: Runner, over: dict[str, str], code: str) -> None:
    active_plant(seeded)
    approved_exchanger(seeded)
    assert err(seeded, RUN.format(**_run_fields("RUN-09", **over))) == code


def test_run_power_above_ratings(seeded: Runner) -> None:
    active_plant(seeded, rated="9000000")
    approved_exchanger(seeded, rated="8000000")
    # 8,372 kW recovered exceeds the exchanger's 8,000 kW rating.
    assert err(seeded, RUN.format(**_run_fields("RUN-09"))) == (
        "dcw_run_power_above_exchanger_rating"
    )


def test_run_needs_active_plant_and_approved_exchanger(seeded: Runner) -> None:
    add_plant(seeded)
    approved_exchanger(seeded)
    assert err(seeded, RUN.format(**_run_fields("RUN-09"))) == "dcw_plant_not_active"
    ok(seeded, "dcwplant status DCW-01 active --on 2026-01-02", actor="qa.lead")
    add_exchanger(seeded, "HX-02")
    assert (
        err(seeded, RUN.format(**_run_fields("RUN-09", exchanger="HX-02")))
        == "dcw_exchanger_not_approved"
    )
    active_plant(seeded, "DCW-02", hall="H2")
    assert (
        err(seeded, RUN.format(**_run_fields("RUN-09", plant="DCW-02")))
        == "dcw_run_exchanger_plant_mismatch"
    )
    add_run(seeded)
    assert (
        err(seeded, RUN.format(**_run_fields("RUN-10", ref="RUN-RUN-01")))
        == "dcw_run_duplicate_ref"
    )


def test_retirement_blockers(seeded: Runner) -> None:
    active_plant(seeded)
    approved_exchanger(seeded)
    assert (
        err(seeded, "dcwplant status DCW-01 retired --on 2026-02-01", actor="qa.lead")
        == "dcw_plant_exchangers_approved"
    )
    add_run(seeded)
    assert (
        err(seeded, "dcwexchanger status HX-01 decommissioned --on 2026-02-01", actor="qa.lead")
        == "dcw_exchanger_runs_unverified"
    )
    ok(seeded, "dcwrun status RUN-01 verified --on 2026-01-06", actor="qa.lead")
    ok(
        seeded,
        "dcwexchanger status HX-01 decommissioned --on 2026-02-01",
        actor="qa.lead",
    )
    retired = ok(seeded, "dcwplant status DCW-01 retired --on 2026-02-02", actor="qa.lead")[
        "dcw_plant"
    ]
    assert retired["status"] == "retired" and retired["retired_by"] == "qa.lead"
    assert err(seeded, EXCHANGER.format(**_exchanger_fields("HX-09"))) == "dcw_plant_retired"


def test_lists_and_filters(seeded: Runner) -> None:
    active_plant(seeded)
    approved_exchanger(seeded)
    add_run(seeded)
    plants = ok(seeded, "dcwplant list --source-kind liquid_loop")["dcw_plants"]
    assert [row["code"] for row in plants] == ["DCW-01"]
    assert ok(seeded, "dcwplant list --source-kind immersion")["dcw_plants"] == []
    exchangers = ok(seeded, "dcwexchanger list --grade prime")["dcw_exchangers"]
    assert [row["code"] for row in exchangers] == ["HX-01"]
    runs = ok(seeded, "dcwrun list --efficiency-grade B --result pass")["dcw_runs"]
    assert [row["code"] for row in runs] == ["RUN-01"]
    assert err(seeded, "dcwplant show DCW-99") == "dcw_plant_not_found"
    assert err(seeded, "dcwexchanger show HX-99") == "dcw_exchanger_not_found"
    assert err(seeded, "dcwrun show RUN-99") == "dcw_run_not_found"
