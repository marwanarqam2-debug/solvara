"""WEC PTO hydraulics, performance tests, survival events, report."""

from __future__ import annotations

from tests.conftest import Runner, err_status, ok
from tests.test_wec_devices import (
    PTO,
    _pto_fields,
    active_device,
    active_pto,
    add_device,
    add_pto,
    installed_mooring,
)

TEST = (
    "wecptest add {code} --pto {pto} --tested-on {tested}"
    " --hs-tenths {hs} --period-tenths {period}"
    " --absorbed-kw {absorbed} --electrical-kw {electrical}"
    " --peak-pressure-bar {peak}"
)
SURVIVAL = (
    "wecsurvival add {code} --device {device} --trigger-kind {trigger}"
    " --started-on {started} --peak-hs-tenths {peak}{wind}"
)


def _test_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "pto": "PTO-01",
        "tested": "2025-02-01",
        "hs": "25",
        "period": "80",
        "absorbed": "600",
        "electrical": "450",
        "peak": "240",
    }
    fields.update(over)
    return fields


def add_test(run: Runner, code: str = "TEST-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, TEST.format(**_test_fields(code, **over)))["wec_pto_test"]


def verified_test(run: Runner, code: str = "TEST-01", **over: str) -> dict:  # type: ignore[type-arg]
    verified_on = over.pop("verified_on", "2025-02-02")
    add_test(run, code, **over)
    return ok(
        run,
        f"wecptest status {code} verified --on {verified_on}",
        actor="chief.engineer",
    )["wec_pto_test"]


def _survival_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "device": "WEC-01",
        "trigger": "observed",
        "started": "2025-03-01",
        "peak": "110",
        "wind": " --peak-wind-kmh 120",
    }
    fields.update(over)
    return fields


