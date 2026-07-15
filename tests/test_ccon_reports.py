"""Chamber checks and the CO2-cured concrete chamber report.

Check health derives sound/watch/stop from seal leak, sensor
coverage, pressure and humidity, with bands tightened for
sealed chambers; a stop check fails. The chamber report exits
1 when an active chamber has a failed or stale batch or check,
unverified records, no approved lot, or watch/stop latest
check evidence, and exits 0 when the evidence is clean and
current. Draft chambers report without concerns. Pure derived
figures are pinned at their band boundaries.
"""

from __future__ import annotations

import pytest

from solvara import ccon_batches, ccon_chambers, ccon_checks, ccon_lots, ccon_reports
from solvara.errors import ValidationError
from tests.conftest import Runner, err_status, ok
from tests.test_ccon_ops import active_chamber, add_batch, add_chamber, approved_lot

CHECK = (
    "cconcheck add {code} --chamber {chamber}"
    " --checked-on {checked} --seal-leak-bp {leak}"
    " --sensor-coverage-bp {coverage}"
    " --pressure-milli-bar {pressure} --humidity-bp {humidity}"
)


def _check_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "chamber": "CH-01",
        "checked": "2026-01-09",
        "leak": "10",
        "coverage": "9950",
        "pressure": "1200",
        "humidity": "8000",
    }
    fields.update(over)
    return fields


