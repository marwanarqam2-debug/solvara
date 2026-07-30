"""Safety checks and the battery-swap station report.

Check health derives sound/watch/stop from connector wear,
thermal coverage, coolant leak and insulation resistance, with
bands tightened for robotic stations; a stop check fails. The
station report exits 1 when an active station has a failed or
stale swap or check, unverified records, no approved lot, or
watch/stop latest check evidence, and exits 0 when the
evidence is clean and current. Draft stations report without
concerns. Pure derived figures are pinned at their band
boundaries.
"""

from __future__ import annotations

import pytest

from solvara import bswap_checks, bswap_lots, bswap_stations, bswap_swaps
from solvara.errors import ValidationError
from tests.conftest import Runner, err_status, ok
from tests.test_bswap_ops import active_station, add_station, add_swap, approved_lot

CHECK = (
    "bswapcheck add {code} --station {station}"
    " --checked-on {checked} --connector-wear-bp {wear}"
    " --thermal-coverage-bp {coverage}"
    " --coolant-leak-bp {leak} --insulation-mohm {insulation}"
)


def _check_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "station": "ST-01",
        "checked": "2026-01-09",
        "wear": "500",
        "coverage": "9950",
        "leak": "50",
        "insulation": "8000",
    }
    fields.update(over)
    return fields


