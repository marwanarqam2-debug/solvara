"""Refrigerant checks and the heat-pump unit report.

Leak share and tight/watch/repair health derived from charge,
moisture and the superheat/subcooling bands; verification
second-person. The report exits 1 on an active unit with a
failed or stale run, missing loops, failed or stale
refrigerant evidence, unverified records, seasonal COP below
the promised minimum or refrigerant watch/repair, and exits 0
when the evidence is fresh, verified and passing. Units that
are not active report without concerns.
"""

from __future__ import annotations

import pytest

from tests.conftest import Runner, err, ok
from tests.test_ihp_ops import active_loops, active_unit, add_run, add_unit

CHECK = (
    "ihprefrigerant add {code} --unit {unit}"
    " --checked-on {checked} --charge-kg-milli {charge}"
    " --leaked-kg-milli {leaked} --topup-kg-milli {topup}"
    " --suction-pressure-milli-bar {suction}"
    " --discharge-pressure-milli-bar {discharge}"
    " --superheat-milli-c {superheat}"
    " --subcooling-milli-c {subcooling}"
    " --moisture-ppm {moisture}"
)


def _check_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "unit": "IHP-01",
        "checked": "2026-01-05",
        "charge": "500000",
        "leaked": "2500",
        "topup": "2500",
        "suction": "5000",
        "discharge": "15000",
        "superheat": "5000",
        "subcooling": "5000",
        "moisture": "20",
    }
    fields.update(over)
    return fields


