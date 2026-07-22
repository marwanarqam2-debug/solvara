"""Marine safety checks and the offshore hydrogen platform report.

Check health derives sound/watch/stop from wave height, wind,
visibility, gas-detector coverage and lifeboat capacity, with
weather bands tightened for floating platforms; a stop check
fails. The platform report exits 1 when an active platform has a
failed or stale run or marine check, unverified records, no
approved stack, or watch/stop latest check evidence, and exits 0
when the evidence is clean and current. Draft platforms report
without concerns. Pure derived figures are pinned at their band
boundaries.
"""

from __future__ import annotations

import pytest

from solvara import ohp_marine_checks, ohp_platforms, ohp_reports, ohp_runs, ohp_stacks
from solvara.errors import ValidationError
from tests.conftest import Runner, err_status, ok
from tests.test_ohp_ops import active_platform, add_platform, add_run, approved_stack

CHECK = (
    "ohpmarine add {code} --platform {platform}"
    " --checked-on {checked} --wave-height-m-milli {wave}"
    " --wind-speed-m-s-milli {wind} --visibility-m {visibility}"
    " --gas-detector-coverage-bp {gas}"
    " --lifeboat-capacity-bp {lifeboat}"
)


def _check_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "platform": "PF-01",
        "checked": "2026-01-09",
        "wave": "1000",
        "wind": "8000",
        "visibility": "10000",
        "gas": "9950",
        "lifeboat": "12000",
    }
    fields.update(over)
    return fields


