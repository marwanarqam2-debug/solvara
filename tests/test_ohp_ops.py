"""Offshore hydrogen platforms, electrolyser stacks and runs.

The envelope gates: platform-kind depth, deck-power and export
pressure caps, hydrogen rate against deck power at perfect
efficiency, power-source efficiency floors and credible promise
bounds, one live platform reference per field, second-person
approval, stack grade and result derived against the platform's
promise, degraded stacks refused approval, and runs deriving LHV
efficiency, specific energy, export share, intake per kilogram
and efficiency grade under exact rated-power, rate, pressure,
unity and stoichiometric gates. Marine checks and the platform
report live in ``test_ohp_reports``.
"""

from __future__ import annotations

import pytest

from tests.conftest import Runner, err_status, ok

PLATFORM = (
    "ohpplatform add {code} --site {site} --field-ref {field}"
    " --platform-ref {ref} --platform-kind {kind}"
    " --power-source {source} --commissioned-on {commissioned}"
    " --water-depth-m-milli {depth} --deck-power-mw-milli {deck}"
    " --max-h2-rate-kg-day-milli {rate}"
    " --max-export-pressure-bar-milli {pressure}"
    " --min-efficiency-bp {efficiency} --min-purity-bp {purity}"
)
STACK = (
    "ohpstack add {code} --platform {platform} --stack-ref {ref}"
    " --technology {technology} --installed-on {installed}"
    " --rated-power-mw-milli {rated} --cell-count {cells}"
    " --nominal-efficiency-bp {nominal}"
    " --degradation-bp-1000h {degradation}"
)
RUN = (
    "ohprun add {code} --platform {platform} --stack {stack}"
    " --run-ref {ref} --produced-on {produced}"
    " --duration-hours {hours} --energy-input-mwh-milli {energy}"
    " --seawater-intake-m3-milli {intake}"
    " --h2-produced-kg-milli {h2} --h2-exported-kg-milli {exported}"
    " --purity-bp {purity} --export-pressure-bar-milli {pressure}"
)


def _platform_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "site": "SITE-01",
        "field": "F1",
        "ref": f"P-{code}",
        "kind": "fixed_jacket",
        "source": "offshore_wind",
        "commissioned": "2026-01-01",
        "depth": "40000",
        "deck": "100000",
        "rate": "50000000",
        "pressure": "100000",
        "efficiency": "6500",
        "purity": "9950",
    }
    fields.update(over)
    return fields


