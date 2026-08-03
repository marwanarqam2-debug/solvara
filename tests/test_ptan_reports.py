"""Stability checks and the pilot-line report.

Health bands per stress kind, second-person verification, and
the report's exit-1 concern set: failed or stale coating and
stability evidence, unverified records, no approved batch, or
watch/stop health on an active line.
"""

from __future__ import annotations

from tests.conftest import Runner, err, err_status, ok
from tests.test_ptan_ops import active_line, add_batch, add_run, approved_batch, verified_run

CHECK = (
    "ptancheck add {code} --batch {batch} --checked-on {checked}"
    " --stress-kind {stress} --aged-hours {hours}"
    " --retained-bp {retained}"
)


def _check_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "batch": "BAT-01",
        "checked": "2027-02-01",
        "stress": "damp_heat",
        "hours": "1000",
        "retained": "9700",
    }
    fields.update(over)
    return fields


def add_check(run: Runner, code: str = "CHK-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, CHECK.format(**_check_fields(code, **over)))["ptan_stability_check"]


def verified_check(run: Runner, code: str = "CHK-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_check(run, code, **over)
    return ok(run, f"ptancheck status {code} verified --on 2027-02-02", actor="qa.lead")[
        "ptan_stability_check"
    ]


def _healthy_line(run: Runner) -> None:
    active_line(run)
    verified_run(run)
    approved_batch(run)
    verified_check(run)


def test_check_derives_health_and_degradation(seeded: Runner) -> None:
    active_line(seeded)
    verified_run(seeded)
    approved_batch(seeded)
    check = add_check(seeded)
    assert check["health"] == "sound" and check["result"] == "pass"
    assert check["degradation_bp"] == 300 and check["batch_grade"] == "A"
    # Retained inside the watch band passes but is not sound.
    watch = add_check(seeded, "CHK-02", stress="light_soak", hours="500", retained="9200")
    assert watch["health"] == "watch" and watch["result"] == "pass"
    # A short ageing cannot be sound however well it retained.
    short = add_check(seeded, "CHK-03", stress="mppt_tracking", hours="100", retained="9900")
    assert short["health"] == "watch"
    # Below the stop band fails: damp heat at 79% retained.
    stop = add_check(seeded, "CHK-04", checked="2027-02-03", retained="7900")
    assert stop["health"] == "stop" and stop["result"] == "fail"
    assert stop["passed"] is False


def test_check_gates_and_verification(seeded: Runner) -> None:
    active_line(seeded)
    verified_run(seeded)
    add_batch(seeded)
    # Only an approved batch is aged.
    assert err(seeded, CHECK.format(**_check_fields("CHK-01"))) == "ptan_batch_not_approved"
    ok(seeded, "ptanbatch status BAT-01 approved --on 2027-01-13", actor="qa.lead")
    assert (
        err(seeded, CHECK.format(**_check_fields("CHK-01", checked="2027-01-11")))
        == "ptan_check_before_batch"
    )
    add_check(seeded)
    assert err(seeded, CHECK.format(**_check_fields("CHK-02"))) == "ptan_check_duplicate_day"
    # Verification is second-person and not before the check.
    status, error = err_status(seeded, "ptancheck status CHK-01 verified --on 2027-02-02")
    assert status == 1 and error == "segregation_of_duties"
    assert (
        err(seeded, "ptancheck status CHK-01 verified --on 2027-01-31", actor="qa.lead")
        == "ptan_check_verified_before_check"
    )
    check = ok(seeded, "ptancheck status CHK-01 verified --on 2027-02-02", actor="qa.lead")[
        "ptan_stability_check"
    ]
    assert check["verified_by"] == "qa.lead"
    # An aged batch may no longer be rejected away.
    assert (
        err(seeded, "ptanbatch status BAT-01 rejected --on 2027-02-03", actor="qa.lead")
        == "ptan_batch_already_aged"
    )


def test_report_healthy_line_exits_zero(seeded: Runner) -> None:
    _healthy_line(seeded)
    status, payload, _ = seeded("ptanline", "report", "--as-of", "2027-02-03")
    assert status == 0
    report = payload["ptan_line_report"]  # type: ignore[index]
    assert report["line_count"] == 1 and report["active_count"] == 1
    assert report["concern_count"] == 0 and report["has_ptan_concern"] is False
    row = report["lines"][0]
    assert row["line"] == "LN-01" and row["concern"] is False
    assert row["best_efficiency_bp"] == 3040 and row["latest_batch_grade"] == "A"
    assert row["latest_health"] == "sound" and row["unverified_count"] == 0


def test_report_concerns_exit_one(seeded: Runner) -> None:
    active_line(seeded)
    # No run, no approved batch, no stability evidence.
    status, payload, _ = seeded("ptanline", "report", "--as-of", "2027-01-20")
    assert status == 1
    report = payload["ptan_line_report"]  # type: ignore[index]
    assert report["has_ptan_concern"] is True
    concerns = report["lines"][0]["concerns"]
    assert "no_run" in concerns
    assert "no_approved_batch" in concerns
    assert "no_check" in concerns


def test_report_failed_stale_and_unverified(seeded: Runner) -> None:
    _healthy_line(seeded)
    # A failed, unverified coating run months later.
    add_run(seeded, "RUN-02", coated="2027-06-01", good="50")
    status, payload, _ = seeded("ptanline", "report", "--as-of", "2027-06-02")
    assert status == 1
    report = payload["ptan_line_report"]  # type: ignore[index]
    concerns = report["lines"][0]["concerns"]
    assert "run_failed" in concerns
    assert "unverified_record" in concerns
    assert "check_stale" in concerns
    assert report["failed_run_count"] == 1 and report["unverified_count"] == 1


def test_report_watch_health_is_a_concern(seeded: Runner) -> None:
    active_line(seeded)
    verified_run(seeded)
    approved_batch(seeded)
    verified_check(seeded, stress="light_soak", hours="500", retained="9200")
    status, payload, _ = seeded("ptanline", "report", "--as-of", "2027-02-03")
    assert status == 1
    report = payload["ptan_line_report"]  # type: ignore[index]
    assert report["lines"][0]["concerns"] == ["check_watch"]


def test_report_draft_line_has_no_concerns(seeded: Runner) -> None:
    from tests.test_ptan_ops import add_line

    add_line(seeded)
    status, payload, _ = seeded(
        "ptanline", "report", "--bottom-cell", "silicon_heterojunction", "--as-of", "2027-03-01"
    )
    assert status == 0
    report = payload["ptan_line_report"]  # type: ignore[index]
    assert report["active_count"] == 0 and report["concern_count"] == 0
    assert report["lines"][0]["concerns"] == []
    # The bottom-cell filter excludes other stacks.
    status, payload, _ = seeded("ptanline", "report", "--bottom-cell", "cigs")
    assert status == 0
    assert payload["ptan_line_report"]["line_count"] == 0  # type: ignore[index]