def add_check(run: Runner, code: str = "MC-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, CHECK.format(**_check_fields(code, **over)))["ohp_marine_check"]


def verified_check(run: Runner, code: str = "MC-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_check(run, code, **over)
    return ok(run, f"ohpmarine status {code} verified --on 2026-01-11", actor="qa.lead")[
        "ohp_marine_check"
    ]


def clean_platform(run: Runner) -> None:
    active_platform(run)
    approved_stack(run)
    add_run(run)
    ok(run, "ohprun status RUN-01 verified --on 2026-01-11", actor="qa.lead")
    verified_check(run)


def report(run: Runner, as_of: str = "2026-01-15") -> tuple[int, dict]:  # type: ignore[type-arg]
    status, payload, _ = run("ohpplatform", "report", "--as-of", as_of)
    return status, payload["ohp_platform_report"]  # type: ignore[index,return-value]


def test_check_sound_watch_stop_fixed(seeded: Runner) -> None:
    active_platform(seeded)
    sound = add_check(seeded)
    assert sound["health"] == "sound" and sound["result"] == "pass"
    watch = add_check(seeded, "MC-02", checked="2026-01-10", wave="3000")
    assert watch["health"] == "watch" and watch["result"] == "pass"
    stop = add_check(seeded, "MC-03", checked="2026-01-11", gas="8999")
    assert stop["health"] == "stop" and stop["result"] == "fail"
    assert stop["passed"] is False
    listed = ok(seeded, "ohpmarine list --health stop")["ohp_marine_checks"]
    assert [row["code"] for row in listed] == ["MC-03"]
    # One live marine check per platform per day.
    status, code = err_status(seeded, CHECK.format(**_check_fields("MC-04")))
    assert status == 1 and code == "ohp_marine_check_duplicate_day"
    # Verification is second-person.
    status, code = err_status(seeded, "ohpmarine status MC-01 verified --on 2026-01-11")
    assert status == 1 and code == "segregation_of_duties"
    verified = ok(seeded, "ohpmarine status MC-01 verified --on 2026-01-11", actor="qa.lead")[
        "ohp_marine_check"
    ]
    assert verified["verified_by"] == "qa.lead"


def test_check_floating_bands_tighter(seeded: Runner) -> None:
    active_platform(
        seeded,
        "PF-F",
        kind="semi_submersible",
        depth="500000",
        deck="200000",
        rate="100000000",
        pressure="100000",
    )
    # Sound weather for a jacket is only watch on a floater.
    watch = add_check(seeded, "MC-F", platform="PF-F", wave="2200", wind="13000")
    assert watch["health"] == "watch"
    stop = add_check(seeded, "MC-G", platform="PF-F", checked="2026-01-10", wave="4501")
    assert stop["health"] == "stop"


def test_report_clean_platform_exits_zero(seeded: Runner) -> None:
    clean_platform(seeded)
    status, payload = report(seeded)
    assert status == 0 and payload["has_ohp_concern"] is False
    assert payload["platform_count"] == 1 and payload["active_count"] == 1
    assert payload["verified_h2_kg_milli"] == 21002000
    assert payload["verified_exported_kg_milli"] == 20000000
    row = payload["platforms"][0]
    assert row["concern"] is False and row["concerns"] == []
    assert row["latest_efficiency_grade"] == "B" and row["latest_health"] == "sound"
    assert row["run_age_days"] == 5 and row["check_age_days"] == 6
    # Text rendering carries the headline.
    status, _, text = seeded("ohpplatform", "report", "--as-of", "2026-01-15", as_json=False)
    assert status == 0 and "offshore hydrogen platforms" in text


def test_report_unverified_and_no_stack_exit_one(seeded: Runner) -> None:
    active_platform(seeded)
    status, payload = report(seeded)
    assert status == 1 and payload["has_ohp_concern"] is True
    assert payload["platforms"][0]["concerns"] == [
        "no_approved_stack",
        "no_run",
        "no_check",
    ]
    approved_stack(seeded)
    add_run(seeded)
    verified_check(seeded)
    status, payload = report(seeded)
    assert status == 1
    assert payload["platforms"][0]["concerns"] == ["unverified_record"]
    assert payload["unverified_count"] == 1


def test_report_failed_run_and_watch_check_exit_one(seeded: Runner) -> None:
    active_platform(seeded)
    approved_stack(seeded)
    add_run(seeded, purity="9900")
    ok(seeded, "ohprun status RUN-01 verified --on 2026-01-11", actor="qa.lead")
    verified_check(seeded, wave="3000")
    status, payload = report(seeded)
    assert status == 1
    assert payload["platforms"][0]["concerns"] == ["run_failed", "check_watch"]
    assert payload["failed_run_count"] == 1


def test_report_stale_evidence_exit_one(seeded: Runner) -> None:
    clean_platform(seeded)
    # Run 31 days old at 2026-02-10: past the 30-day cadence.
    status, payload = report(seeded, as_of="2026-02-10")
    assert status == 1 and payload["platforms"][0]["concerns"] == ["run_stale"]
    # Marine check also stale past 90 days.
    status, payload = report(seeded, as_of="2026-04-15")
    assert status == 1
    assert payload["platforms"][0]["concerns"] == ["run_stale", "check_stale"]


def test_report_draft_platform_no_concern_and_filter(seeded: Runner) -> None:
    add_platform(seeded)
    active_platform(seeded, "PF-02", kind="spar", depth="500000", pressure="100000")
    status, payload = report(seeded)
    assert status == 1  # PF-02 is active with no evidence
    rows = {row["platform"]: row for row in payload["platforms"]}
    assert rows["PF-01"]["concern"] is False
    assert rows["PF-02"]["concern"] is True
    status, payload, _ = seeded(
        "ohpplatform", "report", "--platform-kind", "fixed_jacket", "--as-of", "2026-01-15"
    )
    assert status == 0
    assert payload["ohp_platform_report"]["platform_count"] == 1  # type: ignore[index]


@pytest.mark.parametrize(
    ("nominal", "degradation", "grade"),
    [
        (7200, 30, "prime"),
        (7199, 30, "standard"),
        (7200, 31, "standard"),
        (6500, 80, "standard"),
        (6499, 80, "degraded"),
        (6500, 81, "degraded"),
    ],
)
def test_stack_grade_boundaries(nominal: int, degradation: int, grade: str) -> None:
    assert ohp_stacks.stack_grade(nominal, degradation) == grade
    assert ohp_stacks.derive_result(nominal, nominal) == "pass"
    assert ohp_stacks.derive_result(nominal - 1, nominal) == "fail"


@pytest.mark.parametrize(
    ("efficiency", "grade"),
    [(7200, "A"), (7199, "B"), (6800, "B"), (6799, "C"), (6200, "C"), (6199, "D")],
)
def test_efficiency_grade_boundaries(efficiency: int, grade: str) -> None:
    assert ohp_runs.efficiency_grade(efficiency) == grade


def test_run_derived_figure_boundaries() -> None:
    assert ohp_runs.efficiency_bp(21002000, 1000000) == 7000
    assert ohp_runs.specific_energy_kwh_kg_milli(1000000, 21002000) == 47615
    # Half-up rounding on the derived figures.
    assert ohp_runs.intake_m3_kg_milli(1, 2000) == 1
    assert ohp_runs.export_share_bp(1, 3) == 3333
    assert ohp_runs.export_share_bp(0, 0) == 0
    # Exact-ratio pass: efficiency a hair under the promise fails
    # even though the rounded figure reads as meeting it.
    assert ohp_runs.derive_result(1950195, 100000, 9950, 6500, 9950) == "fail"
    assert ohp_runs.derive_result(1950196, 100000, 9950, 6500, 9950) == "pass"
    assert ohp_runs.derive_result(1950196, 100000, 9949, 6500, 9950) == "fail"


@pytest.mark.parametrize(
    ("kind", "wave", "wind", "visibility", "gas", "lifeboat", "health"),
    [
        ("fixed_jacket", 2500, 15000, 5000, 9900, 10000, "sound"),
        ("fixed_jacket", 2501, 15000, 5000, 9900, 10000, "watch"),
        ("fixed_jacket", 6000, 15000, 5000, 9900, 10000, "watch"),
        ("fixed_jacket", 6001, 15000, 5000, 9900, 10000, "stop"),
        ("fixed_jacket", 1000, 8000, 10000, 8999, 12000, "stop"),
        ("fixed_jacket", 1000, 8000, 999, 9950, 12000, "stop"),
        ("fixed_jacket", 1000, 8000, 10000, 9950, 9999, "stop"),
        ("spar", 2000, 12000, 8000, 9900, 10000, "sound"),
        ("spar", 2000, 12000, 7999, 9900, 10000, "watch"),
        ("tension_leg", 1000, 8000, 10000, 9499, 12000, "stop"),
    ],
)
def test_check_health_boundaries(
    kind: str,
    wave: int,
    wind: int,
    visibility: int,
    gas: int,
    lifeboat: int,
    health: str,
) -> None:
    assert ohp_marine_checks.check_health(kind, wave, wind, visibility, gas, lifeboat) == health
    assert ohp_marine_checks.derive_result(health) == ("fail" if health == "stop" else "pass")


def test_platform_caps_and_share_helpers() -> None:
    assert ohp_platforms.depth_cap_m_milli("fixed_jacket") == 60000
    assert ohp_platforms.deck_power_cap_mw_milli("spar") == 100000
    assert ohp_platforms.export_pressure_cap_bar_milli("tension_leg") == 150000
    assert ohp_platforms.efficiency_floor_bp("grid_cable") == 6500
    assert ohp_stacks.nominal_ceiling_bp("soec") == 9000
    assert ohp_marine_checks.motion_class("spar") == "floating"
    assert ohp_marine_checks.motion_class("fixed_jacket") == "fixed"
    with pytest.raises(ValidationError):
        ohp_platforms.depth_cap_m_milli("jackup")
    with pytest.raises(ValidationError):
        ohp_marine_checks.check_health("jackup", 0, 0, 10000, 10000, 10000)
    assert ohp_platforms.active_share_bp([]) is None
    assert ohp_stacks.pass_share_bp([{"result": "pass"}, {"result": "fail"}]) == 5000
    assert ohp_runs.pass_share_bp([]) is None
    assert ohp_marine_checks.pass_share_bp([{"result": "pass"}]) == 10000
    assert ohp_reports.require_report_platform_kind(None) is None
    assert ohp_reports.require_report_platform_kind("spar") == "spar"
    with pytest.raises(ValidationError):
        ohp_reports.require_report_platform_kind("jackup")
