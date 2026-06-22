"""Emissions checks and the kiln line report.

Stack health derives clean/watch/breach from permit-style
limits with watch at 80% of a limit; breach fails, watch
passes but concerns the report. The line report exits 1 on
failed, stale or unverified batches and checks, a missing
fuel lot, mean carbon intensity above the promise or electric
share below it once enough batches are verified, and a latest
check grading watch or breach; draft lines report without
concerns.
"""

from __future__ import annotations

import pytest

from solvara import gck_checks, gck_reports
from tests.conftest import Runner, err, err_status, ok
from tests.test_gck_ops import active_line, add_batch, seeded_line

CHECK = (
    "gckcheck add {code} --line {line} --checked-on {checked}"
    " --stack-temp-milli-c {stack} --oxygen-bp {oxygen}"
    " --flow-milli-m3-s {flow} --nox-milli-mg-m3 {nox}"
    " --so2-milli-mg-m3 {so2} --dust-milli-mg-m3 {dust}"
    " --co-milli-mg-m3 {co} --mercury-milli-ug-m3 {mercury}"
)


def _check_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "line": "LINE-01",
        "checked": "2026-01-05",
        "stack": "120000",
        "oxygen": "1000",
        "flow": "50000",
        "nox": "100000",
        "so2": "20000",
        "dust": "5000",
        "co": "50000",
        "mercury": "10000",
    }
    fields.update(over)
    return fields


