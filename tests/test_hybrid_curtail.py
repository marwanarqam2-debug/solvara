"""Curtailment allocation, hybrid reports, schema and CLI surface."""

from __future__ import annotations

import pytest

from solvara.errors import SolvaraError
from solvara.hybrid_curtail import allocate
from solvara.schema import SCHEMA_VERSION
from tests.conftest import Runner, assert_cli_surface, err, ok, report_payload
from tests.test_hybrid import active_plant
from tests.test_hybrid_forecast import INTERVAL, forecast

CURTAIL = (
    "hybcurtail add {code} --plant HYB-01 --starts-at {start} --ends-at {end}"
    " --instructed-limit-kw {limit} --reason {reason}"
    " --solar-available-kwh {solar} --wind-available-kwh {wind}"
)


def curtail(run: Runner, code: str = "CUR-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "start": "2026-06-01T10:00:00Z",
        "end": "2026-06-01T12:00:00Z",
        "limit": "400",
        "reason": "grid_constraint",
        "solar": "1000",
        "wind": "600",
        **over,
    }
    return ok(run, CURTAIL.format(code=code, **fields))["hyb_curtailment"]


@pytest.mark.parametrize(
    ("method", "expected"),
    [
        ("pro_rata", (500_000, 300_000)),
        ("priority_solar", (800_000, 0)),
        ("priority_wind", (200_000, 600_000)),
        ("equal", (400_000, 400_000)),
    ],
)
def test_allocate_methods_split_allowance_exactly(method: str, expected: tuple[int, int]) -> None:
    # 800 kWh allowance against 1000 solar + 600 wind available.
    assert allocate(800_000, 1_000_000, 600_000, method) == expected


def test_allocate_edge_cases() -> None:
    # Allowance above availability curtails nothing.
    assert allocate(2_000_000, 1_000_000, 600_000, "pro_rata") == (1_000_000, 600_000)
    assert allocate(0, 1_000_000, 600_000, "priority_solar") == (0, 0)
    # Equal split redistributes the half wind cannot use to solar.
    assert allocate(800_000, 1_000_000, 100_000, "equal") == (700_000, 100_000)
    # Pro-rata floors solar; wind takes the remainder watt-hour.
    assert allocate(100, 1, 2, "pro_rata") == (1, 2)
    assert allocate(10, 3, 7, "pro_rata") == (3, 7)
    solar, wind = allocate(7, 5, 5, "pro_rata")
    assert (solar, wind) == (3, 4) and solar + wind == 7
    with pytest.raises(SolvaraError):
        allocate(1, 1, 1, "first_come")


def test_curtailment_derives_allocation(seeded: Runner) -> None:
    active_plant(seeded)
    row = curtail(seeded)
    assert row["duration_minutes"] == 120 and row["available_wh"] == 1_600_000
    assert row["allowed_wh"] == 800_000 and row["curtailed_wh"] == 800_000
    assert row["solar_allowed_wh"] == 500_000 and row["wind_allowed_wh"] == 300_000
    assert row["solar_curtailed_wh"] == 500_000 and row["wind_curtailed_wh"] == 300_000
    assert row["curtailment_bp"] == 5000 and row["solar_curtailed_share_bp"] == 6250
    assert row["allocation_method"] == "pro_rata" and row["status"] == "recorded"
    listed = ok(seeded, "hybcurtail list --plant HYB-01 --reason grid_constraint")[
        "hyb_curtailments"
    ]
    assert [item["code"] for item in listed] == ["CUR-01"]


def test_curtailment_priority_method_from_plant(seeded: Runner) -> None:
    active_plant(seeded, method="priority_wind")
    row = curtail(seeded)
    assert row["solar_allowed_wh"] == 200_000 and row["wind_allowed_wh"] == 600_000
    assert row["wind_curtailed_wh"] == 0 and row["solar_curtailed_share_bp"] == 10_000