def add_check(run: Runner, code: str = "CHK-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, CHECK.format(**_check_fields(code, **over)))["ihp_refrigerant_check"]


def healthy_fleet(run: Runner) -> None:
    """Active unit, both loops, one verified run and check."""
    active_unit(run)
    active_loops(run)
    add_run(run)
    ok(run, "ihprun status RUN-01 verified --on 2026-01-06", actor="qa.lead")
    add_check(run)
    ok(run, "ihprefrigerant status CHK-01 verified --on 2026-01-06", actor="qa.lead")


def report(run: Runner, as_of: str = "2026-01-10") -> tuple[int, dict]:  # type: ignore[type-arg]
    status, payload, _ = run("ihpunit", "report", "--as-of", as_of)
    return status, payload  # type: ignore[return-value]


def test_check_derived_figures(seeded: Runner) -> None:
    active_unit(seeded)
    check = add_check(seeded)
    assert check["leak_bp"] == 50
    assert check["health"] == "tight"
    assert check["result"] == "pass"
    assert check["pressure_ratio_bp"] == 30000
    assert check["remaining_kg_milli"] == 500000


@pytest.mark.parametrize(
    ("over", "health", "result"),
    [
        ({"leaked": "10000"}, "watch", "pass"),
        ({"leaked": "30000"}, "repair", "fail"),
        ({"moisture": "75"}, "watch", "pass"),
        ({"moisture": "150"}, "repair", "fail"),
        ({"superheat": "15000"}, "repair", "fail"),
        ({"subcooling": "500"}, "repair", "fail"),
        ({"leaked": "5000"}, "tight", "pass"),
        ({"leaked": "25000"}, "watch", "pass"),
    ],
)
def test_check_health_grades(
    seeded: Runner, over: dict[str, str], health: str, result: str
) -> None:
    active_unit(seeded)
    check = add_check(seeded, **over)
    assert check["health"] == health
    assert check["result"] == result


@pytest.mark.parametrize(
    ("over", "code"),
    [
        ({"leaked": "600000"}, "ihp_leaked_above_charge"),
        ({"topup": "600000"}, "ihp_topup_above_charge"),
        ({"discharge": "5000"}, "ihp_pressure_inverted"),
        ({"checked": "2025-12-31"}, "ihp_check_before_unit"),
        ({"charge": "999"}, "ihp_charge_kg_milli_out_of_range"),
    ],
)
def test_check_gates(seeded: Runner, over: dict[str, str], code: str) -> None:
    active_unit(seeded)
    assert err(seeded, CHECK.format(**_check_fields("CHK-X", **over))) == code


def test_check_duplicate_day_and_verification(seeded: Runner) -> None:
    active_unit(seeded)
    add_check(seeded)
    assert err(seeded, CHECK.format(**_check_fields("CHK-02"))) == "ihp_check_duplicate_day"
    status, payload, _ = seeded(
        "ihprefrigerant", "status", "CHK-01", "verified", "--on", "2026-01-06"
    )
    assert status == 1
    assert payload["error"] == "segregation_of_duties"  # type: ignore[index]
    verified = ok(seeded, "ihprefrigerant status CHK-01 verified --on 2026-01-06", actor="qa.lead")[
        "ihp_refrigerant_check"
    ]
    assert verified["verified_by"] == "qa.lead"


def test_report_healthy_exits_zero(seeded: Runner) -> None:
    healthy_fleet(seeded)
    status, payload = report(seeded)
    assert status == 0
    body = payload["ihp_unit_report"]
    assert body["unit_count"] == 1
    assert body["concern_count"] == 0
    assert body["has_ihp_concern"] is False
    row = body["units"][0]
    assert row["seasonal_cop_milli"] == 4000
    assert row["seasonal_grade"] == "good"
    assert row["latest_health"] == "tight"
    assert row["concerns"] == []


def test_report_no_evidence_exits_one(seeded: Runner) -> None:
    active_unit(seeded)
    status, payload = report(seeded)
    assert status == 1
    concerns = payload["ihp_unit_report"]["units"][0]["concerns"]
    assert "no_source_loop" in concerns
    assert "no_sink_loop" in concerns
    assert "no_run" in concerns
    assert "no_refrigerant_check" in concerns


def test_report_unverified_exits_one(seeded: Runner) -> None:
    active_unit(seeded)
    active_loops(seeded)
    add_run(seeded)
    add_check(seeded)
    status, payload = report(seeded)
    assert status == 1
    assert "unverified_record" in payload["ihp_unit_report"]["units"][0]["concerns"]


def test_report_stale_evidence_exits_one(seeded: Runner) -> None:
    healthy_fleet(seeded)
    status, payload = report(seeded, as_of="2026-06-01")
    assert status == 1
    concerns = payload["ihp_unit_report"]["units"][0]["concerns"]
    assert "run_stale" in concerns
    assert "refrigerant_stale" in concerns


def test_report_failed_run_exits_one(seeded: Runner) -> None:
    active_unit(seeded)
    active_loops(seeded)
    add_run(seeded, heat="40000000")  # COP 2.0, below the 3.0 promise
    ok(seeded, "ihprun status RUN-01 verified --on 2026-01-06", actor="qa.lead")
    add_check(seeded)
    ok(seeded, "ihprefrigerant status CHK-01 verified --on 2026-01-06", actor="qa.lead")
    status, payload = report(seeded)
    assert status == 1
    row = payload["ihp_unit_report"]["units"][0]
    assert "run_failed" in row["concerns"]
    assert row["seasonal_grade"] == "poor"


def test_report_seasonal_cop_low_exits_one(seeded: Runner) -> None:
    active_unit(seeded)
    active_loops(seeded)
    for index in (1, 2, 3):
        add_run(
            seeded,
            f"RUN-0{index}",
            run_on=f"2026-01-0{4 + index}",
            heat="56000000",  # COP 2.8 each
        )
        ok(
            seeded,
            f"ihprun status RUN-0{index} verified --on 2026-01-08",
            actor="qa.lead",
        )
    add_check(seeded)
    ok(seeded, "ihprefrigerant status CHK-01 verified --on 2026-01-06", actor="qa.lead")
    status, payload = report(seeded)
    assert status == 1
    row = payload["ihp_unit_report"]["units"][0]
    assert row["seasonal_cop_milli"] == 2800
    assert "seasonal_cop_low" in row["concerns"]


def test_report_refrigerant_watch_exits_one(seeded: Runner) -> None:
    active_unit(seeded)
    active_loops(seeded)
    add_run(seeded)
    ok(seeded, "ihprun status RUN-01 verified --on 2026-01-06", actor="qa.lead")
    add_check(seeded, leaked="10000")
    ok(seeded, "ihprefrigerant status CHK-01 verified --on 2026-01-06", actor="qa.lead")
    status, payload = report(seeded)
    assert status == 1
    assert "refrigerant_watch" in payload["ihp_unit_report"]["units"][0]["concerns"]


def test_report_draft_unit_no_concern(seeded: Runner) -> None:
    add_unit(seeded)
    status, payload = report(seeded)
    assert status == 0
    assert payload["ihp_unit_report"]["units"][0]["concern"] is False


def test_report_source_filter(seeded: Runner) -> None:
    healthy_fleet(seeded)
    status, payload, _ = seeded(
        "ihpunit", "report", "--source-kind", "river", "--as-of", "2026-01-10"
    )
    assert status == 0
    assert payload["ihp_unit_report"]["unit_count"] == 0  # type: ignore[index]


def test_check_list_filters(seeded: Runner) -> None:
    active_unit(seeded)
    add_check(seeded)
    rows = ok(seeded, "ihprefrigerant list --unit IHP-01 --health tight")["ihp_refrigerant_checks"]
    assert [row["code"] for row in rows] == ["CHK-01"]
    assert ok(seeded, "ihprefrigerant list --health repair")["ihp_refrigerant_checks"] == []
