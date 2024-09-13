"""Tariff coverage report: gaps, overlaps, coverage bp, exit codes.

Everything goes through the CLI entry point. The exceptions are
seeding overlapping or invalid tariff validity, which ``tariff add``
refuses, so those rows are inserted directly -- the import/restore/
direct-edit route the report exists to catch.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from solvara.cli_mutating import MUTATING
from tests.conftest import Runner, january_metering

FROM, TO = "2026-01-01", "2026-02-01"  # 31 whole days, half-open
DAY = 86_400


def coverage(
    run: Runner, *extra: str, start: str = FROM, end: str = TO
) -> tuple[int, dict, str]:  # type: ignore[type-arg]
    status, payload, text = run("tariff", "coverage", "--from", start, "--to", end, *extra)
    report = payload["coverage"] if isinstance(payload, dict) and "coverage" in payload else {}
    return status, report, text


def meter(
    run: Runner,
    code: str = "M-EXP-01",
    kind: str = "export",
    site: str = "SITE-01",
    *extra: str,
) -> None:
    argv = ["meter", "add", code, "--site", site, "--kind", kind]
    if kind == "generation":
        argv += ["--asset", "PV-01"]
    if kind in ("charge", "discharge"):
        argv += ["--asset", "BAT-01"]
    status, payload, _ = run(*argv, *extra)
    assert status == 0, payload


def tariff(
    run: Runner,
    code: str = "T-EXP-01",
    kind: str = "export",
    valid_from: str = "2026-01-01T00:00:00Z",
    valid_to: str | None = None,
    site: str = "SITE-01",
    price: str = "0.10",
) -> None:
    argv = ["tariff", "add", code, "--site", site, "--kind", kind]
    argv += ["--price-usd-per-kwh", price, "--valid-from", valid_from]
    if valid_to is not None:
        argv += ["--valid-to", valid_to]
    status, payload, _ = run(*argv)
    assert status == 0, payload


def second_site(run: Runner, code: str = "SITE-02") -> None:
    status, payload, _ = run(
        "site", "add", code, "--name", "SouthField", "--kind", "wind",
        "--grid-limit-kw", "500",
    )
    assert status == 0, payload


def entry(report: dict, code: str = "M-EXP-01") -> dict:  # type: ignore[type-arg]
    return next(item for item in report["meters"] if item["meter"] == code)


def group(report: dict, site: str = "SITE-01", kind: str = "export") -> dict:  # type: ignore[type-arg]
    return next(
        item for item in report["by_site_kind"]
        if item["site"] == site and item["kind"] == kind
    )


def insert_tariff(
    db_path: Path,
    code: str,
    valid_from: str,
    valid_to: str | None,
    kind: str = "export",
    site: str = "SITE-01",
) -> None:
    """Place a tariff row ``tariff add`` would refuse (overlap/invalid)."""
    with sqlite3.connect(db_path) as conn:
        # Invalid validity also has to bypass the schema CHECK.
        conn.execute("PRAGMA ignore_check_constraints = ON")
        conn.execute(
            "INSERT INTO tariffs(code, site_id, kind, price_micro_cents_per_kwh,"
            " valid_from, valid_to, created_at)"
            " SELECT ?, id, ?, 10000000, ?, ?, '2026-01-01T00:00:00Z'"
            " FROM sites WHERE code = ?",
            (code, kind, valid_from, valid_to, site),
        )


def test_empty_database_is_fully_covered_vacuously(run: Runner) -> None:
    status, report, _ = coverage(run)
    assert status == 0
    assert report["from"] == "2026-01-01T00:00:00Z"
    assert report["to"] == "2026-02-01T00:00:00Z"
    assert report["window_seconds"] == 31 * DAY
    assert report["window_hours"] == 744.0
    assert report["site_filter"] is None
    assert report["kind_filter"] is None
    assert report["include_retired"] is False
    assert report["attention_required"] is False
    assert report["fully_covered"] is True
    assert report["meters"] == []
    assert report["by_site_kind"] == []
    assert report["gaps"] == []
    assert report["overlaps"] == []
    rollup = report["rollup"]
    assert rollup["site_count"] == 0
    assert rollup["meter_count"] == 0
    assert rollup["coverage_bp"] is None
    assert rollup["coverage_percent"] == "n/a"
    assert rollup["worst_meter"] is None
    assert rollup["longest_gap"] is None


def test_site_without_priced_meters_is_named_not_flagged(seeded: Runner) -> None:
    status, report, _ = coverage(seeded)
    assert status == 0
    rollup = report["rollup"]
    assert rollup["site_count"] == 1
    assert rollup["sites_with_priced_meters"] == []
    assert rollup["sites_without_priced_meters"] == ["SITE-01"]
    assert rollup["uncovered_meters"] == []
    assert rollup["uncovered_sites"] == []


def test_meter_without_any_tariff_is_uncovered(seeded: Runner) -> None:
    meter(seeded)
    status, report, _ = coverage(seeded)
    assert status == 1
    assert report["attention_required"] is True
    assert report["fully_covered"] is False
    item = entry(report)
    assert item["site"] == "SITE-01"
    assert item["kind"] == "export"
    assert item["status"] == "active"
    assert item["installed_on"] is None
    assert item["effective_from"] == "2026-01-01T00:00:00Z"
    assert item["demanded_seconds"] == 31 * DAY
    assert item["covered_seconds"] == 0
    assert item["uncovered_seconds"] == 31 * DAY
    assert item["coverage_bp"] == 0
    assert item["fully_covered"] is False
    assert item["uncovered"] is True
    assert item["tariffs"] == []
    assert item["flags"] == ["uncovered", "no_tariff"]
    assert item["gaps"] == [
        {
            "starts_at": "2026-01-01T00:00:00Z",
            "ends_at": "2026-02-01T00:00:00Z",
            "seconds": 31 * DAY,
            "hours": 744.0,
        }
    ]
    rollup = report["rollup"]
    assert rollup["uncovered_meters"] == ["M-EXP-01"]
    assert rollup["uncovered_sites"] == ["SITE-01"]
    assert rollup["coverage_bp"] == 0
    assert rollup["worst_meter"] == "M-EXP-01"
    assert rollup["gap_count"] == 1
    assert rollup["gap_seconds"] == 31 * DAY
    assert report["gaps"][0]["meters"] == ["M-EXP-01"]
    assert group(report)["previous_tariff"] is None
    assert group(report)["next_tariff"] is None


def test_open_ended_tariff_covers_whole_window(seeded: Runner) -> None:
    meter(seeded)
    tariff(seeded)
    status, report, _ = coverage(seeded)
    assert status == 0
    item = entry(report)
    assert item["coverage_bp"] == 10_000
    assert item["fully_covered"] is True
    assert item["flags"] == []
    assert item["tariffs"] == ["T-EXP-01"]
    assert item["gaps"] == []
    rollup = report["rollup"]
    assert rollup["covered_meter_count"] == 1
    assert rollup["coverage_percent"] == "100.00%"
    assert rollup["tariff_count"] == 1
    assert rollup["open_ended_tariff_count"] == 1
    shown = group(report)["tariffs"][0]
    assert shown["code"] == "T-EXP-01"
    assert shown["valid_to"] is None
    assert shown["open_ended"] is True
    assert shown["clipped_from"] == "2026-01-01T00:00:00Z"
    assert shown["clipped_to"] == "2026-02-01T00:00:00Z"
    assert shown["price_micro_cents_per_kwh"] > 0


def test_bounded_tariff_exactly_matching_window(seeded: Runner) -> None:
    meter(seeded)
    tariff(seeded, valid_to="2026-02-01T00:00:00Z")
    status, report, _ = coverage(seeded)
    assert status == 0
    assert entry(report)["coverage_bp"] == 10_000
    assert report["rollup"]["open_ended_tariff_count"] == 0
    assert group(report)["fully_covered"] is True


def test_tariff_spanning_beyond_window_is_clipped(seeded: Runner) -> None:
    meter(seeded)
    tariff(
        seeded,
        valid_from="2025-06-01T00:00:00Z",
        valid_to="2027-06-01T00:00:00Z",
    )
    status, report, _ = coverage(seeded)
    assert status == 0
    shown = group(report)["tariffs"][0]
    assert shown["valid_from"] == "2025-06-01T00:00:00Z"
    assert shown["clipped_from"] == "2026-01-01T00:00:00Z"
    assert shown["clipped_to"] == "2026-02-01T00:00:00Z"
    assert group(report)["previous_tariff"] is None
    assert group(report)["next_tariff"] is None


def test_leading_gap_before_tariff_starts(seeded: Runner) -> None:
    meter(seeded)
    tariff(seeded, valid_from="2026-01-16T00:00:00Z")
    status, report, _ = coverage(seeded)
    assert status == 1
    item = entry(report)
    assert item["uncovered_seconds"] == 15 * DAY
    assert item["covered_seconds"] == 16 * DAY
    assert item["coverage_bp"] == 5161  # 16/31 of the window, half-up
    assert item["flags"] == ["uncovered", "partial_coverage"]
    assert report["gaps"] == [
        {
            "site": "SITE-01",
            "kind": "export",
            "starts_at": "2026-01-01T00:00:00Z",
            "ends_at": "2026-01-16T00:00:00Z",
            "seconds": 15 * DAY,
            "hours": 360.0,
            "meters": ["M-EXP-01"],
        }
    ]
    assert group(report)["coverage_bp"] == 5161


def test_trailing_gap_after_tariff_ends(seeded: Runner) -> None:
    meter(seeded)
    tariff(seeded, valid_to="2026-01-11T00:00:00Z")
    status, report, _ = coverage(seeded)
    assert status == 1
    item = entry(report)
    assert item["covered_seconds"] == 10 * DAY
    assert item["uncovered_seconds"] == 21 * DAY
    assert item["coverage_bp"] == 3226  # 10/31
    assert report["gaps"][0]["starts_at"] == "2026-01-11T00:00:00Z"
    assert report["gaps"][0]["ends_at"] == "2026-02-01T00:00:00Z"
    assert group(report)["next_tariff"] is None


def test_gap_between_two_tariffs(seeded: Runner) -> None:
    meter(seeded)
    tariff(seeded, "T-EXP-01", valid_to="2026-01-11T00:00:00Z")
    tariff(seeded, "T-EXP-02", valid_from="2026-01-21T00:00:00Z", price="0.12")
    status, report, _ = coverage(seeded)
    assert status == 1
    item = entry(report)
    assert item["tariffs"] == ["T-EXP-01", "T-EXP-02"]
    assert item["covered_seconds"] == 21 * DAY
    assert item["coverage_bp"] == 6774  # 21/31
    assert len(report["gaps"]) == 1
    assert report["gaps"][0]["seconds"] == 10 * DAY
    assert group(report)["tariff_count"] == 2


def test_touching_successor_leaves_no_gap(seeded: Runner) -> None:
    meter(seeded)
    tariff(seeded, "T-EXP-01", valid_to="2026-01-16T00:00:00Z")
    tariff(seeded, "T-EXP-02", valid_from="2026-01-16T00:00:00Z", price="0.12")
    status, report, _ = coverage(seeded)
    assert status == 0
    assert report["gaps"] == []
    assert report["overlaps"] == []
    assert entry(report)["coverage_bp"] == 10_000


def test_tariff_entirely_before_window_is_previous(seeded: Runner) -> None:
    meter(seeded)
    tariff(
        seeded,
        valid_from="2025-01-01T00:00:00Z",
        valid_to="2025-12-01T00:00:00Z",
    )
    status, report, _ = coverage(seeded)
    assert status == 1
    assert group(report)["tariff_count"] == 0
    previous = group(report)["previous_tariff"]
    assert previous["code"] == "T-EXP-01"
    assert previous["valid_to"] == "2025-12-01T00:00:00Z"
    assert "clipped_from" not in previous
    assert entry(report)["flags"] == ["uncovered", "no_tariff"]
    assert report["rollup"]["tariffs_without_priced_meters"] == []


def test_tariff_entirely_after_window_is_next(seeded: Runner) -> None:
    meter(seeded)
    tariff(seeded, valid_from="2026-03-01T00:00:00Z")
    status, report, _ = coverage(seeded)
    assert status == 1
    assert group(report)["next_tariff"]["code"] == "T-EXP-01"
    assert group(report)["previous_tariff"] is None
    assert entry(report)["coverage_bp"] == 0


def test_tariff_ending_exactly_at_window_start_does_not_cover(
    seeded: Runner,
) -> None:
    meter(seeded)
    tariff(
        seeded,
        valid_from="2025-12-01T00:00:00Z",
        valid_to="2026-01-01T00:00:00Z",
    )
    status, report, _ = coverage(seeded)
    assert status == 1
    assert group(report)["previous_tariff"]["code"] == "T-EXP-01"
    assert entry(report)["uncovered_seconds"] == 31 * DAY


def test_tariff_starting_exactly_at_window_end_does_not_cover(
    seeded: Runner,
) -> None:
    meter(seeded)
    tariff(seeded, valid_from="2026-02-01T00:00:00Z")
    status, report, _ = coverage(seeded)
    assert status == 1
    assert group(report)["next_tariff"]["code"] == "T-EXP-01"
    assert entry(report)["uncovered_seconds"] == 31 * DAY


def test_nearest_neighbours_among_many(seeded: Runner) -> None:
    meter(seeded)
    tariff(seeded, "T-OLD-01", valid_from="2025-01-01T00:00:00Z",
           valid_to="2025-06-01T00:00:00Z")
    tariff(seeded, "T-OLD-02", valid_from="2025-06-01T00:00:00Z",
           valid_to="2025-12-15T00:00:00Z")
    tariff(seeded, "T-NEW-02", valid_from="2026-06-01T00:00:00Z")
    tariff(seeded, "T-NEW-01", valid_from="2026-03-01T00:00:00Z",
           valid_to="2026-06-01T00:00:00Z")
    status, report, _ = coverage(seeded)
    assert status == 1
    assert group(report)["previous_tariff"]["code"] == "T-OLD-02"
    assert group(report)["next_tariff"]["code"] == "T-NEW-01"


def test_export_covered_import_not(seeded: Runner) -> None:
    meter(seeded, "M-EXP-01", "export")
    meter(seeded, "M-IMP-01", "import")
    tariff(seeded, "T-EXP-01", "export")
    status, report, _ = coverage(seeded)
    assert status == 1
    rollup = report["rollup"]
    assert rollup["meter_count"] == 2
    assert rollup["covered_meter_count"] == 1
    assert rollup["uncovered_meters"] == ["M-IMP-01"]
    assert rollup["coverage_bp"] == 5000
    assert rollup["demanded_meter_seconds"] == 62 * DAY
    assert rollup["covered_meter_seconds"] == 31 * DAY
    assert rollup["site_kind_count"] == 2
    assert group(report, kind="export")["fully_covered"] is True
    assert group(report, kind="import")["coverage_bp"] == 0


def test_import_tariff_does_not_cover_export_meter(seeded: Runner) -> None:
    meter(seeded, "M-EXP-01", "export")
    tariff(seeded, "T-IMP-01", "import", price="0.20")
    status, report, _ = coverage(seeded)
    assert status == 1
    assert entry(report)["flags"] == ["uncovered", "no_tariff"]
    assert report["rollup"]["tariffs_without_priced_meters"] == ["T-IMP-01"]


def test_generation_and_battery_meters_demand_no_tariff(seeded: Runner) -> None:
    meter(seeded, "M-GEN-01", "generation")
    meter(seeded, "M-CHG-01", "charge")
    meter(seeded, "M-DIS-01", "discharge")
    status, report, _ = coverage(seeded)
    assert status == 0
    assert report["meters"] == []
    assert report["rollup"]["sites_without_priced_meters"] == ["SITE-01"]


def test_retired_meter_excluded_by_default(seeded: Runner) -> None:
    meter(seeded)
    assert seeded("meter", "retire", "M-EXP-01")[0] == 0
    status, report, _ = coverage(seeded)
    assert status == 0
    assert report["meters"] == []
    assert report["rollup"]["excluded_retired_meter_count"] == 1
    assert report["rollup"]["sites_without_priced_meters"] == ["SITE-01"]


def test_include_retired_demands_coverage(seeded: Runner) -> None:
    meter(seeded)
    assert seeded("meter", "retire", "M-EXP-01")[0] == 0
    status, report, _ = coverage(seeded, "--include-retired")
    assert status == 1
    assert report["include_retired"] is True
    assert entry(report)["status"] == "retired"
    assert report["rollup"]["excluded_retired_meter_count"] == 0
    assert report["rollup"]["uncovered_meters"] == ["M-EXP-01"]


def test_include_retired_covered(seeded: Runner) -> None:
    meter(seeded)
    tariff(seeded)
    assert seeded("meter", "retire", "M-EXP-01")[0] == 0
    status, report, _ = coverage(seeded, "--include-retired")
    assert status == 0
    assert entry(report)["coverage_bp"] == 10_000


def test_installed_mid_window_clips_demand(seeded: Runner) -> None:
    meter(seeded, "M-EXP-01", "export", "SITE-01", "--installed-on", "2026-01-16")
    tariff(seeded, valid_from="2026-01-16T00:00:00Z")
    status, report, _ = coverage(seeded)
    assert status == 0
    item = entry(report)
    assert item["installed_on"] == "2026-01-16"
    assert item["effective_from"] == "2026-01-16T00:00:00Z"
    assert item["demanded_seconds"] == 16 * DAY
    assert item["coverage_bp"] == 10_000
    # The site/kind window itself is only partly covered, but no meter
    # demanded the leading segment, so the gap names no meters.
    assert group(report)["coverage_bp"] == 5161
    assert report["gaps"][0]["meters"] == []
    assert report["rollup"]["coverage_bp"] == 10_000


def test_installed_before_window_demands_whole_window(seeded: Runner) -> None:
    meter(seeded, "M-EXP-01", "export", "SITE-01", "--installed-on", "2025-06-01")
    status, report, _ = coverage(seeded)
    assert status == 1
    assert entry(report)["effective_from"] == "2026-01-01T00:00:00Z"
    assert entry(report)["demanded_seconds"] == 31 * DAY


def test_installed_on_window_start_demands_whole_window(seeded: Runner) -> None:
    meter(seeded, "M-EXP-01", "export", "SITE-01", "--installed-on", "2026-01-01")
    tariff(seeded)
    status, report, _ = coverage(seeded)
    assert status == 0
    assert entry(report)["demanded_seconds"] == 31 * DAY


def test_installed_after_window_is_excluded_and_counted(seeded: Runner) -> None:
    meter(seeded, "M-EXP-01", "export", "SITE-01", "--installed-on", "2026-03-01")
    status, report, _ = coverage(seeded)
    assert status == 0
    assert report["meters"] == []
    assert report["rollup"]["excluded_not_yet_installed_count"] == 1
    assert report["rollup"]["coverage_bp"] is None


def test_installed_exactly_at_window_end_is_excluded(seeded: Runner) -> None:
    meter(seeded, "M-EXP-01", "export", "SITE-01", "--installed-on", "2026-02-01")
    status, report, _ = coverage(seeded)
    assert status == 0
    assert report["rollup"]["excluded_not_yet_installed_count"] == 1


def test_installed_last_day_demands_one_day(seeded: Runner) -> None:
    meter(seeded, "M-EXP-01", "export", "SITE-01", "--installed-on", "2026-01-31")
    status, report, _ = coverage(seeded)
    assert status == 1
    assert entry(report)["demanded_seconds"] == DAY
    assert entry(report)["uncovered_seconds"] == DAY


def test_site_filter_scopes_report(seeded: Runner) -> None:
    second_site(seeded)
    meter(seeded, "M-EXP-01", "export", "SITE-01")
    meter(seeded, "M-EXP-02", "export", "SITE-02")
    tariff(seeded, "T-EXP-01", "export", site="SITE-01")
    status, report, _ = coverage(seeded, "--site", "SITE-01")
    assert status == 0
    assert report["site_filter"] == "SITE-01"
    assert [item["meter"] for item in report["meters"]] == ["M-EXP-01"]
    assert report["rollup"]["site_count"] == 1
    status, report, _ = coverage(seeded, "--site", "SITE-02")
    assert status == 1
    assert report["rollup"]["uncovered_meters"] == ["M-EXP-02"]
    status, report, _ = coverage(seeded)
    assert status == 1
    assert report["rollup"]["site_count"] == 2
    assert report["rollup"]["coverage_bp"] == 5000
    assert report["rollup"]["uncovered_sites"] == ["SITE-02"]
    assert report["rollup"]["sites_with_priced_meters"] == ["SITE-01", "SITE-02"]


def test_tariff_at_other_site_does_not_cover(seeded: Runner) -> None:
    second_site(seeded)
    meter(seeded, "M-EXP-01", "export", "SITE-01")
    tariff(seeded, "T-EXP-02", "export", site="SITE-02")
    status, report, _ = coverage(seeded)
    assert status == 1
    assert entry(report)["flags"] == ["uncovered", "no_tariff"]
    assert report["rollup"]["tariffs_without_priced_meters"] == ["T-EXP-02"]
    assert report["rollup"]["sites_without_priced_meters"] == ["SITE-02"]


def test_unknown_site_filter_is_not_found(seeded: Runner) -> None:
    status, payload, _ = seeded(
        "tariff", "coverage", "--from", FROM, "--to", TO, "--site", "SITE-99"
    )
    assert status == 1
    assert payload["error"] == "site_not_found"  # type: ignore[index]


def test_kind_filter_scopes_meters_and_tariffs(seeded: Runner) -> None:
    meter(seeded, "M-EXP-01", "export")
    meter(seeded, "M-IMP-01", "import")
    tariff(seeded, "T-EXP-01", "export")
    status, report, _ = coverage(seeded, "--kind", "export")
    assert status == 0
    assert report["kind_filter"] == "export"
    assert [item["meter"] for item in report["meters"]] == ["M-EXP-01"]
    status, report, _ = coverage(seeded, "--kind", "import")
    assert status == 1
    assert report["rollup"]["uncovered_meters"] == ["M-IMP-01"]
    assert report["rollup"]["tariffs_without_priced_meters"] == []


def test_kind_filter_rejects_unknown_kind(seeded: Runner) -> None:
    with pytest.raises(SystemExit) as excinfo:
        seeded("tariff", "coverage", "--from", FROM, "--to", TO, "--kind", "generation")
    assert excinfo.value.code == 2


def test_combined_filters(seeded: Runner) -> None:
    second_site(seeded)
    meter(seeded, "M-EXP-01", "export", "SITE-01")
    meter(seeded, "M-IMP-01", "import", "SITE-01")
    meter(seeded, "M-EXP-02", "export", "SITE-02")
    assert seeded("meter", "retire", "M-EXP-01")[0] == 0
    tariff(seeded, "T-IMP-01", "import", price="0.20")
    status, report, _ = coverage(
        seeded, "--site", "SITE-01", "--kind", "export", "--include-retired"
    )
    assert status == 1
    assert [item["meter"] for item in report["meters"]] == ["M-EXP-01"]
    assert report["rollup"]["tariffs_without_priced_meters"] == []


def test_multiple_meters_share_one_gap(seeded: Runner) -> None:
    meter(seeded, "M-EXP-02", "export")
    meter(seeded, "M-EXP-01", "export")
    status, report, _ = coverage(seeded)
    assert status == 1
    assert [item["meter"] for item in report["meters"]] == ["M-EXP-01", "M-EXP-02"]
    assert report["gaps"][0]["meters"] == ["M-EXP-01", "M-EXP-02"]
    rollup = report["rollup"]
    assert rollup["demanded_meter_seconds"] == 62 * DAY
    assert rollup["uncovered_meter_seconds"] == 62 * DAY
    assert rollup["gap_seconds"] == 31 * DAY  # site/kind seconds, not meter-seconds
    assert group(report)["meters"] == ["M-EXP-01", "M-EXP-02"]
    assert group(report)["uncovered_meters"] == ["M-EXP-01", "M-EXP-02"]


def test_gap_affected_meters_respect_install_dates(seeded: Runner) -> None:
    meter(seeded, "M-EXP-01", "export")
    meter(seeded, "M-EXP-02", "export", "SITE-01", "--installed-on", "2026-01-21")
    tariff(
        seeded,
        valid_from="2026-01-11T00:00:00Z",
        valid_to="2026-01-21T00:00:00Z",
    )
    status, report, _ = coverage(seeded)
    assert status == 1
    assert [gap["meters"] for gap in report["gaps"]] == [
        ["M-EXP-01"],
        ["M-EXP-01", "M-EXP-02"],
    ]
    first, second = entry(report, "M-EXP-01"), entry(report, "M-EXP-02")
    assert first["covered_seconds"] == 10 * DAY
    assert len(first["gaps"]) == 2
    assert second["demanded_seconds"] == 11 * DAY
    assert second["uncovered_seconds"] == 11 * DAY
    assert second["coverage_bp"] == 0
    assert second["flags"] == ["uncovered", "no_tariff"]


def test_overlap_is_reported_and_fails_even_when_covered(
    seeded: Runner, db_path: Path
) -> None:
    meter(seeded)
    tariff(seeded, "T-EXP-01")
    insert_tariff(db_path, "T-EXP-02", "2026-01-11T00:00:00Z", "2026-01-21T00:00:00Z")
    status, report, _ = coverage(seeded)
    assert status == 1
    assert report["attention_required"] is True
    assert report["fully_covered"] is False
    item = entry(report)
    assert item["fully_covered"] is True
    assert item["coverage_bp"] == 10_000
    assert item["flags"] == ["overlap"]
    assert item["tariffs"] == ["T-EXP-01", "T-EXP-02"]
    assert report["overlaps"] == [
        {
            "site": "SITE-01",
            "kind": "export",
            "starts_at": "2026-01-11T00:00:00Z",
            "ends_at": "2026-01-21T00:00:00Z",
            "seconds": 10 * DAY,
            "hours": 240.0,
            "tariffs": ["T-EXP-01", "T-EXP-02"],
        }
    ]
    rollup = report["rollup"]
    assert rollup["overlap_count"] == 1
    assert rollup["overlap_seconds"] == 10 * DAY
    assert rollup["overlapping_tariffs"] == ["T-EXP-01", "T-EXP-02"]
    assert rollup["uncovered_meters"] == []
    assert group(report)["fully_covered"] is False
    assert group(report)["overlaps"][0]["tariffs"] == ["T-EXP-01", "T-EXP-02"]


def test_overlap_segments_split_when_code_set_changes(
    seeded: Runner, db_path: Path
) -> None:
    meter(seeded)
    tariff(seeded, "T-EXP-01")
    insert_tariff(db_path, "T-EXP-02", "2026-01-06T00:00:00Z", "2026-01-16T00:00:00Z")
    insert_tariff(db_path, "T-EXP-03", "2026-01-11T00:00:00Z", "2026-01-21T00:00:00Z")
    status, report, _ = coverage(seeded)
    assert status == 1
    assert [
        (o["starts_at"], o["ends_at"], o["tariffs"]) for o in report["overlaps"]
    ] == [
        ("2026-01-06T00:00:00Z", "2026-01-11T00:00:00Z", ["T-EXP-01", "T-EXP-02"]),
        (
            "2026-01-11T00:00:00Z",
            "2026-01-16T00:00:00Z",
            ["T-EXP-01", "T-EXP-02", "T-EXP-03"],
        ),
        ("2026-01-16T00:00:00Z", "2026-01-21T00:00:00Z", ["T-EXP-01", "T-EXP-03"]),
    ]
    assert report["rollup"]["overlap_seconds"] == 15 * DAY


def test_overlap_clipped_at_window_bounds(seeded: Runner, db_path: Path) -> None:
    meter(seeded)
    tariff(seeded, "T-EXP-01", valid_from="2025-01-01T00:00:00Z")
    insert_tariff(db_path, "T-EXP-02", "2025-06-01T00:00:00Z", "2027-01-01T00:00:00Z")
    status, report, _ = coverage(seeded)
    assert status == 1
    assert len(report["overlaps"]) == 1
    assert report["overlaps"][0]["starts_at"] == "2026-01-01T00:00:00Z"
    assert report["overlaps"][0]["ends_at"] == "2026-02-01T00:00:00Z"
    assert report["overlaps"][0]["seconds"] == 31 * DAY


def test_overlap_outside_window_is_not_reported(
    seeded: Runner, db_path: Path
) -> None:
    meter(seeded)
    tariff(seeded, "T-EXP-01", valid_from="2025-01-01T00:00:00Z",
           valid_to="2026-01-01T00:00:00Z")
    insert_tariff(db_path, "T-EXP-02", "2025-06-01T00:00:00Z", "2026-01-01T00:00:00Z")
    tariff(seeded, "T-EXP-03", valid_from="2026-01-01T00:00:00Z", price="0.12")
    status, report, _ = coverage(seeded)
    assert status == 0
    assert report["overlaps"] == []
    assert entry(report)["tariffs"] == ["T-EXP-03"]


def test_overlap_and_gap_together(seeded: Runner, db_path: Path) -> None:
    meter(seeded)
    tariff(seeded, "T-EXP-01", valid_to="2026-01-21T00:00:00Z")
    insert_tariff(db_path, "T-EXP-02", "2026-01-11T00:00:00Z", "2026-01-21T00:00:00Z")
    status, report, _ = coverage(seeded)
    assert status == 1
    item = entry(report)
    assert item["flags"] == ["uncovered", "partial_coverage", "overlap"]
    assert item["uncovered_seconds"] == 11 * DAY
    assert len(report["gaps"]) == 1
    assert len(report["overlaps"]) == 1


def test_invalid_tariff_covers_nothing(seeded: Runner, db_path: Path) -> None:
    meter(seeded)
    insert_tariff(db_path, "T-BAD-01", "2026-01-21T00:00:00Z", "2026-01-11T00:00:00Z")
    status, report, _ = coverage(seeded)
    assert status == 1
    assert report["rollup"]["invalid_tariffs"] == ["T-BAD-01"]
    assert group(report)["tariff_count"] == 0
    assert entry(report)["flags"] == ["uncovered", "no_tariff"]


def test_zero_length_tariff_is_invalid(seeded: Runner, db_path: Path) -> None:
    meter(seeded)
    tariff(seeded, "T-EXP-01")
    insert_tariff(db_path, "T-BAD-01", "2026-01-11T00:00:00Z", "2026-01-11T00:00:00Z")
    status, report, _ = coverage(seeded)
    assert status == 0
    assert report["rollup"]["invalid_tariffs"] == ["T-BAD-01"]
    assert entry(report)["coverage_bp"] == 10_000


def test_orphan_tariff_without_priced_meter(seeded: Runner) -> None:
    meter(seeded, "M-EXP-01", "export")
    tariff(seeded, "T-EXP-01", "export")
    tariff(seeded, "T-IMP-01", "import", price="0.20")
    status, report, _ = coverage(seeded)
    assert status == 0
    assert report["rollup"]["tariffs_without_priced_meters"] == ["T-IMP-01"]
    assert report["rollup"]["tariff_count"] == 1


def test_retired_only_meter_makes_tariff_orphan_until_included(
    seeded: Runner,
) -> None:
    meter(seeded)
    tariff(seeded)
    assert seeded("meter", "retire", "M-EXP-01")[0] == 0
    status, report, _ = coverage(seeded)
    assert status == 0
    assert report["rollup"]["tariffs_without_priced_meters"] == ["T-EXP-01"]
    status, report, _ = coverage(seeded, "--include-retired")
    assert status == 0
    assert report["rollup"]["tariffs_without_priced_meters"] == []


def test_timestamp_bounds_partial_day(seeded: Runner) -> None:
    meter(seeded)
    tariff(seeded, valid_from="2026-01-02T00:00:00Z")
    status, report, _ = coverage(
        seeded, start="2026-01-01T12:00:00Z", end="2026-01-02T12:00:00Z"
    )
    assert status == 1
    assert report["window_seconds"] == DAY
    assert entry(report)["uncovered_seconds"] == 12 * 3600
    assert entry(report)["coverage_bp"] == 5000
    assert report["gaps"][0]["hours"] == 12.0


def test_offset_bounds_convert_to_utc(seeded: Runner) -> None:
    meter(seeded)
    tariff(seeded, valid_from="2026-01-01T02:00:00Z")
    status, report, _ = coverage(
        seeded, start="2026-01-01T02:00:00+02:00", end="2026-01-02T02:00:00+02:00"
    )
    assert status == 1
    assert report["from"] == "2026-01-01T00:00:00Z"
    assert report["to"] == "2026-01-02T00:00:00Z"
    assert entry(report)["uncovered_seconds"] == 2 * 3600


def test_one_second_gap_still_fails(seeded: Runner) -> None:
    meter(seeded)
    tariff(seeded, "T-EXP-01", valid_to="2026-01-15T00:00:00Z")
    tariff(seeded, "T-EXP-02", valid_from="2026-01-15T00:00:01Z", price="0.12")
    status, report, _ = coverage(seeded)
    assert status == 1
    assert entry(report)["uncovered_seconds"] == 1
    # 1s in 31 days rounds to 10000 bp, but the meter is still uncovered.
    assert entry(report)["coverage_bp"] == 10_000
    assert entry(report)["uncovered"] is True
    assert report["gaps"][0]["seconds"] == 1


def test_coverage_bp_rounding(seeded: Runner) -> None:
    meter(seeded)
    tariff(seeded, valid_from="2026-01-02T00:00:00Z", valid_to="2026-01-03T00:00:00Z")
    status, report, _ = coverage(seeded, start="2026-01-01", end="2026-01-04")
    assert status == 1
    assert entry(report)["coverage_bp"] == 3333  # one of three days
    tariff(seeded, "T-EXP-02", valid_from="2026-01-03T00:00:00Z",
           valid_to="2026-01-04T00:00:00Z", price="0.12")
    status, report, _ = coverage(seeded, start="2026-01-01", end="2026-01-04")
    assert entry(report)["coverage_bp"] == 6667  # two of three days


def test_leap_february_and_year_boundary(seeded: Runner) -> None:
    meter(seeded)
    tariff(seeded, valid_from="2024-02-01T00:00:00Z", valid_to="2024-03-01T00:00:00Z")
    status, report, _ = coverage(seeded, start="2024-02-01", end="2024-03-01")
    assert status == 0
    assert report["window_seconds"] == 29 * DAY
    status, report, _ = coverage(seeded, start="2025-12-15", end="2026-01-15")
    assert status == 1
    assert report["window_seconds"] == 31 * DAY
    assert entry(report)["uncovered_seconds"] == 31 * DAY


def test_longest_gap_and_gap_totals(seeded: Runner) -> None:
    meter(seeded)
    tariff(seeded, "T-EXP-01", valid_from="2026-01-06T00:00:00Z",
           valid_to="2026-01-11T00:00:00Z")
    tariff(seeded, "T-EXP-02", valid_from="2026-01-21T00:00:00Z", price="0.12")
    status, report, _ = coverage(seeded)
    assert status == 1
    rollup = report["rollup"]
    assert rollup["gap_count"] == 2
    assert rollup["gap_seconds"] == 15 * DAY
    assert rollup["longest_gap"]["starts_at"] == "2026-01-11T00:00:00Z"
    assert rollup["longest_gap"]["seconds"] == 10 * DAY
    assert rollup["longest_gap"]["meters"] == ["M-EXP-01"]


def test_worst_meter_is_lowest_coverage_then_code(seeded: Runner) -> None:
    second_site(seeded)
    meter(seeded, "M-EXP-02", "export", "SITE-02")
    meter(seeded, "M-EXP-01", "export", "SITE-01")
    meter(seeded, "M-IMP-01", "import", "SITE-01")
    tariff(seeded, "T-EXP-01", "export", site="SITE-01",
           valid_from="2026-01-16T00:00:00Z")
    status, report, _ = coverage(seeded)
    assert status == 1
    # M-EXP-02 and M-IMP-01 are both at 0 bp; the lower code wins.
    assert report["rollup"]["worst_meter"] == "M-EXP-02"
    assert report["rollup"]["uncovered_meter_count"] == 3


def test_decommissioned_site_meters_still_reported(seeded: Runner) -> None:
    second_site(seeded)
    meter(seeded, "M-EXP-01", "export", "SITE-02")
    assert seeded("site", "status", "SITE-02", "decommissioned")[0] == 0
    status, report, _ = coverage(seeded)
    assert status == 1
    assert group(report, site="SITE-02")["site_status"] == "decommissioned"
    assert report["rollup"]["uncovered_meters"] == ["M-EXP-01"]


def test_january_metering_fixture_is_covered(seeded: Runner) -> None:
    january_metering(seeded)
    status, report, _ = coverage(seeded)
    assert status == 0
    assert report["rollup"]["meter_count"] == 2
    assert report["rollup"]["coverage_bp"] == 10_000
    # The month before the tariffs start is uncovered: a settlement
    # there would refuse with tariff_missing.
    status, report, _ = coverage(seeded, start="2025-12-01", end="2026-01-01")
    assert status == 1
    assert report["rollup"]["uncovered_meters"] == ["M-EXP-01", "M-IMP-01"]
    assert group(report, kind="export")["next_tariff"]["code"] == "T-EXP-01"
    assert group(report, kind="import")["next_tariff"]["code"] == "T-IMP-01"


@pytest.mark.parametrize(
    ("start", "end", "error"),
    [
        ("2026-02-01", "2026-01-01", "bad_period"),
        ("2026-01-01", "2026-01-01", "bad_period"),
        ("2026-13-01", "2026-02-01", "bad_date"),
        ("2026-01-01", "2026-02-30", "bad_date"),
        ("not-a-date", "2026-02-01", "bad_timestamp"),
        ("2026-01-01T00:00:00", "2026-02-01", "naive_timestamp"),
        ("2026-01-01", "2026-02-01T00:00:00", "naive_timestamp"),
    ],
)
def test_bad_windows_are_validation_errors(
    seeded: Runner, start: str, end: str, error: str
) -> None:
    status, payload, _ = seeded("tariff", "coverage", "--from", start, "--to", end)
    assert status == 2
    assert payload["error"] == error  # type: ignore[index]


def test_missing_window_flags_are_argparse_errors(seeded: Runner) -> None:
    with pytest.raises(SystemExit) as excinfo:
        seeded("tariff", "coverage", "--from", FROM)
    assert excinfo.value.code == 2
    with pytest.raises(SystemExit) as excinfo:
        seeded("tariff", "coverage")
    assert excinfo.value.code == 2


def test_bad_site_code_is_validation_error(seeded: Runner) -> None:
    status, payload, _ = seeded(
        "tariff", "coverage", "--from", FROM, "--to", TO, "--site", "site 01"
    )
    assert status == 2
    assert payload["error"] == "bad_code"  # type: ignore[index]


def test_text_output_covered(seeded: Runner) -> None:
    meter(seeded)
    tariff(seeded)
    status, _, text = seeded(
        "tariff", "coverage", "--from", FROM, "--to", TO, as_json=False
    )
    assert status == 0
    assert "tariff coverage 2026-01-01T00:00:00Z..2026-02-01T00:00:00Z" in text
    assert "1/1 meters fully covered" in text
    assert "100.00%" in text
    assert "M-EXP-01" in text
    assert "ATTENTION" not in text
    assert "uncovered meters:" not in text


def test_text_output_uncovered(seeded: Runner) -> None:
    meter(seeded)
    tariff(seeded, valid_from="2026-01-16T00:00:00Z")
    status, _, text = seeded(
        "tariff", "coverage", "--from", FROM, "--to", TO, as_json=False
    )
    assert status == 1
    assert "0/1 meters fully covered" in text
    assert "ATTENTION REQUIRED" in text
    assert (
        "gap SITE-01 export 2026-01-01T00:00:00Z..2026-01-16T00:00:00Z"
        " (360.0h) meters M-EXP-01" in text
    )
    assert "uncovered meters: M-EXP-01" in text


def test_text_output_overlap_and_orphans(seeded: Runner, db_path: Path) -> None:
    second_site(seeded)
    meter(seeded)
    tariff(seeded, "T-EXP-01", "export")
    tariff(seeded, "T-IMP-01", "import", price="0.20")
    insert_tariff(db_path, "T-EXP-02", "2026-01-11T00:00:00Z", "2026-01-21T00:00:00Z")
    insert_tariff(db_path, "T-BAD-01", "2026-01-21T00:00:00Z", "2026-01-11T00:00:00Z",
                  kind="import")
    status, _, text = seeded(
        "tariff", "coverage", "--from", FROM, "--to", TO, as_json=False
    )
    assert status == 1
    assert (
        "overlap SITE-01 export 2026-01-11T00:00:00Z..2026-01-21T00:00:00Z"
        " (240.0h) tariffs T-EXP-01, T-EXP-02" in text
    )
    assert "sites without priced meters: SITE-02" in text
    assert "tariffs without priced meters: T-IMP-01" in text
    assert "invalid tariffs: T-BAD-01" in text


def test_report_is_read_only(seeded: Runner) -> None:
    meter(seeded)
    tariff(seeded, valid_from="2026-01-16T00:00:00Z")
    assert "tariff coverage" not in MUTATING
    first = coverage(seeded)
    second = coverage(seeded)
    assert first[0] == second[0] == 1
    assert first[1] == second[1]
    status, payload, _ = seeded("tariff", "list", "--site", "SITE-01")
    assert status == 0
    assert payload["count"] == 1  # type: ignore[index]


def test_any_actor_can_read(seeded: Runner) -> None:
    meter(seeded)
    tariff(seeded)
    status, payload, _ = seeded(
        "tariff", "coverage", "--from", FROM, "--to", TO, actor="auditor.readonly"
    )
    assert status == 0
    assert payload["coverage"]["rollup"]["coverage_bp"] == 10_000  # type: ignore[index]


def test_payload_shape(seeded: Runner) -> None:
    meter(seeded)
    tariff(seeded)
    _, report, _ = coverage(seeded)
    assert set(report) == {
        "from",
        "to",
        "window_seconds",
        "window_hours",
        "site_filter",
        "kind_filter",
        "include_retired",
        "attention_required",
        "fully_covered",
        "rollup",
        "by_site_kind",
        "meters",
        "gaps",
        "overlaps",
    }
    assert set(entry(report)) == {
        "meter",
        "site",
        "kind",
        "status",
        "installed_on",
        "effective_from",
        "demanded_seconds",
        "covered_seconds",
        "uncovered_seconds",
        "coverage_bp",
        "fully_covered",
        "uncovered",
        "tariffs",
        "gaps",
        "flags",
    }
    assert set(group(report)) == {
        "site",
        "site_status",
        "kind",
        "meters",
        "meter_count",
        "uncovered_meters",
        "covered_meter_count",
        "covered_seconds",
        "uncovered_seconds",
        "coverage_bp",
        "fully_covered",
        "tariffs",
        "tariff_count",
        "gaps",
        "overlaps",
        "previous_tariff",
        "next_tariff",
    }


def test_meters_sorted_by_site_kind_code(seeded: Runner) -> None:
    second_site(seeded)
    meter(seeded, "M-IMP-02", "import", "SITE-02")
    meter(seeded, "M-EXP-02", "export", "SITE-02")
    meter(seeded, "M-IMP-01", "import", "SITE-01")
    meter(seeded, "M-EXP-01", "export", "SITE-01")
    _, report, _ = coverage(seeded)
    assert [(item["site"], item["kind"], item["meter"]) for item in report["meters"]] == [
        ("SITE-01", "export", "M-EXP-01"),
        ("SITE-01", "import", "M-IMP-01"),
        ("SITE-02", "export", "M-EXP-02"),
        ("SITE-02", "import", "M-IMP-02"),
    ]
    assert [(item["site"], item["kind"]) for item in report["by_site_kind"]] == [
        ("SITE-01", "export"),
        ("SITE-01", "import"),
        ("SITE-02", "export"),
        ("SITE-02", "import"),
    ]


def test_rollup_weights_by_demanded_meter_time(seeded: Runner) -> None:
    # One meter demands the whole month uncovered; another, installed
    # on the last day, demands one covered day. Meter-time weighting
    # gives 1/32, not the 50% a per-meter average would claim.
    meter(seeded, "M-EXP-01", "export")
    meter(seeded, "M-IMP-01", "import", "SITE-01", "--installed-on", "2026-01-31")
    tariff(seeded, "T-IMP-01", "import", valid_from="2026-01-31T00:00:00Z",
           price="0.20")
    status, report, _ = coverage(seeded)
    assert status == 1
    rollup = report["rollup"]
    assert rollup["demanded_meter_seconds"] == 32 * DAY
    assert rollup["covered_meter_seconds"] == DAY
    assert rollup["coverage_bp"] == 313  # 1/32, half-up
    assert entry(report, "M-IMP-01")["coverage_bp"] == 10_000


def test_docs_describe_coverage() -> None:
    docs = Path("docs/commands.md").read_text(encoding="utf-8")
    assert "`tariff coverage --from DATE --to DATE [--site SITE]" in docs
    assert "[--kind export|import] [--include-retired]" in docs