def add_check(run: Runner, code: str = "CHK-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, CHECK.format(**_check_fields(code, **over)))["gck_emissions_check"]


def verified_batch(run: Runner, code: str, produced: str, **over: str) -> None:
    add_batch(run, code, produced=produced, **over)
    ok(run, f"gckbatch status {code} verified --on {produced}", actor="qa.lead")


def healthy(run: Runner) -> None:
    seeded_line(run)
    verified_batch(run, "BAT-01", "2026-01-05")
    add_check(run)
    ok(run, "gckcheck status CHK-01 verified --on 2026-01-06", actor="qa.lead")


def report(run: Runner, *extra: str) -> tuple[int, dict]:  # type: ignore[type-arg]
    status, payload, _ = run("gckline", "report", *extra)
    return status, payload["gck_line_report"]  # type: ignore[index,return-value]


@pytest.mark.parametrize(
    ("over", "health", "result"),
    [
        ({}, "clean", "pass"),
        ({"nox": "159999"}, "clean", "pass"),
        ({"nox": "160000"}, "watch", "pass"),
        ({"dust": "10000"}, "watch", "pass"),
        ({"dust": "10001"}, "breach", "fail"),
        ({"mercury": "50001"}, "breach", "fail"),
    ],
)
def test_check_health_boundaries(
    seeded: Runner, over: dict[str, str], health: str, result: str
) -> None:
    seeded_line(seeded)
    check = add_check(seeded, **over)
    assert (check["health"], check["result"]) == (health, result)


def test_check_derived_worst_limit(seeded: Runner) -> None:
    seeded_line(seeded)
    check = add_check(seeded, nox="160000")
    assert check["worst_limit_bp"] == 8000
    assert check["passed"] is True


@pytest.mark.parametrize(
    ("over", "code"),
    [
        ({"oxygen": "2101"}, "gck_oxygen_bp_out_of_range"),
        ({"flow": "0"}, "gck_flow_milli_m3_s_out_of_range"),
        ({"checked": "2025-12-31"}, "gck_check_before_line"),
        ({"stack": "600001"}, "gck_stack_temp_milli_c_out_of_range"),
    ],
)
def test_check_gates(seeded: Runner, over: dict[str, str], code: str) -> None:
    seeded_line(seeded)
    assert err(seeded, CHECK.format(**_check_fields("CHK-01", **over))) == code


def test_check_duplicate_day_and_verification(seeded: Runner) -> None:
    seeded_line(seeded)
    add_check(seeded)
    assert err(seeded, CHECK.format(**_check_fields("CHK-02"))) == "gck_check_duplicate_day"
    assert err_status(seeded, "gckcheck status CHK-01 verified --on 2026-01-06") == (
        1,
        "segregation_of_duties",
    )
    assert (
        err(seeded, "gckcheck status CHK-01 verified --on 2026-01-04", actor="qa.lead")
        == "gck_check_verified_before_checked"
    )
    check = ok(seeded, "gckcheck status CHK-01 verified --on 2026-01-06", actor="qa.lead")[
        "gck_emissions_check"
    ]
    assert check["status"] == "verified"
    checks = ok(seeded, "gckcheck list --line LINE-01 --health clean")["gck_emissions_checks"]
    assert [row["code"] for row in checks] == ["CHK-01"]


def test_report_healthy_line_exits_zero(seeded: Runner) -> None:
    healthy(seeded)
    status, payload = report(seeded, "--as-of", "2026-01-10")
    assert status == 0
    assert payload["has_gck_concern"] is False
    assert payload["line_count"] == 1 and payload["active_count"] == 1
    row = payload["lines"][0]
    assert row["mean_carbon_milli_kg_t"] == 450_000
    assert row["mean_grade"] == "transitional"
    assert row["electric_share_bp"] == 6667
    assert row["latest_health"] == "clean"
    assert row["concerns"] == []


def test_report_missing_evidence_concerns(seeded: Runner) -> None:
    active_line(seeded)
    status, payload = report(seeded, "--as-of", "2026-01-10")
    assert status == 1
    assert payload["lines"][0]["concerns"] == [
        "no_active_fuel_lot",
        "no_batch",
        "no_emissions_check",
    ]


def test_report_unverified_and_failed(seeded: Runner) -> None:
    seeded_line(seeded)
    add_batch(seeded, process="700000000")
    add_check(seeded, dust="10001")
    status, payload = report(seeded, "--as-of", "2026-01-10")
    assert status == 1
    concerns = payload["lines"][0]["concerns"]
    assert "batch_failed" in concerns
    assert "emissions_failed" in concerns
    assert "unverified_record" in concerns
    assert "emissions_breach" in concerns
    assert payload["unverified_count"] == 2
    assert payload["failed_batch_count"] == 1
    assert payload["failed_check_count"] == 1


def test_report_stale_evidence(seeded: Runner) -> None:
    healthy(seeded)
    status, payload = report(seeded, "--as-of", "2026-03-01")
    assert status == 1
    concerns = payload["lines"][0]["concerns"]
    assert "batch_stale" in concerns
    assert "emissions_stale" in concerns


def test_report_watch_concerns_but_passes_check(seeded: Runner) -> None:
    seeded_line(seeded)
    verified_batch(seeded, "BAT-01", "2026-01-05")
    add_check(seeded, nox="160000")
    ok(seeded, "gckcheck status CHK-01 verified --on 2026-01-06", actor="qa.lead")
    status, payload = report(seeded, "--as-of", "2026-01-10")
    assert status == 1
    assert payload["lines"][0]["concerns"] == ["emissions_watch"]


def test_report_promises_judged_after_three_verified(seeded: Runner) -> None:
    seeded_line(seeded)
    # Each batch fails on its own (intensity 750 > 500 cap);
    # after three verified the mean promise is judged too.
    for index, day in enumerate(("2026-01-05", "2026-01-06", "2026-01-07"), start=1):
        verified_batch(seeded, f"BAT-0{index}", day, process="700000000")
    add_check(seeded, checked="2026-01-07")
    ok(seeded, "gckcheck status CHK-01 verified --on 2026-01-08", actor="qa.lead")
    status, payload = report(seeded, "--as-of", "2026-01-10")
    assert status == 1
    concerns = payload["lines"][0]["concerns"]
    assert "carbon_intensity_high" in concerns
    assert payload["lines"][0]["mean_grade"] == "conventional"


def test_report_electric_share_promise(seeded: Runner) -> None:
    seeded_line(seeded)
    for index, day in enumerate(("2026-01-05", "2026-01-06", "2026-01-07"), start=1):
        verified_batch(seeded, f"BAT-0{index}", day, elec="300000000")
    add_check(seeded, checked="2026-01-07")
    ok(seeded, "gckcheck status CHK-01 verified --on 2026-01-08", actor="qa.lead")
    status, payload = report(seeded, "--as-of", "2026-01-10")
    assert status == 1
    assert "electric_share_low" in payload["lines"][0]["concerns"]
    assert payload["lines"][0]["electric_share_bp"] == 5000


def test_report_draft_line_no_concern_and_filter(seeded: Runner) -> None:
    from tests.test_gck_ops import add_line

    add_line(seeded)
    active_line(seeded, "LINE-02", heating="induction", temp="1450000")
    status, payload = report(seeded, "--as-of", "2026-01-10")
    assert status == 1  # LINE-02 has no evidence
    draft = payload["lines"][0]
    assert draft["line"] == "LINE-01" and draft["concern"] is False
    status, payload = report(seeded, "--heating-kind", "plasma", "--as-of", "2026-01-10")
    assert status == 0
    assert payload["line_count"] == 1
    assert err_status(seeded, "gckline report --heating-kind steam") == (2, "bad_choice")


def test_report_text_rendering(seeded: Runner) -> None:
    healthy(seeded)
    status, _, text = seeded("gckline", "report", "--as-of", "2026-01-10", as_json=False)
    assert status == 0
    assert "1 kiln lines (1 active)" in text
    assert "LINE-01" in text


def test_pure_helpers() -> None:
    clean = {field: 0 for field in gck_checks.LIMITS}
    assert gck_checks.derive_health(clean) == "clean"
    assert gck_checks.worst_limit_bp(clean) == 0
    assert gck_checks.derive_result("watch") == "pass"
    assert gck_checks.pass_share_bp([]) is None
    assert gck_reports.require_report_heating_kind(None) is None
    assert gck_reports.require_report_heating_kind("plasma") == "plasma"