def add_check(run: Runner, code: str = "K-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, CHECK.format(**_check_fields(code, **over)))["ccon_check"]


def verified_check(run: Runner, code: str = "K-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_check(run, code, **over)
    return ok(run, f"cconcheck status {code} verified --on 2026-01-11", actor="qa.lead")[
        "ccon_check"
    ]


def clean_chamber(run: Runner) -> None:
    active_chamber(run)
    approved_lot(run)
    add_batch(run)
    ok(run, "cconbatch status B-01 verified --on 2026-01-11", actor="qa.lead")
    verified_check(run)


def report(run: Runner, as_of: str = "2026-01-15") -> tuple[int, dict]:  # type: ignore[type-arg]
    status, payload, _ = run("cconchamber", "report", "--as-of", as_of)
    return status, payload["ccon_chamber_report"]  # type: ignore[index,return-value]


def test_check_sound_watch_stop_sealed(seeded: Runner) -> None:
    active_chamber(seeded)
    sound = add_check(seeded)
    assert sound["health"] == "sound" and sound["result"] == "pass"
    watch = add_check(seeded, "K-02", checked="2026-01-10", leak="200")
    assert watch["health"] == "watch" and watch["result"] == "pass"
    stop = add_check(seeded, "K-03", checked="2026-01-11", leak="501")
    assert stop["health"] == "stop" and stop["result"] == "fail"
    assert stop["passed"] is False
    listed = ok(seeded, "cconcheck list --health stop")["ccon_checks"]
    assert [row["code"] for row in listed] == ["K-03"]
    # One live check per chamber per day.
    status, code = err_status(seeded, CHECK.format(**_check_fields("K-04")))
    assert status == 1 and code == "ccon_check_duplicate_day"
    # Verification is second-person.
    status, code = err_status(seeded, "cconcheck status K-01 verified --on 2026-01-11")
    assert status == 1 and code == "segregation_of_duties"
    verified = ok(seeded, "cconcheck status K-01 verified --on 2026-01-11", actor="qa.lead")[
        "ccon_check"
    ]
    assert verified["verified_by"] == "qa.lead"


def test_report_clean_chamber_exits_zero(seeded: Runner) -> None:
    clean_chamber(seeded)
    status, payload = report(seeded)
    assert status == 0 and payload["has_ccon_concern"] is False
    assert payload["chamber_count"] == 1 and payload["active_count"] == 1
    assert payload["verified_uptake_kg_milli"] == 750000
    assert payload["verified_concrete_m3_milli"] == 50000
    row = payload["chambers"][0]
    assert row["concern"] is False and row["concerns"] == []
    assert row["latest_strength_grade"] == "B" and row["latest_health"] == "sound"
    assert row["batch_age_days"] == 5 and row["check_age_days"] == 6
    # Text rendering carries the headline.
    status, _, text = seeded("cconchamber", "report", "--as-of", "2026-01-15", as_json=False)
    assert status == 0 and "curing chambers" in text


def test_report_unverified_and_no_lot_exit_one(seeded: Runner) -> None:
    active_chamber(seeded)
    status, payload = report(seeded)
    assert status == 1 and payload["has_ccon_concern"] is True
    assert payload["chambers"][0]["concerns"] == [
        "no_approved_lot",
        "no_batch",
        "no_check",
    ]
    approved_lot(seeded)
    add_batch(seeded)
    verified_check(seeded)
    status, payload = report(seeded)
    assert status == 1
    assert payload["chambers"][0]["concerns"] == ["unverified_record"]
    assert payload["unverified_count"] == 1


def test_report_failed_batch_and_watch_check_exit_one(seeded: Runner) -> None:
    active_chamber(seeded)
    approved_lot(seeded)
    add_batch(seeded, strength="30000")
    ok(seeded, "cconbatch status B-01 verified --on 2026-01-11", actor="qa.lead")
    verified_check(seeded, leak="200")
    status, payload = report(seeded)
    assert status == 1
    assert payload["chambers"][0]["concerns"] == ["batch_failed", "check_watch"]
    assert payload["failed_batch_count"] == 1


def test_report_stale_evidence_exit_one(seeded: Runner) -> None:
    clean_chamber(seeded)
    # Batch 31 days old at 2026-02-10: past the 30-day cadence.
    status, payload = report(seeded, as_of="2026-02-10")
    assert status == 1 and payload["chambers"][0]["concerns"] == ["batch_stale"]
    # Check also stale past 90 days.
    status, payload = report(seeded, as_of="2026-04-15")
    assert status == 1
    assert payload["chambers"][0]["concerns"] == ["batch_stale", "check_stale"]


def test_report_draft_chamber_no_concern_and_filter(seeded: Runner) -> None:
    add_chamber(seeded)
    active_chamber(seeded, "CH-02", product="paver", purity="9800")
    status, payload = report(seeded)
    assert status == 1  # CH-02 is active with no evidence
    rows = {row["chamber"]: row for row in payload["chambers"]}
    assert rows["CH-01"]["concern"] is False
    assert rows["CH-02"]["concern"] is True
    status, payload, _ = seeded(
        "cconchamber", "report", "--product-kind", "precast", "--as-of", "2026-01-15"
    )
    assert status == 0
    assert payload["ccon_chamber_report"]["chamber_count"] == 1  # type: ignore[index]


@pytest.mark.parametrize(
    ("purity", "moisture", "grade"),
    [
        (9950, 50, "premium"),
        (9949, 50, "standard"),
        (9950, 51, "standard"),
        (9800, 200, "standard"),
        (9799, 200, "off_spec"),
        (9800, 201, "off_spec"),
    ],
)
def test_lot_grade_boundaries(purity: int, moisture: int, grade: str) -> None:
    assert ccon_lots.lot_grade(purity, moisture) == grade
    assert ccon_lots.derive_result(purity, purity) == "pass"
    assert ccon_lots.derive_result(purity - 1, purity) == "fail"


@pytest.mark.parametrize(
    ("strength", "grade"),
    [(50000, "A"), (49999, "B"), (40000, "B"), (39999, "C"), (30000, "C"), (29999, "D")],
)
def test_strength_grade_boundaries(strength: int, grade: str) -> None:
    assert ccon_batches.strength_grade(strength) == grade


def test_batch_derived_figure_boundaries() -> None:
    assert ccon_batches.uptake_kg_milli(1000, 1000) == 0
    assert ccon_batches.uptake_kg_m3_milli(750000, 50000) == 15000
    # Half-up rounding on the per-metre figure.
    assert ccon_batches.uptake_kg_m3_milli(1, 2000) == 1
    assert ccon_batches.uptake_efficiency_bp(1, 3) == 3333
    assert ccon_batches.uptake_efficiency_bp(0, 0) == 0
    # Exact-ratio pass: uptake a hair under the promise fails
    # even though the rounded per-metre figure reads as meeting it.
    assert ccon_batches.derive_result(499, 50000, 40000, 10, 40000) == "fail"
    assert ccon_batches.derive_result(500, 50000, 40000, 10, 40000) == "pass"
    assert ccon_batches.derive_result(500, 50000, 39999, 10, 40000) == "fail"


@pytest.mark.parametrize(
    ("mode", "leak", "coverage", "pressure", "humidity", "health"),
    [
        ("sealed", 50, 9900, 1100, 6000, "sound"),
        ("sealed", 51, 9900, 1100, 8000, "watch"),
        ("sealed", 500, 9900, 1100, 8000, "watch"),
        ("sealed", 501, 9900, 1100, 8000, "stop"),
        ("sealed", 10, 8999, 1200, 8000, "stop"),
        ("sealed", 10, 9950, 999, 8000, "stop"),
        ("sealed", 10, 9950, 1200, 9901, "stop"),
        ("drum", 200, 9500, 1020, 5000, "sound"),
        ("drum", 200, 9500, 1020, 4999, "watch"),
        ("tunnel", 100, 9500, 1050, 9500, "sound"),
    ],
)
def test_check_health_boundaries(
    mode: str, leak: int, coverage: int, pressure: int, humidity: int, health: str
) -> None:
    assert ccon_checks.check_health(mode, leak, coverage, pressure, humidity) == health
    assert ccon_checks.derive_result(health) == ("fail" if health == "stop" else "pass")


def test_chamber_caps_and_share_helpers() -> None:
    assert ccon_chambers.capacity_cap_m3_milli("drum") == 50000
    assert ccon_chambers.conc_cap_bp("sealed") == 10000
    with pytest.raises(ValidationError):
        ccon_chambers.capacity_cap_m3_milli("open_air")
    with pytest.raises(ValidationError):
        ccon_checks.check_health("open_air", 0, 10000, 1200, 8000)
    assert ccon_chambers.active_share_bp([]) is None
    assert ccon_lots.pass_share_bp([{"result": "pass"}, {"result": "fail"}]) == 5000
    assert ccon_batches.pass_share_bp([]) is None
    assert ccon_checks.pass_share_bp([{"result": "pass"}]) == 10000
    assert ccon_reports.require_report_product_kind(None) is None
    assert ccon_reports.require_report_product_kind("paver") == "paver"
    with pytest.raises(ValidationError):
        ccon_reports.require_report_product_kind("beam")
