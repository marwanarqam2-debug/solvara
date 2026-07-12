"""Water-quality checks and the recovery-plant report.

Health bands per source (immersion tightest), second-person
verification, and the report concern set: an active plant
exits 1 on a failed run or water check, unverified records,
no approved exchanger, a missing or stale run, missing or
stale water evidence, or watch/stop latest water; draft and
retired plants report without concerns.
"""

from __future__ import annotations

import pytest

from tests.conftest import Runner, err, ok
from tests.test_dcw_ops import active_plant, add_plant, add_run, approved_exchanger

WATER = (
    "dcwwater add {code} --plant {plant} --checked-on {checked}"
    " --ph-milli {ph} --conductivity-us-cm {cond}"
    " --hardness-mg-l-milli {hard} --legionella-cfu-l {leg}"
)


def _water_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "plant": "DCW-01",
        "checked": "2026-01-05",
        "ph": "7500",
        "cond": "1000",
        "hard": "150000",
        "leg": "10",
    }
    fields.update(over)
    return fields


def add_water(run: Runner, code: str = "WQ-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, WATER.format(**_water_fields(code, **over)))["dcw_water_check"]


def healthy_plant(run: Runner) -> None:
    """Active plant, approved exchanger, verified run and check."""
    active_plant(run)
    approved_exchanger(run)
    add_run(run)
    ok(run, "dcwrun status RUN-01 verified --on 2026-01-06", actor="qa.lead")
    add_water(run)
    ok(run, "dcwwater status WQ-01 verified --on 2026-01-06", actor="qa.lead")


def report(run: Runner, as_of: str = "2026-01-10") -> tuple[int, dict]:  # type: ignore[type-arg]
    status, payload, _ = run("dcwplant", "report", "--as-of", as_of)
    return status, payload["dcw_plant_report"]  # type: ignore[index,return-value]


def test_water_health_bands_and_verification(seeded: Runner) -> None:
    active_plant(seeded)
    sound = add_water(seeded)
    assert sound["health"] == "sound" and sound["result"] == "pass" and sound["passed"]
    assert err(seeded, "dcwwater status WQ-01 verified --on 2026-01-06") == "segregation_of_duties"
    verified = ok(seeded, "dcwwater status WQ-01 verified --on 2026-01-06", actor="qa.lead")[
        "dcw_water_check"
    ]
    assert verified["status"] == "verified" and verified["verified_by"] == "qa.lead"
    watch = add_water(seeded, "WQ-02", checked="2026-01-06", cond="2000")
    assert watch["health"] == "watch" and watch["result"] == "pass"
    stop = add_water(seeded, "WQ-03", checked="2026-01-07", leg="1001")
    assert stop["health"] == "stop" and stop["result"] == "fail" and not stop["passed"]
    assert (
        err(seeded, WATER.format(**_water_fields("WQ-04", checked="2026-01-05")))
        == "dcw_water_duplicate_day"
    )
    assert (
        err(seeded, WATER.format(**_water_fields("WQ-05", checked="2025-12-31")))
        == "dcw_water_before_plant"
    )
    assert err(seeded, "dcwwater show WQ-99") == "dcw_water_check_not_found"
    checks = ok(seeded, "dcwwater list --health stop")["dcw_water_checks"]
    assert [row["code"] for row in checks] == ["WQ-03"]


def test_immersion_water_bands_are_tighter(seeded: Runner) -> None:
    active_plant(
        seeded,
        source="immersion",
        rated="100000000",
        flow="1000000",
        supply="60000",
        ret="40000",
        efficiency="6000",
    )
    # Sound for a liquid loop, watch for immersion conductivity.
    check = add_water(seeded, cond="1200", hard="90000", leg="10")
    assert check["health"] == "watch"
    stop = add_water(seeded, "WQ-02", checked="2026-01-06", leg="501")
    assert stop["health"] == "stop"


def test_report_healthy_plant_exits_zero(seeded: Runner) -> None:
    healthy_plant(seeded)
    status, payload = report(seeded)
    assert status == 0
    assert payload["plant_count"] == 1 and payload["active_count"] == 1
    assert payload["concern_count"] == 0 and not payload["has_dcw_concern"]
    assert payload["verified_recovered_kwh_milli"] == 83_720_000
    row = payload["plants"][0]
    assert row["approved_exchangers"] == 1
    assert row["latest_efficiency_grade"] == "B"
    assert row["latest_health"] == "sound"
    assert row["concerns"] == [] and not row["concern"]


def test_report_unverified_and_missing_evidence(seeded: Runner) -> None:
    active_plant(seeded)
    status, payload = report(seeded)
    assert status == 1 and payload["has_dcw_concern"]
    assert payload["plants"][0]["concerns"] == [
        "no_approved_exchanger",
        "no_run",
        "no_water_check",
    ]
    approved_exchanger(seeded)
    add_run(seeded)
    add_water(seeded)
    status, payload = report(seeded)
    assert status == 1
    assert payload["plants"][0]["concerns"] == ["unverified_record"]
    assert payload["unverified_count"] == 2


def test_report_failed_run_and_water(seeded: Runner) -> None:
    active_plant(seeded)
    approved_exchanger(seeded)
    add_run(seeded, load="20000000")  # misses the efficiency promise
    ok(seeded, "dcwrun status RUN-01 verified --on 2026-01-06", actor="qa.lead")
    add_water(seeded, leg="5000")
    ok(seeded, "dcwwater status WQ-01 verified --on 2026-01-06", actor="qa.lead")
    status, payload = report(seeded)
    assert status == 1
    assert payload["plants"][0]["concerns"] == ["run_failed", "water_failed", "water_stop"]
    assert payload["failed_run_count"] == 1 and payload["failed_check_count"] == 1


def test_report_stale_run_and_water(seeded: Runner) -> None:
    healthy_plant(seeded)
    status, payload = report(seeded, as_of="2026-02-20")
    assert status == 1
    assert payload["plants"][0]["concerns"] == ["run_stale", "water_stale"]
    assert payload["plants"][0]["run_age_days"] == 46


def test_report_watch_water_is_a_concern(seeded: Runner) -> None:
    active_plant(seeded)
    approved_exchanger(seeded)
    add_run(seeded)
    ok(seeded, "dcwrun status RUN-01 verified --on 2026-01-06", actor="qa.lead")
    add_water(seeded, cond="2000")
    ok(seeded, "dcwwater status WQ-01 verified --on 2026-01-06", actor="qa.lead")
    status, payload = report(seeded)
    assert status == 1
    assert payload["plants"][0]["concerns"] == ["water_watch"]


def test_report_draft_plant_has_no_concerns(seeded: Runner) -> None:
    add_plant(seeded)
    status, payload = report(seeded)
    assert status == 0
    assert payload["plants"][0]["status"] == "draft"
    assert payload["plants"][0]["concerns"] == []


def test_report_source_filter(seeded: Runner) -> None:
    healthy_plant(seeded)
    status, payload, _ = seeded(
        "dcwplant", "report", "--source-kind", "immersion", "--as-of", "2026-01-10"
    )
    assert status == 0
    assert payload["dcw_plant_report"]["plant_count"] == 0  # type: ignore[index]
    status, payload, _ = seeded(
        "dcwplant", "report", "--source-kind", "liquid_loop", "--as-of", "2026-01-10"
    )
    assert status == 0
    assert payload["dcw_plant_report"]["plant_count"] == 1  # type: ignore[index]


@pytest.mark.parametrize(
    ("over", "code"),
    [
        ({"ph": "14001"}, "dcw_ph_milli_out_of_range"),
        ({"cond": "200001"}, "dcw_conductivity_us_cm_out_of_range"),
        ({"hard": "2000001"}, "dcw_hardness_mg_l_milli_out_of_range"),
        ({"leg": "10000001"}, "dcw_legionella_cfu_l_out_of_range"),
    ],
)
def test_water_range_gates(seeded: Runner, over: dict[str, str], code: str) -> None:
    active_plant(seeded)
    assert err(seeded, WATER.format(**_water_fields("WQ-09", **over))) == code