def test_curtailment_validation_and_overlap(seeded: Runner) -> None:
    active_plant(seeded)
    curtail(seeded)
    assert (
        err(
            seeded,
            CURTAIL.format(
                code="CUR-02",
                start="2026-06-01T11:00:00Z",
                end="2026-06-01T13:00:00Z",
                limit="400",
                reason="emergency",
                solar="10",
                wind="10",
            ),
        )
        == "curtailment_overlap"
    )
    assert (
        err(
            seeded,
            CURTAIL.format(
                code="CUR-02",
                start="2026-06-02T10:00:00Z",
                end="2026-06-02T12:00:00Z",
                limit="801",
                reason="emergency",
                solar="10",
                wind="10",
            ),
        )
        == "instructed_exceeds_limit"
    )
    # Solar available past 500 kW over two hours is impossible.
    assert (
        err(
            seeded,
            CURTAIL.format(
                code="CUR-02",
                start="2026-06-02T10:00:00Z",
                end="2026-06-02T12:00:00Z",
                limit="400",
                reason="emergency",
                solar="1001",
                wind="10",
            ),
        )
        == "energy_exceeds_nameplate"
    )
    assert (
        err(
            seeded,
            CURTAIL.format(
                code="CUR-02",
                start="2026-06-02T12:00:00Z",
                end="2026-06-02T10:00:00Z",
                limit="400",
                reason="emergency",
                solar="10",
                wind="10",
            ),
        )
        == "bad_window"
    )
    assert err(seeded, "hybcurtail status CUR-01 verified --on 2026-06-01") == (
        "segregation_of_duties"
    )
    verified = ok(
        seeded, "hybcurtail status CUR-01 verified --on 2026-06-02", actor="assurance.lead"
    )["hyb_curtailment"]
    assert verified["status"] == "verified" and verified["verified_by"] == "assurance.lead"


def test_hybrid_reports_flag_concerns(seeded: Runner) -> None:
    active_plant(seeded)
    report = report_payload(seeded, "hyb_plant_report", "hybplant report", expect=1)
    assert report["plant_count"] == 1 and report["active_count"] == 1
    assert report["oversize_bp"] == 12_500 and report["silent_count"] == 1
    assert report["has_plant_concern"] is True
    forecast(seeded)
    ok(seeded, "hybforecast status FC-01 verified --on 2026-06-01", actor="assurance.lead")
    curtail(seeded)
    report = report_payload(seeded, "hyb_curtailment_report", "hybcurtail report", expect=1)
    assert report["curtailed_wh"] == 800_000 and report["unverified_count"] == 1
    assert report["solar_curtailed_share_bp"] == 6250
    ok(seeded, "hybcurtail status CUR-01 verified --on 2026-06-02", actor="assurance.lead")
    report = report_payload(seeded, "hyb_curtailment_report", "hybcurtail report")
    assert report["verified_count"] == 1 and report["has_curtailment_concern"] is False
    report = report_payload(seeded, "hyb_plant_report", "hybplant report")
    assert report["silent_count"] == 0 and report["has_plant_concern"] is False


def test_clipping_concern_report(seeded: Runner) -> None:
    active_plant(seeded)
    forecast(seeded)
    ok(seeded, "hybforecast status FC-01 verified --on 2026-06-01", actor="assurance.lead")
    # 900 kWh generated, 600 exported: a third clipped, past the fifth.
    ok(
        seeded,
        INTERVAL.format(
            code="INT-01", start="2026-06-01T12:00:00Z", solar="500", wind="400", exported="600"
        ),
    )
    ok(seeded, "hybinterval status INT-01 verified --on 2026-06-01", actor="assurance.lead")
    report = report_payload(seeded, "hyb_plant_report", "hybplant report", expect=1)
    assert report["clipping_bp"] == 3333 and report["clipping_concern_count"] == 1


def test_schema_and_cli_surface(seeded: Runner) -> None:
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    mutating = {
        f"hyb{group} {action}"
        for group in ("plant", "component", "forecast", "curtail", "interval")
        for action in ("add", "status")
    }
    reads = {
        f"hyb{group} {action}"
        for group in ("plant", "component", "forecast", "curtail", "interval")
        for action in ("list", "show")
    } | {"hybplant report", "hybcurtail report"}
    assert_cli_surface(mutating, reads)
