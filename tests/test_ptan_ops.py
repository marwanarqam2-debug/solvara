"""Perovskite tandem pilot lines, coating runs and batches.

The envelope gates: coating-method width, throughput and
uniformity caps, yield floors, bottom-cell efficiency target
floors, one live line reference per programme, second-person
approval, coating yield/grade/result derived against the
line's promises, and tandem batches deriving efficiency and
its A-D grade from Voc/Jsc/fill factor under exact run-yield
gates. Stability checks and the line report live in
``test_ptan_reports``.
"""

from __future__ import annotations

from tests.conftest import Runner, err, err_status, ok

LINE = (
    "ptanline add {code} --site {site} --programme-ref {programme}"
    " --line-ref {ref} --bottom-cell {bottom}"
    " --coating-method {method} --commissioned-on {commissioned}"
    " --substrate-width-mm {width} --throughput-wafers-day {throughput}"
    " --target-efficiency-bp {target} --min-yield-bp {yield_bp}"
    " --max-uniformity-bp {uniformity}"
    " --min-thickness-nm {min_thickness} --max-thickness-nm {max_thickness}"
)
RUN = (
    "ptanrun add {code} --line {line} --run-ref {ref}"
    " --coated-on {coated} --substrate-count {substrates}"
    " --good-count {good} --thickness-nm {thickness}"
    " --uniformity-bp {uniformity}"
)
BATCH = (
    "ptanbatch add {code} --line {line} --run {run}"
    " --batch-ref {ref} --measured-on {measured}"
    " --cell-count {cells} --good-cells {good}"
    " --voc-mv {voc} --jsc-ma-cm2-milli {jsc}"
    " --fill-factor-bp {fill}"
)


def _line_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "site": "SITE-01",
        "programme": "P1",
        "ref": f"L-{code}",
        "bottom": "silicon_heterojunction",
        "method": "slot_die",
        "commissioned": "2027-01-01",
        "width": "1000",
        "throughput": "1000",
        "target": "2800",
        "yield_bp": "8500",
        "uniformity": "250",
        "min_thickness": "400",
        "max_thickness": "700",
    }
    fields.update(over)
    return fields