def add_platform(run: Runner, code: str = "PF-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, PLATFORM.format(**_platform_fields(code, **over)))["ohp_platform"]


def active_platform(run: Runner, code: str = "PF-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_platform(run, code, **over)
    return ok(run, f"ohpplatform status {code} active --on 2026-01-02", actor="qa.lead")[
        "ohp_platform"
    ]


def _stack_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "platform": "PF-01",
        "ref": f"S-{code}",
        "technology": "pem",
        "installed": "2026-01-03",
        "rated": "50000",
        "cells": "1000",
        "nominal": "7300",
        "degradation": "20",
    }
    fields.update(over)
    return fields


def add_stack(run: Runner, code: str = "ST-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, STACK.format(**_stack_fields(code, **over)))["ohp_stack"]


def approved_stack(run: Runner, code: str = "ST-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_stack(run, code, **over)
    return ok(run, f"ohpstack status {code} approved --on 2026-01-04", actor="qa.lead")["ohp_stack"]


def _run_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "platform": "PF-01",
        "stack": "ST-01",
        "ref": f"R-{code}",
        "produced": "2026-01-10",
        "hours": "24",
        "energy": "1000000",
        "intake": "300000",
        "h2": "21002000",
        "exported": "20000000",
        "purity": "9960",
        "pressure": "80000",
    }
    fields.update(over)
    return fields


def add_run(run: Runner, code: str = "RUN-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, RUN.format(**_run_fields(code, **over)))["ohp_run"]


def test_platform_envelope_and_second_person_approval(seeded: Runner) -> None:
    platform = add_platform(seeded)
    assert platform["status"] == "draft" and platform["approved_by"] is None
    # Same actor may not approve their own platform.
    status, code = err_status(seeded, "ohpplatform status PF-01 active --on 2026-01-02")
    assert status == 1 and code == "segregation_of_duties"
    active = ok(seeded, "ohpplatform status PF-01 active --on 2026-01-02", actor="qa.lead")[
        "ohp_platform"
    ]
    assert active["status"] == "active" and active["approved_by"] == "qa.lead"
    # One live platform reference per field per site.
    status, code = err_status(seeded, PLATFORM.format(**_platform_fields("PF-02", ref="P-PF-01")))
    assert status == 1 and code == "ohp_platform_duplicate_ref"
    shown = ok(seeded, "ohpplatform show PF-01")["ohp_platform"]
    assert shown["runs"] == 0 and shown["unverified_count"] == 0
    listed = ok(seeded, "ohpplatform list --platform-kind fixed_jacket --status active")[
        "ohp_platforms"
    ]
    assert [row["code"] for row in listed] == ["PF-01"]


@pytest.mark.parametrize(
    ("over", "code"),
    [
        ({"depth": "60001"}, "ohp_depth_above_kind"),
        ({"deck": "500001", "rate": "50000000"}, "ohp_deck_power_above_kind"),
        ({"pressure": "200001"}, "ohp_export_pressure_above_kind"),
        ({"rate": "72008000"}, "ohp_rate_above_deck_power"),
        ({"efficiency": "5999"}, "ohp_efficiency_floor_too_low"),
        ({"source": "grid_cable", "efficiency": "6499"}, "ohp_efficiency_floor_too_low"),
        ({"efficiency": "8501"}, "ohp_efficiency_promise_too_high"),
        ({"purity": "9899"}, "ohp_purity_floor_too_low"),
        ({"depth": "999"}, "ohp_water_depth_m_milli_out_of_range"),
        ({"deck": "999"}, "ohp_deck_power_mw_milli_out_of_range"),
    ],
)
def test_platform_envelope_gates(seeded: Runner, over: dict[str, str], code: str) -> None:
    status, got = err_status(seeded, PLATFORM.format(**_platform_fields("PF-09", **over)))
    assert status == 2 and got == code


def test_platform_kind_caps_at_boundary(seeded: Runner) -> None:
    spar = add_platform(
        seeded,
        "PF-S",
        kind="spar",
        depth="1500000",
        deck="100000",
        pressure="100000",
    )
    assert spar["platform_kind"] == "spar"
    semi = add_platform(
        seeded,
        "PF-M",
        kind="semi_submersible",
        source="wind_wave",
        depth="1000000",
        deck="200000",
        rate="100000000",
        efficiency="5800",
    )
    assert semi["deck_power_mw_milli"] == 200000


def test_stack_grade_result_and_approval_gate(seeded: Runner) -> None:
    active_platform(seeded)
    prime = add_stack(seeded)
    assert prime["grade"] == "prime" and prime["result"] == "pass"
    # Standard grade, but below this platform's promise: fail.
    standard = add_stack(seeded, "ST-02", nominal="6400", degradation="50")
    assert standard["grade"] == "degraded" and standard["result"] == "fail"
    standard_pass = add_stack(seeded, "ST-03", nominal="6600", degradation="50")
    assert standard_pass["grade"] == "standard" and standard_pass["result"] == "pass"
    status, code = err_status(
        seeded, "ohpstack status ST-02 approved --on 2026-01-04", actor="qa.lead"
    )
    assert status == 1 and code == "ohp_stack_not_approvable"
    # Fast degradation alone makes a stack degraded.
    tired = add_stack(seeded, "ST-04", nominal="7300", degradation="81")
    assert tired["grade"] == "degraded" and tired["passed"] is True
    status, code = err_status(
        seeded, "ohpstack status ST-04 approved --on 2026-01-04", actor="qa.lead"
    )
    assert status == 1 and code == "ohp_stack_not_approvable"
    # Approval is second-person.
    status, code = err_status(seeded, "ohpstack status ST-01 approved --on 2026-01-04")
    assert status == 1 and code == "segregation_of_duties"
    approved = ok(seeded, "ohpstack status ST-01 approved --on 2026-01-04", actor="qa.lead")[
        "ohp_stack"
    ]
    assert approved["produced_kg_milli"] == 0
    listed = ok(seeded, "ohpstack list --grade prime")["ohp_stacks"]
    assert [row["code"] for row in listed] == ["ST-01"]


def test_stack_technology_and_deck_gates(seeded: Runner) -> None:
    active_platform(seeded)
    status, code = err_status(
        seeded,
        STACK.format(**_stack_fields("ST-09", technology="alkaline", nominal="7501")),
    )
    assert status == 2 and code == "ohp_nominal_above_technology"
    status, code = err_status(seeded, STACK.format(**_stack_fields("ST-09", rated="100001")))
    assert status == 2 and code == "ohp_stack_above_deck_power"
    add_stack(seeded)
    status, code = err_status(seeded, STACK.format(**_stack_fields("ST-10", ref="S-ST-01")))
    assert status == 1 and code == "ohp_stack_duplicate_ref"
    status, code = err_status(
        seeded, STACK.format(**_stack_fields("ST-11", installed="2025-12-31"))
    )
    assert status == 2 and code == "ohp_stack_before_platform"


def test_run_derived_efficiency_and_grade(seeded: Runner) -> None:
    active_platform(seeded)
    approved_stack(seeded)
    run = add_run(seeded)
    assert run["efficiency_bp"] == 7000
    assert run["specific_energy_kwh_kg_milli"] == 47615
    assert run["export_share_bp"] == 9523
    assert run["intake_m3_kg_milli"] == 14
    assert run["efficiency_grade"] == "B" and run["result"] == "pass"
    assert run["stack_grade"] == "prime" and run["passed"] is True
    assert run["h2_loss_kg_milli"] == 1002000
    stack = ok(seeded, "ohpstack show ST-01")["ohp_stack"]
    assert stack["produced_kg_milli"] == 21002000 and stack["runs"] == 1
    platform = ok(seeded, "ohpplatform show PF-01")["ohp_platform"]
    assert platform["runs"] == 1 and platform["unverified_runs"] == 1
    # Verification is second-person.
    status, code = err_status(seeded, "ohprun status RUN-01 verified --on 2026-01-11")
    assert status == 1 and code == "segregation_of_duties"
    verified = ok(seeded, "ohprun status RUN-01 verified --on 2026-01-11", actor="qa.lead")[
        "ohp_run"
    ]
    assert verified["verified_by"] == "qa.lead"
    platform = ok(seeded, "ohpplatform show PF-01")["ohp_platform"]
    assert platform["verified_h2_kg_milli"] == 21002000
    assert platform["verified_exported_kg_milli"] == 20000000
    assert platform["last_run_on"] == "2026-01-10"


@pytest.mark.parametrize(
    ("over", "status_want", "code"),
    [
        ({"energy": "1200001"}, 2, "ohp_run_above_rated_power"),
        ({"pressure": "100001"}, 2, "ohp_run_pressure_above_ceiling"),
        ({"exported": "21002001"}, 2, "ohp_run_exported_above_produced"),
        ({"h2": "31000000", "exported": "0"}, 2, "ohp_run_efficiency_above_unity"),
        ({"intake": "100000"}, 2, "ohp_run_intake_below_stoichiometric"),
        ({"produced": "2026-01-02"}, 2, "ohp_run_before_stack"),
        ({"hours": "745"}, 2, "ohp_duration_hours_out_of_range"),
    ],
)
def test_run_exact_gates(seeded: Runner, over: dict[str, str], status_want: int, code: str) -> None:
    active_platform(seeded)
    approved_stack(seeded)
    status, got = err_status(seeded, RUN.format(**_run_fields("RUN-09", **over)))
    assert status == status_want and got == code


def test_run_fail_result_and_efficiency_grades(seeded: Runner) -> None:
    active_platform(seeded)
    approved_stack(seeded)
    # Efficiency 60% against a 65% promise: recorded, failed.
    weak = add_run(seeded, "RUN-W", h2="18001800", exported="17000000")
    assert weak["efficiency_bp"] == 6000
    assert weak["efficiency_grade"] == "D" and weak["result"] == "fail"
    # Purity below promise fails even with efficiency to spare.
    impure = add_run(seeded, "RUN-I", purity="9949")
    assert impure["efficiency_grade"] == "B" and impure["result"] == "fail"
    strong = add_run(seeded, "RUN-S", energy="900000", h2="21002000", exported="21002000")
    assert strong["efficiency_grade"] == "A" and strong["result"] == "pass"
    listed = ok(seeded, "ohprun list --result fail")["ohp_runs"]
    assert [row["code"] for row in listed] == ["RUN-I", "RUN-W"]
    platform = ok(seeded, "ohpplatform show PF-01")["ohp_platform"]
    assert platform["failed_runs"] == 2


def test_run_needs_active_platform_and_approved_stack(seeded: Runner) -> None:
    add_platform(seeded)
    add_stack(seeded)
    status, code = err_status(seeded, RUN.format(**_run_fields("RUN-09")))
    assert status == 1 and code == "ohp_platform_not_active"
    ok(seeded, "ohpplatform status PF-01 active --on 2026-01-02", actor="qa.lead")
    status, code = err_status(seeded, RUN.format(**_run_fields("RUN-09")))
    assert status == 1 and code == "ohp_stack_not_approved"


def test_stack_decommission_and_rejected_guards(seeded: Runner) -> None:
    active_platform(seeded)
    approved_stack(seeded)
    add_run(seeded)
    # Produced hydrogen: rejection is refused, and decommissioning
    # waits for the unverified run.
    status, code = err_status(
        seeded, "ohpstack status ST-01 rejected --on 2026-01-12", actor="qa.lead"
    )
    assert status == 1 and code == "ohp_stack_already_produced"
    status, code = err_status(
        seeded, "ohpstack status ST-01 decommissioned --on 2026-01-12", actor="qa.lead"
    )
    assert status == 1 and code == "ohp_stack_runs_unverified"
    ok(seeded, "ohprun status RUN-01 verified --on 2026-01-11", actor="qa.lead")
    decommissioned = ok(
        seeded, "ohpstack status ST-01 decommissioned --on 2026-01-12", actor="qa.lead"
    )["ohp_stack"]
    assert decommissioned["status"] == "decommissioned"


def test_platform_retirement_blockers(seeded: Runner) -> None:
    active_platform(seeded)
    approved_stack(seeded)
    status, code = err_status(
        seeded, "ohpplatform status PF-01 retired --on 2026-01-12", actor="qa.lead"
    )
    assert status == 1 and code == "ohp_platform_stacks_approved"
    ok(seeded, "ohpstack status ST-01 decommissioned --on 2026-01-12", actor="qa.lead")
    retired = ok(seeded, "ohpplatform status PF-01 retired --on 2026-01-13", actor="qa.lead")[
        "ohp_platform"
    ]
    assert retired["status"] == "retired" and retired["retired_by"] == "qa.lead"
    status, code = err_status(seeded, STACK.format(**_stack_fields("ST-09")))
    assert status == 1 and code == "ohp_platform_retired"


def test_run_rate_ceiling_gate(seeded: Runner) -> None:
    # A full-deck stack can outrun the platform rate ceiling
    # without breaching rated power or unity efficiency.
    active_platform(seeded)
    approved_stack(seeded, rated="100000")
    status, code = err_status(
        seeded,
        RUN.format(
            **_run_fields(
                "RUN-09",
                energy="1700000",
                intake="600000",
                h2="51000000",
                exported="50000000",
            )
        ),
    )
    assert status == 2 and code == "ohp_run_above_rate_ceiling"