def add_check(run: Runner, code: str = "K-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, CHECK.format(**_check_fields(code, **over)))["bswap_check"]


def verified_check(run: Runner, code: str = "K-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_check(run, code, **over)
    return ok(run, f"bswapcheck status {code} verified --on 2026-01-11", actor="qa.lead")[
        "bswap_check"
    ]


def clean_station(run: Runner) -> None:
    active_station(run)
    approved_lot(run)
    add_swap(run)
    ok(run, "bswapswap status SW-01 verified --on 2026-01-11", actor="qa.lead")
    verified_check(run)


def report(run: Runner, as_of: str = "2026-01-15") -> tuple[int, dict]:  # type: ignore[type-arg]
    status, payload, _ = run("bswapstation", "report", "--as-of", as_of)
    return status, payload["bswap_station_report"]  # type: ignore[index,return-value]


def test_check_sound_watch_stop_robotic(seeded: Runner) -> None:
    active_station(seeded)
    sound = add_check(seeded)
    assert sound["health"] == "sound" and sound["result"] == "pass"
    watch = add_check(seeded, "K-02", checked="2026-01-10", wear="2000")
    assert watch["health"] == "watch" and watch["result"] == "pass"
    stop = add_check(seeded, "K-03", checked="2026-01-11", wear="4001")
    assert stop["health"] == "stop" and stop["result"] == "fail"
    assert stop["passed"] is False
    listed = ok(seeded, "bswapcheck list --health stop")["bswap_checks"]
    assert [row["code"] for row in listed] == ["K-03"]
    # One live check per station per day.
    status, code = err_status(seeded, CHECK.format(**_check_fields("K-04")))
    assert status == 1 and code == "bswap_check_duplicate_day"
    # Verification is second-person and may not predate the check.
    status, _ = err_status(seeded, "bswapcheck status K-01 verified --on 2026-01-11")
    assert status == 1
    status, code = err_status(
        seeded, "bswapcheck status K-01 verified --on 2026-01-08", actor="qa.lead"
    )
    assert status == 2 and code == "bswap_check_verified_before_check"


def test_report_clean_station_exits_zero(seeded: Runner) -> None:
    clean_station(seeded)
    status, payload = report(seeded)
    assert status == 0 and payload["has_bswap_concern"] is False
    assert payload["station_count"] == 1 and payload["active_count"] == 1
    assert payload["swap_count"] == 1
    assert payload["verified_energy_kwh_milli"] == 54000
    row = payload["stations"][0]
    assert row["concern"] is False and row["concerns"] == []
    assert row["latest_turnaround_grade"] == "A"
    assert row["latest_health"] == "sound"
    assert row["approved_lots"] == 1 and row["unverified_count"] == 0


def test_report_concerns_exit_one(seeded: Runner) -> None:
    active_station(seeded)
    # No lot, no swap, no check yet.
    status, payload = report(seeded)
    assert status == 1 and payload["has_bswap_concern"] is True
    assert payload["stations"][0]["concerns"] == [
        "no_approved_lot",
        "no_swap",
        "no_check",
    ]
    approved_lot(seeded)
    add_swap(seeded, duration="301")  # failed and unverified
    add_check(seeded, wear="2000")  # watch and unverified
    status, payload = report(seeded)
    assert status == 1
    concerns = payload["stations"][0]["concerns"]
    assert "swap_failed" in concerns
    assert "unverified_record" in concerns
    assert "check_watch" in concerns
    assert payload["failed_swap_count"] == 1
    assert payload["unverified_count"] == 2


def test_report_stale_evidence_and_draft(seeded: Runner) -> None:
    clean_station(seeded)
    add_station(seeded, "ST-02")  # draft: information, not alarm
    status, payload = report(seeded, as_of="2026-06-01")
    assert status == 1
    rows = {row["station"]: row for row in payload["stations"]}
    assert "swap_stale" in rows["ST-01"]["concerns"]
    assert "check_stale" in rows["ST-01"]["concerns"]
    assert rows["ST-02"]["concern"] is False
    # Vehicle filter narrows the scan.
    status, payload, _ = seeded(
        "bswapstation", "report", "--vehicle-kind", "truck", "--as-of", "2026-01-15"
    )
    assert status == 0 and payload["bswap_station_report"]["station_count"] == 0  # type: ignore[index]


def test_pure_derived_boundaries() -> None:
    assert bswap_stations.bay_cap("robotic") == 8
    assert bswap_stations.pack_slot_cap("manual_assist") == 16
    assert bswap_stations.turnaround_floor_seconds("drive_through") == 180
    with pytest.raises(ValidationError):
        bswap_stations.bay_cap("teleport")
    assert bswap_lots.lot_grade(9500, 50000) == "premium"
    assert bswap_lots.lot_grade(9499, 50000) == "standard"
    assert bswap_lots.lot_grade(8800, 100001) == "off_spec"
    assert bswap_lots.derive_result(8500, 8500) == "pass"
    assert bswap_lots.derive_result(8499, 8500) == "fail"
    assert bswap_swaps.soc_gain_bp(2000, 9200) == 7200
    assert bswap_swaps.energy_kwh_milli(75000, 7200) == 54000
    assert bswap_swaps.energy_kwh_milli(33333, 1) == 3
    assert bswap_swaps.turnaround_grade(150, 300) == "A"
    assert bswap_swaps.turnaround_grade(151, 300) == "B"
    assert bswap_swaps.turnaround_grade(300, 300) == "C"
    assert bswap_swaps.turnaround_grade(301, 300) == "D"
    assert bswap_swaps.derive_result(300, 8500, 8500, 300, 8500, 8500) == "pass"
    assert bswap_swaps.derive_result(301, 8500, 8500, 300, 8500, 8500) == "fail"
    assert bswap_checks.check_health("robotic", 1000, 9900, 100, 5000) == "sound"
    assert bswap_checks.check_health("robotic", 1001, 9900, 100, 5000) == "watch"
    assert bswap_checks.check_health("robotic", 4000, 9900, 100, 5000) == "watch"
    assert bswap_checks.check_health("robotic", 4001, 9900, 100, 5000) == "stop"
    # The same wear is sound on a manual-assist station.
    assert bswap_checks.check_health("manual_assist", 2000, 9500, 500, 2500) == "sound"
    assert bswap_checks.derive_result("stop") == "fail"
    assert bswap_checks.derive_result("watch") == "pass"