def add_survival(run: Runner, code: str = "SURV-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, SURVIVAL.format(**_survival_fields(code, **over)))["wec_survival_event"]


def report(run: Runner, as_of: str = "2025-03-05") -> tuple[int, dict]:  # type: ignore[type-arg]
    status, payload, _ = run("wecdevice", "report", "--as-of", as_of)
    return status, payload["wec_device_report"]  # type: ignore[index]


def test_pto_hydraulic_envelope_and_derived_margin(seeded: Runner) -> None:
    add_device(seeded)
    pto = add_pto(seeded)
    assert pto["status"] == "draft"
    assert pto["relief_margin_bar"] == 50
    assert pto["relief_margin_bp"] == 2000
    assert pto["verified_tests"] == 0
    assert pto["worst_peak_pressure_bar"] == 0


def test_pto_validation_guards(seeded: Runner) -> None:
    add_device(seeded)
    cases = [
        ({"extra": ""}, "wec_hydraulic_fluid_missing"),
        ({"extra": " --fluid-ref HYD-ISO46"}, "wec_hydraulic_fluid_missing"),
        ({"rated": "5"}, "wec_rated_pressure_out_of_range"),
        ({"relief": "700"}, "wec_relief_pressure_out_of_range"),
        ({"relief": "250"}, "wec_relief_not_above_rated"),
        ({"relief": "200"}, "wec_relief_not_above_rated"),
        ({"relief": "400"}, "wec_relief_margin_too_wide"),
        ({"commissioned": "2024-12-01"}, "wec_pto_before_device"),
    ]
    for over, code in cases:
        status, found = err_status(seeded, PTO.format(**_pto_fields("PTO-01", **over)))
        assert (status, found) == (2, code), over
    # A pneumatic system needs no fluid or accumulator.
    pto = add_pto(seeded, "PTO-02", ptype="pneumatic", extra="")
    assert pto["pto_type"] == "pneumatic"
    assert pto["accumulator_litres"] == 0


def test_pto_one_active_per_device_and_isolation(seeded: Runner) -> None:
    add_device(seeded)
    installed_mooring(seeded)
    active_pto(seeded)
    add_pto(seeded, "PTO-02")
    status, code = err_status(
        seeded,
        "wecpto status PTO-02 active --on 2025-01-08",
        actor="chief.engineer",
    )
    assert (status, code) == (1, "wec_pto_already_active")
    # Isolate the running system and the replacement may activate.
    ok(seeded, "wecpto status PTO-01 isolated --on 2025-01-08")
    pto = ok(
        seeded,
        "wecpto status PTO-02 active --on 2025-01-09",
        actor="chief.engineer",
    )["wec_pto_system"]
    assert pto["status"] == "active"
    listed = ok(seeded, "wecpto list --device WEC-01 --status isolated")
    assert [row["code"] for row in listed["wec_pto_systems"]] == ["PTO-01"]


def test_pto_activation_second_person(seeded: Runner) -> None:
    add_device(seeded)
    add_pto(seeded)
    status, _code = err_status(seeded, "wecpto status PTO-01 active --on 2025-01-06")
    assert status == 1
    status, code = err_status(
        seeded,
        "wecpto status PTO-01 active --on 2025-01-04",
        actor="chief.engineer",
    )
    assert (status, code) == (2, "wec_pto_approved_before_commissioned")


def test_pto_test_derives_efficiency_and_outcome(seeded: Runner) -> None:
    active_device(seeded)
    test = add_test(seeded)
    assert test["status"] == "recorded"
    assert test["efficiency_bp"] == 7500
    assert test["conversion_loss_kw"] == 150
    assert test["outcome"] == "pass"
    assert test["device_code"] == "WEC-01"
    verified = ok(
        seeded,
        "wecptest status TEST-01 verified --on 2025-02-02",
        actor="chief.engineer",
    )["wec_pto_test"]
    assert verified["verified_by"] == "chief.engineer"
    device = ok(seeded, "wecdevice show WEC-01")["wec_device"]
    assert device["verified_pto_tests"] == 1
    assert device["latest_efficiency_bp"] == 7500
    assert device["latest_verified_test_on"] == "2025-02-01"
    pto = ok(seeded, "wecpto show PTO-01")["wec_pto_system"]
    assert pto["verified_tests"] == 1
    assert pto["worst_peak_pressure_bar"] == 240


def test_pto_test_failing_outcomes(seeded: Runner) -> None:
    active_device(seeded)
    # Under half the absorbed power delivered: a failed outcome,
    # still a recordable, verifiable measurement.
    weak = add_test(seeded, "TEST-01", electrical="240")
    assert weak["efficiency_bp"] == 4000
    assert weak["outcome"] == "fail"
    # Efficient but peak pressure beyond rated plus a tenth.
    harsh = add_test(seeded, "TEST-02", tested="2025-02-03", peak="290")
    assert harsh["efficiency_bp"] == 7500
    assert harsh["outcome"] == "fail"


def test_pto_test_envelope_guards(seeded: Runner) -> None:
    active_device(seeded)
    cases = [
        ({"hs": "0"}, "wec_test_hs_out_of_range"),
        ({"period": "20"}, "wec_test_period_out_of_range"),
        ({"absorbed": "0"}, "wec_test_measurement_out_of_range"),
        ({"electrical": "700"}, "wec_electrical_above_absorbed"),
        ({"tested": "2025-01-04"}, "wec_test_before_pto"),
        ({"hs": "45"}, "wec_test_above_operating_hs"),
        (
            {"absorbed": "900", "electrical": "800"},
            "wec_electrical_above_rating",
        ),
        (
            {"absorbed": "1600", "electrical": "700"},
            "wec_absorbed_above_envelope",
        ),
        ({"peak": "320"}, "wec_peak_above_relief"),
    ]
    for over, code in cases:
        status, _found = err_status(seeded, TEST.format(**_test_fields("TEST-01", **over)))
        assert (status, code) == (2, code), over


def test_pto_test_needs_active_system_and_no_duplicate(
    seeded: Runner,
) -> None:
    add_device(seeded)
    add_pto(seeded)
    status, code = err_status(seeded, TEST.format(**_test_fields("TEST-01")))
    assert (status, code) == (1, "wec_pto_not_active")
    ok(
        seeded,
        "wecpto status PTO-01 active --on 2025-01-06",
        actor="chief.engineer",
    )
    add_test(seeded)
    status, code = err_status(seeded, TEST.format(**_test_fields("TEST-02")))
    assert (status, code) == (1, "wec_pto_test_duplicate")
    # A different sea state the same day is a different run.
    other = add_test(seeded, "TEST-03", hs="30")
    assert other["hs_tenths"] == 30
    # Voiding frees the day and sea state again.
    ok(seeded, "wecptest status TEST-01 void")
    again = add_test(seeded, "TEST-04")
    assert again["hs_tenths"] == 25


def test_pto_test_verification_second_person(seeded: Runner) -> None:
    active_device(seeded)
    add_test(seeded)
    status, _code = err_status(seeded, "wecptest status TEST-01 verified --on 2025-02-02")
    assert status == 1
    status, code = err_status(
        seeded,
        "wecptest status TEST-01 verified --on 2025-01-31",
        actor="chief.engineer",
    )
    assert (status, code) == (2, "wec_test_verified_before_tested")
    # An unverified test blocks PTO retirement.
    ok(seeded, "wecpto status PTO-01 isolated --on 2025-02-03")
    status, code = err_status(seeded, "wecpto status PTO-01 retired --on 2025-02-03")
    assert (status, code) == (1, "wec_pto_tests_unverified")


def test_survival_entry_threshold_and_drill(seeded: Runner) -> None:
    active_device(seeded)
    status, code = err_status(seeded, SURVIVAL.format(**_survival_fields("SURV-01", peak="80")))
    assert (status, code) == (2, "wec_survival_below_threshold")
    # A drill may rehearse below the threshold.
    drill = add_survival(seeded, "SURV-02", trigger="drill", peak="50")
    assert drill["exceedance_tenths"] == -40
    assert drill["duration_days"] is None
    # One open event per device.
    status, code = err_status(seeded, SURVIVAL.format(**_survival_fields("SURV-03")))
    assert (status, code) == (1, "wec_survival_already_open")
    # Exit is second-person and derives the duration.
    status, _code = err_status(seeded, "wecsurvival status SURV-02 exited --on 2025-03-02")
    assert status == 1
    status, code = err_status(
        seeded,
        "wecsurvival status SURV-02 exited --on 2025-02-28",
        actor="chief.engineer",
    )
    assert (status, code) == (2, "wec_survival_ended_before_started")
    exited = ok(
        seeded,
        "wecsurvival status SURV-02 exited --on 2025-03-03",
        actor="chief.engineer",
    )["wec_survival_event"]
    assert exited["duration_days"] == 2
    assert exited["exited_by"] == "chief.engineer"
    # The storm itself may now be entered and exited.
    storm = add_survival(seeded, "SURV-04")
    assert storm["exceedance_tenths"] == 20
    device = ok(seeded, "wecdevice show WEC-01")["wec_device"]
    assert device["open_survival_events"] == 1
    assert device["worst_survival_hs_tenths"] == 110


def test_survival_needs_operating_device(seeded: Runner) -> None:
    add_device(seeded)
    status, code = err_status(seeded, SURVIVAL.format(**_survival_fields("SURV-01")))
    assert (status, code) == (1, "wec_device_not_operating")


def test_report_clean_array_exits_zero(seeded: Runner) -> None:
    active_device(seeded)
    verified_test(seeded)
    status, payload = report(seeded)
    assert status == 0
    assert payload["device_count"] == 1
    assert payload["active_count"] == 1
    assert payload["concern_count"] == 0
    assert payload["has_wec_concern"] is False
    assert payload["rated_kw"] == 750
    row = payload["devices"][0]
    assert row["concern"] is False
    assert row["latest_efficiency_bp"] == 7500


def test_report_stale_test_and_overdue_inspection_exit_one(
    seeded: Runner,
) -> None:
    active_device(seeded)
    verified_test(seeded)
    # Seven months on: the verified test is stale.
    status, payload = report(seeded, as_of="2025-09-01")
    assert status == 1
    row = payload["devices"][0]
    assert row["stale_test"] is True
    assert row["concern"] is True
    assert payload["has_wec_concern"] is True
    # A year on, the mooring inspection is overdue too.
    status, payload = report(seeded, as_of="2026-02-01")
    assert status == 1
    assert payload["devices"][0]["overdue_inspections"] == 1


def test_report_unverified_and_failed_latest_test(seeded: Runner) -> None:
    active_device(seeded)
    add_test(seeded)
    status, payload = report(seeded, as_of="2025-02-05")
    assert status == 1
    assert payload["devices"][0]["unverified_tests"] == 1
    ok(
        seeded,
        "wecptest status TEST-01 verified --on 2025-02-06",
        actor="chief.engineer",
    )
    status, _payload = report(seeded, as_of="2025-02-07")
    assert status == 0
    # A newer verified test below half efficiency is a concern.
    verified_test(
        seeded,
        "TEST-02",
        tested="2025-02-10",
        electrical="240",
        verified_on="2025-02-11",
    )
    status, payload = report(seeded, as_of="2025-02-12")
    assert status == 1
    assert payload["devices"][0]["failed_latest_test"] is True


def test_report_failed_mooring_and_stale_survival(seeded: Runner) -> None:
    active_device(seeded)
    verified_test(seeded)
    installed_mooring(seeded, "MOOR-02", line="LEG-2")
    ok(seeded, "wecmooring status MOOR-02 failed --on 2025-02-10")
    status, payload = report(seeded, as_of="2025-02-12")
    assert status == 1
    assert payload["devices"][0]["failed_moorings"] == 1
    ok(seeded, "wecmooring status MOOR-02 retired --on 2025-02-12")
    # A survival entry still open a fortnight later is stale.
    add_survival(seeded)
    status, payload = report(seeded, as_of="2025-03-10")
    assert status == 0
    assert payload["open_survival_events"] == 1
    status, payload = report(seeded, as_of="2025-03-20")
    assert status == 1
    assert payload["devices"][0]["stale_survival"] is True


def test_report_draft_device_has_no_concern(seeded: Runner) -> None:
    add_device(seeded)
    status, payload = report(seeded)
    assert status == 0
    assert payload["devices"][0]["concern"] is False
    # The type filter narrows the scan.
    status, payload2, _ = seeded(
        "wecdevice",
        "report",
        "--device-type",
        "attenuator",
        "--as-of",
        "2025-03-05",
    )
    assert status == 0
    assert payload2["wec_device_report"]["device_count"] == 0  # type: ignore[index]
