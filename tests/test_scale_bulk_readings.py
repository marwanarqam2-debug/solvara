"""Scale behaviour of bulk meter-reading import and energy windows.

The register tests prove one reading at a time; these suites prove
the high-volume feed path: hundreds of hourly readings landing in
one bulk file, exact energy conservation over the whole window,
re-import refusing every duplicate without writing, and rows that
arrive out of chronological order still chaining into one counter
history. Timing bounds are deliberately generous (an order of
magnitude over local runs) so they catch pathological regressions
without flaking on a loaded CI machine.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tests.conftest import Runner, add_generation_meter, ok

BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)
HOURS = 300
STEP_KWH = 10


def stamp(hours: int) -> str:
    return (BASE + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


def readings_csv(path: Path, meter: str, hours: range, start_kwh: int = 0) -> Path:
    lines = ["meter,at,cumulative_kwh,quality"]
    for hour in hours:
        lines.append(f"{meter},{stamp(hour)},{start_kwh + hour * STEP_KWH},actual")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def import_readings(run: Runner, path: Path) -> tuple[int, dict, float]:  # type: ignore[type-arg]
    started = time.perf_counter()
    status, payload, _ = run("bulk-import", "readings", str(path))
    elapsed = time.perf_counter() - started
    return status, payload["bulk_import"], elapsed  # type: ignore[index,return-value]


def test_bulk_hourly_readings_import_and_conserve_energy(
    seeded: Runner, tmp_path: Path
) -> None:
    add_generation_meter(seeded)
    path = readings_csv(tmp_path / "hourly.csv", "M-GEN-01", range(HOURS))
    status, result, elapsed = import_readings(seeded, path)
    assert status == 0
    assert result["rows"] == HOURS
    assert result["imported"] == HOURS and result["failed"] == 0
    assert result["partial"] is False
    # Locally this lands in about a second; the bound only exists to
    # catch a blow-up in the per-row neighbour checks.
    assert elapsed < 30.0

    status, payload, _ = seeded(
        "energy",
        "--site",
        "SITE-01",
        "--kind",
        "generation",
        "--from",
        stamp(0),
        "--to",
        stamp(HOURS),
    )
    assert status == 0
    energy = payload["energy"]  # type: ignore[index]
    # Every hourly step is conserved: 399 intervals of 10 kWh each.
    assert energy["intervals"] == HOURS - 1
    assert energy["energy_wh"] == (HOURS - 1) * STEP_KWH * 1000
    assert energy["partial"] is False

    listed = ok(seeded, "reading list M-GEN-01")
    assert listed["count"] == HOURS
    deltas = [row["delta_wh"] for row in listed["readings"][1:]]
    assert deltas == [STEP_KWH * 1000] * (HOURS - 1)
    assert sum(deltas) == energy["energy_wh"]


def test_bulk_reimport_refuses_every_duplicate(seeded: Runner, tmp_path: Path) -> None:
    add_generation_meter(seeded)
    path = readings_csv(tmp_path / "hourly.csv", "M-GEN-01", range(120))
    status, result, _ = import_readings(seeded, path)
    assert status == 0 and result["imported"] == 120
    counts_before = ok(seeded, "status")["counts"]

    status, result, elapsed = import_readings(seeded, path)
    assert status == 1  # partial: every row failed, nothing imported
    assert result["imported"] == 0 and result["failed"] == 120
    assert result["partial"] is True
    assert {failure["error"] for failure in result["failures"]} == {"duplicate_reading"}
    assert [failure["line"] for failure in result["failures"]] == list(range(2, 122))
    assert elapsed < 30.0
    # A refused re-import writes no readings; only its own audit row.
    counts_after = ok(seeded, "status")["counts"]
    assert counts_after["readings"] == counts_before["readings"] == 120
    assert counts_after["audit_log"] == counts_before["audit_log"] + 1


def test_bulk_readings_out_of_order_still_chain(seeded: Runner, tmp_path: Path) -> None:
    add_generation_meter(seeded)
    # Reverse chronological order: each row lands before every
    # neighbour already stored, so the following-counter guard is
    # what keeps the history honest.
    path = readings_csv(
        tmp_path / "reversed.csv", "M-GEN-01", range(149, -1, -1), start_kwh=500
    )
    status, result, elapsed = import_readings(seeded, path)
    assert status == 0 and result["imported"] == 150 and result["failed"] == 0
    assert elapsed < 30.0
    listed = ok(seeded, "reading list M-GEN-01")
    assert listed["count"] == 150
    stamps = [row["at"] for row in listed["readings"]]
    assert stamps == sorted(stamps)
    assert listed["readings"][0]["cumulative_wh"] == 500_000
    assert listed["readings"][-1]["cumulative_wh"] == (500 + 149 * STEP_KWH) * 1000
    status, payload, _ = seeded(
        "energy",
        "--site",
        "SITE-01",
        "--kind",
        "generation",
        "--from",
        stamp(0),
        "--to",
        stamp(150),
    )
    assert status == 0
    assert payload["energy"]["energy_wh"] == 149 * STEP_KWH * 1000  # type: ignore[index]


def test_bulk_reading_window_slices_at_scale(seeded: Runner, tmp_path: Path) -> None:
    add_generation_meter(seeded)
    path = readings_csv(tmp_path / "hourly.csv", "M-GEN-01", range(HOURS))
    status, _, _ = import_readings(seeded, path)
    assert status == 0
    # Half-open slices: [since, until) holds exactly its hours, and
    # the first row of a slice still carries its delta from the
    # reading before the slice, so slices sum to the whole.
    middle = ok(
        seeded, f"reading list M-GEN-01 --since {stamp(100)} --until {stamp(200)}"
    )
    assert middle["count"] == 100
    assert middle["readings"][0]["at"] == stamp(100)
    assert middle["readings"][-1]["at"] == stamp(199)
    assert sum(row["delta_wh"] for row in middle["readings"]) == 100 * STEP_KWH * 1000
    tail = ok(seeded, f"reading list M-GEN-01 --since {stamp(HOURS - 1)}")
    assert tail["count"] == 1
    empty = ok(seeded, f"reading list M-GEN-01 --until {stamp(0)}")
    assert empty["count"] == 0