def add_line(run: Runner, code: str = "LN-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, LINE.format(**_line_fields(code, **over)))["ptan_line"]


def active_line(run: Runner, code: str = "LN-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_line(run, code, **over)
    return ok(run, f"ptanline status {code} active --on 2027-01-02", actor="qa.lead")[
        "ptan_line"
    ]


def _run_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "line": "LN-01",
        "ref": f"R-{code}",
        "coated": "2027-01-10",
        "substrates": "100",
        "good": "92",
        "thickness": "550",
        "uniformity": "180",
    }
    fields.update(over)
    return fields


def add_run(run: Runner, code: str = "RUN-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, RUN.format(**_run_fields(code, **over)))["ptan_coating_run"]


def verified_run(run: Runner, code: str = "RUN-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_run(run, code, **over)
    return ok(run, f"ptanrun status {code} verified --on 2027-01-11", actor="qa.lead")[
        "ptan_coating_run"
    ]


def _batch_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "line": "LN-01",
        "run": "RUN-01",
        "ref": f"B-{code}",
        "measured": "2027-01-12",
        "cells": "50",
        "good": "46",
        "voc": "1900",
        "jsc": "20000",
        "fill": "8000",
    }
    fields.update(over)
    return fields


def add_batch(run: Runner, code: str = "BAT-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, BATCH.format(**_batch_fields(code, **over)))["ptan_batch"]


def approved_batch(run: Runner, code: str = "BAT-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_batch(run, code, **over)
    return ok(run, f"ptanbatch status {code} approved --on 2027-01-13", actor="qa.lead")[
        "ptan_batch"
    ]


def test_line_envelope_caps_and_floors(seeded: Runner) -> None:
    line = add_line(seeded)
    assert line["status"] == "draft" and line["approved_by"] is None
    assert line["runs"] == 0 and line["best_efficiency_bp"] is None
    cases = [
        ({"width": "1201"}, "ptan_width_above_method"),
        ({"throughput": "2001"}, "ptan_throughput_above_method"),
        ({"uniformity": "301"}, "ptan_uniformity_above_method"),
        ({"yield_bp": "7999"}, "ptan_yield_floor_too_low"),
        ({"target": "2699"}, "ptan_target_below_bottom_cell"),
        ({"min_thickness": "700", "max_thickness": "700"}, "ptan_thickness_window_empty"),
        ({"min_thickness": "100", "max_thickness": "901"}, "ptan_thickness_window_too_wide"),
        ({"method": "blade", "width": "601"}, "ptan_width_above_method"),
        ({"bottom": "cigs", "target": "2199"}, "ptan_target_below_bottom_cell"),
    ]
    for index, (over, code) in enumerate(cases):
        status, error = err_status(
            seeded, LINE.format(**_line_fields(f"LN-X{index}", **over))
        )
        assert (status, error) == (2, code), over
    # A blade line at its own envelope and a CIGS target pass.
    blade = add_line(
        seeded,
        "LN-02",
        method="blade",
        width="600",
        throughput="500",
        uniformity="600",
        yield_bp="7000",
        bottom="cigs",
        target="2200",
    )
    assert blade["coating_method"] == "blade" and blade["bottom_cell"] == "cigs"


def test_line_duplicate_ref_and_second_person(seeded: Runner) -> None:
    add_line(seeded)
    assert (
        err(seeded, LINE.format(**_line_fields("LN-02", ref="L-LN-01")))
        == "ptan_line_duplicate_ref"
    )
    # The registrar may not approve their own line.
    status, error = err_status(seeded, "ptanline status LN-01 active --on 2027-01-02")
    assert status == 1 and error == "segregation_of_duties"
    # Activation before commissioning is refused even second-person.
    assert (
        err(seeded, "ptanline status LN-01 active --on 2026-12-31", actor="qa.lead")
        == "ptan_line_activated_before_commissioned"
    )
    line = ok(seeded, "ptanline status LN-01 active --on 2027-01-02", actor="qa.lead")[
        "ptan_line"
    ]
    assert line["approved_by"] == "qa.lead" and line["approved_on"] == "2027-01-02"
    # Suspend and reactivate without re-approval.
    ok(seeded, "ptanline status LN-01 suspended --on 2027-01-03")
    line = ok(seeded, "ptanline status LN-01 active --on 2027-01-04")["ptan_line"]
    assert line["approved_by"] == "qa.lead"


def test_run_derives_yield_grade_and_result(seeded: Runner) -> None:
    active_line(seeded)
    run = add_run(seeded)
    assert run["yield_bp"] == 9200 and run["grade"] == "A"
    assert run["result"] == "pass" and run["passed"] is True
    assert run["scrap_count"] == 8 and run["status"] == "recorded"
    # Yield a hair under the floor grades B and fails exactly.
    low = add_run(seeded, "RUN-02", good="84")
    assert low["yield_bp"] == 8400 and low["grade"] == "B"
    assert low["result"] == "fail"
    # Thickness outside the window fails at full yield.
    thick = add_run(seeded, "RUN-03", good="100", thickness="701")
    assert thick["grade"] == "A" and thick["result"] == "fail"
    # Uniformity over the ceiling fails too.
    rough = add_run(seeded, "RUN-04", good="100", uniformity="251")
    assert rough["result"] == "fail"
    # Deep yield loss grades D.
    poor = add_run(seeded, "RUN-05", good="70")
    assert poor["grade"] == "D" and poor["result"] == "fail"


def test_run_gates(seeded: Runner) -> None:
    add_line(seeded)
    # A draft line does not coat.
    assert err(seeded, RUN.format(**_run_fields("RUN-01"))) == "ptan_line_not_active"
    ok(seeded, "ptanline status LN-01 active --on 2027-01-02", actor="qa.lead")
    cases = [
        ({"good": "101"}, "ptan_run_good_above_coated"),
        ({"coated": "2026-12-31"}, "ptan_run_before_line"),
        ({"substrates": "1001", "good": "1000"}, "ptan_run_above_throughput"),
    ]
    for index, (over, code) in enumerate(cases):
        assert err(seeded, RUN.format(**_run_fields(f"RUN-X{index}", **over))) == code
    add_run(seeded)
    assert (
        err(seeded, RUN.format(**_run_fields("RUN-02", ref="R-RUN-01")))
        == "ptan_run_duplicate_ref"
    )
    # Verification is second-person and not before coating.
    status, error = err_status(seeded, "ptanrun status RUN-01 verified --on 2027-01-11")
    assert status == 1 and error == "segregation_of_duties"
    assert (
        err(seeded, "ptanrun status RUN-01 verified --on 2027-01-09", actor="qa.lead")
        == "ptan_run_verified_before_coating"
    )
    run = ok(seeded, "ptanrun status RUN-01 verified --on 2027-01-11", actor="qa.lead")[
        "ptan_coating_run"
    ]
    assert run["verified_by"] == "qa.lead"
    # A verified run is the record: it cannot be voided.
    assert err(seeded, "ptanrun status RUN-01 void --on 2027-01-12") != ""


def test_batch_derives_efficiency_grade_and_result(seeded: Runner) -> None:
    active_line(seeded)
    verified_run(seeded)
    batch = add_batch(seeded)
    # 1.900 V x 20.000 mA/cm2 x 0.8000 = 30.40% efficiency.
    assert batch["efficiency_bp"] == 3040 and batch["grade"] == "A"
    assert batch["result"] == "pass" and batch["cell_yield_bp"] == 9200
    assert batch["run_grade"] == "A" and batch["status"] == "received"
    # At target exactly grades B and passes.
    at_target = add_batch(
        seeded, "BAT-02", cells="10", good="10", voc="1750", jsc="20000", fill="8000"
    )
    assert at_target["efficiency_bp"] == 2800 and at_target["grade"] == "B"
    assert at_target["result"] == "pass"
    # Below target but within 5% grades C and fails.
    below = add_batch(
        seeded, "BAT-03", cells="10", good="10", voc="1700", jsc="20000", fill="8000"
    )
    assert below["efficiency_bp"] == 2720 and below["grade"] == "C"
    assert below["result"] == "fail"
    # High efficiency at poor cell yield still fails.
    ragged = add_batch(seeded, "BAT-04", cells="10", good="8")
    assert ragged["grade"] == "A" and ragged["result"] == "fail"


def test_batch_gates_and_approval(seeded: Runner) -> None:
    active_line(seeded)
    add_run(seeded)
    # An unverified run is not measured from.
    assert err(seeded, BATCH.format(**_batch_fields("BAT-01"))) == "ptan_run_not_verified"
    ok(seeded, "ptanrun status RUN-01 verified --on 2027-01-11", actor="qa.lead")
    cases = [
        ({"good": "51"}, "ptan_batch_good_above_measured"),
        ({"measured": "2027-01-09"}, "ptan_batch_before_run"),
        ({"cells": "93", "good": "93"}, "ptan_batch_above_run_yield"),
    ]
    for index, (over, code) in enumerate(cases):
        assert err(seeded, BATCH.format(**_batch_fields(f"BAT-X{index}", **over))) == code
    batch = add_batch(seeded)
    assert batch["status"] == "received"
    assert (
        err(seeded, BATCH.format(**_batch_fields("BAT-02", ref="B-BAT-01", cells="1", good="1")))
        == "ptan_batch_duplicate_ref"
    )
    # The remaining good substrates bound later batches exactly:
    # 92 good, 50 drawn, so 43 more is one too many.
    assert (
        err(seeded, BATCH.format(**_batch_fields("BAT-03", cells="43", good="43")))
        == "ptan_batch_above_run_yield"
    )
    # Approval is second-person.
    status, error = err_status(seeded, "ptanbatch status BAT-01 approved --on 2027-01-13")
    assert status == 1 and error == "segregation_of_duties"
    approved = ok(
        seeded, "ptanbatch status BAT-01 approved --on 2027-01-13", actor="qa.lead"
    )["ptan_batch"]
    assert approved["approved_by"] == "qa.lead"
    line = ok(seeded, "ptanline show LN-01")["ptan_line"]
    assert line["approved_batches"] == 1 and line["best_efficiency_bp"] == 3040
    assert line["runs"] == 1 and line["verified_runs"] == 1


def test_failed_batch_refused_approval(seeded: Runner) -> None:
    active_line(seeded)
    verified_run(seeded)
    weak = add_batch(seeded, voc="1500")
    assert weak["grade"] == "D" and weak["result"] == "fail"
    assert (
        err(seeded, "ptanbatch status BAT-01 approved --on 2027-01-13", actor="qa.lead")
        == "ptan_batch_not_approvable"
    )
    rejected = ok(
        seeded, "ptanbatch status BAT-01 rejected --on 2027-01-13", actor="qa.lead"
    )["ptan_batch"]
    assert rejected["status"] == "rejected"
    # A rejected batch frees its reference and its run yield.
    again = add_batch(seeded, "BAT-02", ref="B-BAT-01", cells="92", good="92")
    assert again["result"] == "pass"


def test_line_retirement_blockers(seeded: Runner) -> None:
    active_line(seeded)
    verified_run(seeded)
    approved_batch(seeded)
    # An approved batch blocks retirement.
    assert (
        err(seeded, "ptanline status LN-01 retired --on 2027-02-01", actor="qa.lead")
        == "ptan_line_batches_approved"
    )
    ok(seeded, "ptanbatch status BAT-01 rejected --on 2027-02-01", actor="qa.lead")
    add_run(seeded, "RUN-02", coated="2027-01-20")
    # An unverified run blocks retirement.
    assert (
        err(seeded, "ptanline status LN-01 retired --on 2027-02-01", actor="qa.lead")
        == "ptan_line_runs_unverified"
    )
    ok(seeded, "ptanrun status RUN-02 void --on 2027-02-01")
    line = ok(seeded, "ptanline status LN-01 retired --on 2027-02-02", actor="qa.lead")[
        "ptan_line"
    ]
    assert line["status"] == "retired" and line["retired_by"] == "qa.lead"
    # A retired line takes no new runs.
    assert err(seeded, RUN.format(**_run_fields("RUN-03"))) == "ptan_line_retired"
