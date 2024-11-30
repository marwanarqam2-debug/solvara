"""Availability loss attribution: overlap-safe lost Wh by cause.

Everything goes through the CLI entry point. The seeded site runs
750 kW installed (500 kW solar array PV-01 + 250 kW battery BAT-01),
so one whole day of potential is 18,000,000 Wh and one hour down on
PV-01 loses 500,000 Wh. Scenario tables reuse one database on
separate days (or sites) so each row is isolated by its window
without paying the seeded fixture per row; the exceptions are
snapshot asset statuses and resolved-fault timestamps, which the CLI
cannot set historically, so those rows are updated directly -- the
import/restore route the report must read honestly.
"""

from __future__ import annotations

import sqlite3
from fractions import Fraction
from pathlib import Path
from random import Random

import pytest

from solvara.cli_mutating import MUTATING
from tests.conftest import Runner

CATEGORIES = ("fault", "unplanned_outage", "maintenance", "curtailment", "planned_outage")
DAY_POTENTIAL_WH = 18_000_000


def day(day_of_month: int, month: int = 6) -> str:
    return f"2026-{month:02d}-{day_of_month:02d}"


def ts(day_of_month: int, hour: int = 0, minute: int = 0, second: int = 0, month: int = 6) -> str:
    return f"{day(day_of_month, month)}T{hour:02d}:{minute:02d}:{second:02d}Z"


def loss(
    run: Runner,
    *extra: str,
    start: str = "2026-06-01",
    end: str = "2026-06-02",
    as_json: bool = True,
) -> tuple[int, dict, str]:  # type: ignore[type-arg]
    status, payload, text = run(
        "availability", "loss", "--from", start, "--to", end, *extra, as_json=as_json
    )
    report = payload["availability_loss"] if isinstance(payload, dict) else {}
    return status, report if isinstance(report, dict) else {}, text


def outage(
    run: Runner,
    code: str,
    *,
    asset: str = "PV-01",
    starts: str = "2026-06-01T10:00:00Z",
    ends: str | None = "2026-06-01T12:00:00Z",
    cause: str = "fault",
    planned: bool = False,
) -> None:
    argv = ["outage", "add", code, "--asset", asset, "--starts-at", starts, "--cause", cause]
    if ends is not None:
        argv += ["--ends-at", ends]
    if planned:
        argv.append("--planned")
    status, payload, _ = run(*argv)
    assert status == 0, (code, payload)


def curtail(
    run: Runner,
    code: str = "CUR-01",
    *,
    site: str = "SITE-01",
    starts: str = "2026-06-01T10:00:00Z",
    ends: str = "2026-06-01T12:00:00Z",
    limit_kw: str = "250",
    cancel: bool = False,
) -> None:
    status, payload, _ = run(
        "curtailment",
        "add",
        code,
        "--site",
        site,
        "--starts-at",
        starts,
        "--ends-at",
        ends,
        "--limit-kw",
        limit_kw,
    )
    assert status == 0, (code, payload)
    if cancel:
        status, payload, _ = run("curtailment", "cancel", code)
        assert status == 0, (code, payload)


def add_site(
    run: Runner,
    code: str,
    *,
    kind: str = "wind",
    grid_limit_kw: str = "1000",
) -> None:
    assert (
        run("site", "add", code, "--name", code, "--kind", kind, "--grid-limit-kw", grid_limit_kw)[
            0
        ]
        == 0
    )
    # A site cannot go operating before it has an operating asset;
    # the report reads the installed base whatever the site status,
    # so commissioning is enough here.
    assert run("site", "status", code, "commissioning")[0] == 0


def add_asset(
    run: Runner,
    code: str,
    *,
    site: str = "SITE-01",
    kind: str = "solar_array",
    rated_kw: str = "100",
    status: str = "operating",
) -> None:
    argv = [
        "asset",
        "add",
        code,
        "--site",
        site,
        "--kind",
        kind,
        "--name",
        code,
        "--rated-kw",
        rated_kw,
    ]
    if kind == "battery":
        argv += ["--capacity-kwh", "1000"]
    assert run(*argv)[0] == 0, code
    if status == "planned":
        return
    assert run("asset", "status", code, "installed")[0] == 0, code
    if status != "installed":
        assert run("asset", "status", code, status)[0] == 0, (code, status)


def by_cause(report: dict, cause: str) -> dict:  # type: ignore[type-arg]
    return next(row for row in report["by_cause"] if row["cause"] == cause)


def by_site(report: dict, code: str = "SITE-01") -> dict:  # type: ignore[type-arg]
    return next(row for row in report["by_site"] if row["site"] == code)


def by_kind(report: dict, kind: str) -> dict:  # type: ignore[type-arg]
    return next(row for row in report["by_kind"] if row["kind"] == kind)


def by_site_kind(report: dict, site: str, kind: str) -> dict:  # type: ignore[type-arg]
    return next(
        row for row in report["by_site_kind"] if row["site"] == site and row["kind"] == kind
    )


def event(report: dict, code: str) -> dict:  # type: ignore[type-arg]
    return next(row for row in report["top_events"] if row["code"] == code)


def causes_wh(report: dict) -> dict[str, int]:  # type: ignore[type-arg]
    return {row["cause"]: row["lost_wh"] for row in report["by_cause"]}


def set_asset_status(db_path: Path, code: str, status: str) -> None:
    """Snapshot status the lifecycle CLI cannot reach from operating."""
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE assets SET status = ? WHERE code = ?", (status, code))


# ---------------------------------------------------------------- shape


def test_empty_seeded_site_reports_zero_loss(seeded: Runner) -> None:
    status, report, _ = loss(seeded)
    assert status == 0
    assert report["from"] == "2026-06-01T00:00:00Z"
    assert report["to"] == "2026-06-02T00:00:00Z"
    assert report["site"] is None
    assert report["window_seconds"] == 86_400
    assert report["estimate"] is True
    assert report["max_loss_bp"] is None
    assert report["attention_required"] is False
    assert report["sites_over_max_loss"] == []
    rollup = report["rollup"]
    assert rollup["site_count"] == 1
    assert rollup["assets"] == 2
    assert rollup["rated_w"] == 750_000
    assert rollup["potential_wh"] == DAY_POTENTIAL_WH
    assert rollup["potential_kwh"] == "18000.000"
    assert rollup["lost_wh"] == 0
    assert rollup["available_wh"] == DAY_POTENTIAL_WH
    assert rollup["loss_bp"] == 0
    assert rollup["loss_percent"] == "0.00%"
    assert rollup["availability_bp"] == 10_000
    assert rollup["availability_percent"] == "100.00%"
    assert rollup["events"] == 0
    assert rollup["gross_lost_wh"] == 0
    assert rollup["overlap_removed_wh"] == 0
    assert [row["cause"] for row in report["by_cause"]] == [
        "fault",
        "unplanned_outage",
        "maintenance",
        "curtailment",
        "planned_outage",
    ]
    assert all(row["lost_wh"] == 0 and row["events"] == 0 for row in report["by_cause"])
    assert all(row["share_of_loss_bp"] is None for row in report["by_cause"])
    assert [row["kind"] for row in report["by_kind"]] == [
        "battery",
        "inverter",
        "solar_array",
        "wind_turbine",
    ] or {row["kind"] for row in report["by_kind"]} == {
        "solar_array",
        "wind_turbine",
        "battery",
        "inverter",
    }
    assert by_kind(report, "solar_array")["potential_wh"] == 12_000_000
    assert by_kind(report, "battery")["potential_wh"] == 6_000_000
    assert by_kind(report, "wind_turbine")["loss_bp"] is None
    assert by_kind(report, "inverter")["availability_percent"] == "n/a"
    assert {(r["site"], r["kind"]) for r in report["by_site_kind"]} == {
        ("SITE-01", "solar_array"),
        ("SITE-01", "battery"),
    }
    assert report["top_events"] == []
    site = by_site(report)
    assert site["status"] == "operating"
    assert site["causes_wh"] == {name: 0 for name in CATEGORIES}
    assert site["over_max_loss"] is False


def test_no_sites_at_all(run: Runner) -> None:
    status, report, _ = loss(run)
    assert status == 0
    assert report["rollup"]["site_count"] == 0
    assert report["rollup"]["potential_wh"] == 0
    assert report["rollup"]["loss_bp"] is None
    assert report["rollup"]["availability_bp"] is None
    assert report["by_site"] == []
    assert report["by_site_kind"] == []
    assert len(report["by_cause"]) == 5
    assert len(report["by_kind"]) == 4


def test_unknown_site_is_an_error(seeded: Runner) -> None:
    status, payload, _ = seeded(
        "availability",
        "loss",
        "--from",
        "2026-06-01",
        "--to",
        "2026-06-02",
        "--site",
        "NOPE-01",
    )
    assert status == 1
    assert isinstance(payload, dict) and payload["error"] == "site_not_found"


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("2026-06-02", "2026-06-01"),
        ("2026-06-01", "2026-06-01"),
        ("2026-06-01T12:00:00Z", "2026-06-01T12:00:00Z"),
        ("2026-06-01T12:00:01Z", "2026-06-01T12:00:00Z"),
        ("not-a-date", "2026-06-02"),
        ("2026-06-01", "2026-13-02"),
        ("2026-06-01T25:00:00Z", "2026-06-02"),
        ("", "2026-06-02"),
    ],
)
def test_invalid_windows_are_errors(seeded: Runner, start: str, end: str) -> None:
    status, payload, _ = seeded("availability", "loss", "--from", start, "--to", end)
    assert status == 2, (start, end, payload)


@pytest.mark.parametrize("value", ["-1", "10001", "999999"])
def test_max_loss_bp_out_of_range(seeded: Runner, value: str) -> None:
    status, payload, _ = seeded(
        "availability",
        "loss",
        "--from",
        "2026-06-01",
        "--to",
        "2026-06-02",
        "--max-loss-bp",
        value,
    )
    assert status == 2, payload
    assert isinstance(payload, dict)
    assert payload["error"] == "percent_out_of_range"


@pytest.mark.parametrize("value", ["0", "-1", "101", "1000"])
def test_top_out_of_range(seeded: Runner, value: str) -> None:
    status, payload, _ = seeded(
        "availability",
        "loss",
        "--from",
        "2026-06-01",
        "--to",
        "2026-06-02",
        "--top",
        value,
    )
    assert status == 2, payload
    assert isinstance(payload, dict)
    assert payload["error"] == "availability_loss_top_out_of_range"


@pytest.mark.parametrize("flag", ["--max-loss-bp", "--top"])
def test_numeric_options_reject_decimal_text(seeded: Runner, flag: str) -> None:
    with pytest.raises(SystemExit):
        seeded(
            "availability",
            "loss",
            "--from",
            "2026-06-01",
            "--to",
            "2026-06-02",
            flag,
            "1.5",
        )


def test_leaf_is_read_only_classified() -> None:
    assert ("availability", "loss") not in MUTATING


def test_report_does_not_mutate(seeded: Runner) -> None:
    outage(seeded, "OUT-01")
    curtail(seeded)
    before = seeded("outage", "list")[1]
    status, _, _ = loss(seeded)
    assert status == 0
    assert seeded("outage", "list")[1] == before
    assert seeded("curtailment", "list")[1] is not None


def test_text_rendering(seeded: Runner) -> None:
    outage(seeded, "OUT-01")
    curtail(seeded, starts=ts(1, 11), ends=ts(1, 13), limit_kw="100")
    status, _, text = loss(seeded, "--max-loss-bp", "100", as_json=False)
    assert status == 1
    assert "fleet availability loss" in text
    assert "lost 1800000 Wh of 18000000 Wh potential (10.00%" in text
    assert "overlap removed 500000 Wh" in text
    assert "fault" in text and "curtailment" in text
    assert "SITE-01" in text
    assert "over max loss: SITE-01" in text
    assert "event OUT-01 (outage/fault) at SITE-01 on PV-01" in text
    assert "event CUR-01 (curtailment/curtailment) at SITE-01:" in text


def test_timestamp_bounds_and_subday_window(seeded: Runner) -> None:
    outage(seeded, "OUT-01", starts=ts(1, 10), ends=ts(1, 12))
    status, report, _ = loss(seeded, start=ts(1, 11), end=ts(1, 13))
    assert status == 0
    assert report["window_seconds"] == 7200
    assert report["rollup"]["potential_wh"] == 1_500_000
    assert by_cause(report, "fault")["lost_wh"] == 500_000
    assert report["rollup"]["loss_bp"] == 3333


def test_multi_day_window_scales_potential(seeded: Runner) -> None:
    outage(seeded, "OUT-01", starts=ts(2, 10), ends=ts(2, 12))
    status, report, _ = loss(seeded, start="2026-06-01", end="2026-06-08")
    assert status == 0
    assert report["window_seconds"] == 7 * 86_400
    assert report["rollup"]["potential_wh"] == 7 * DAY_POTENTIAL_WH
    assert report["rollup"]["lost_wh"] == 1_000_000


# ------------------------------------------------------- classification

# (record cause, planned, attribution category) for a 2h PV-01 outage.
CLASSIFICATION = [
    ("fault", False, "fault"),
    ("fault", True, "planned_outage"),
    ("maintenance", False, "maintenance"),
    ("maintenance", True, "maintenance"),
    ("grid", False, "unplanned_outage"),
    ("grid", True, "planned_outage"),
    ("weather", False, "unplanned_outage"),
    ("weather", True, "planned_outage"),
    ("curtailment", False, "curtailment"),
    ("curtailment", True, "curtailment"),
    ("other", False, "unplanned_outage"),
    ("other", True, "planned_outage"),
]


def test_every_record_cause_and_planned_flag_classifies(seeded: Runner) -> None:
    for index, (cause, planned, category) in enumerate(CLASSIFICATION):
        d = index + 1
        outage(
            seeded,
            f"OUT-{index:02d}",
            starts=ts(d, 10),
            ends=ts(d, 12),
            cause=cause,
            planned=planned,
        )
        status, report, _ = loss(seeded, start=day(d), end=day(d + 1))
        assert status == 0, (cause, planned)
        expected = {name: 0 for name in CATEGORIES}
        expected[category] = 1_000_000
        assert causes_wh(report) == expected, (cause, planned)
        row = by_cause(report, category)
        assert row["events"] == 1
        assert row["planned_events"] == int(planned)
        assert row["unplanned_events"] == int(not planned)
        assert row["planned_lost_wh"] == (1_000_000 if planned else 0)
        assert row["unplanned_lost_wh"] == (0 if planned else 1_000_000)
        assert row["gross_lost_wh"] == 1_000_000
        assert row["overlap_removed_wh"] == 0
        assert row["attributed_seconds"] == 7200
        assert row["share_of_loss_bp"] == 10_000
        assert report["rollup"]["planned_lost_wh"] == (1_000_000 if planned else 0)
        assert event(report, f"OUT-{index:02d}")["record_cause"] == cause
        assert event(report, f"OUT-{index:02d}")["cause"] == category


def test_planned_and_unplanned_split_across_categories(seeded: Runner) -> None:
    outage(seeded, "OUT-F", starts=ts(1, 0), ends=ts(1, 2), cause="fault")
    outage(seeded, "OUT-P", starts=ts(1, 2), ends=ts(1, 3), cause="grid", planned=True)
    outage(
        seeded,
        "OUT-MP",
        asset="BAT-01",
        starts=ts(1, 3),
        ends=ts(1, 5),
        cause="maintenance",
        planned=True,
    )
    outage(seeded, "OUT-MU", asset="BAT-01", starts=ts(1, 5), ends=ts(1, 6), cause="maintenance")
    status, report, _ = loss(seeded)
    assert status == 0
    assert causes_wh(report) == {
        "fault": 1_000_000,
        "unplanned_outage": 0,
        "maintenance": 750_000,
        "curtailment": 0,
        "planned_outage": 500_000,
    }
    assert report["rollup"]["lost_wh"] == 2_250_000
    assert report["rollup"]["planned_lost_wh"] == 1_000_000
    assert report["rollup"]["unplanned_lost_wh"] == 1_250_000
    maintenance = by_cause(report, "maintenance")
    assert maintenance["planned_lost_wh"] == 500_000
    assert maintenance["unplanned_lost_wh"] == 250_000
    assert maintenance["planned_events"] == 1
    assert maintenance["unplanned_events"] == 1


# (asset, minutes, expected Wh) at the asset's rated power.
DURATIONS = [
    ("PV-01", 1, 8_333),
    ("PV-01", 3, 25_000),
    ("PV-01", 6, 50_000),
    ("PV-01", 15, 125_000),
    ("PV-01", 30, 250_000),
    ("PV-01", 45, 375_000),
    ("PV-01", 60, 500_000),
    ("PV-01", 90, 750_000),
    ("PV-01", 120, 1_000_000),
    ("PV-01", 240, 2_000_000),
    ("PV-01", 720, 6_000_000),
    ("PV-01", 1440, 12_000_000),
    ("BAT-01", 1, 4_167),
    ("BAT-01", 12, 50_000),
    ("BAT-01", 60, 250_000),
    ("BAT-01", 120, 500_000),
    ("BAT-01", 1440, 6_000_000),
]


def test_single_outage_energy_by_asset_and_duration(seeded: Runner) -> None:
    for index, (asset, minutes, expected_wh) in enumerate(DURATIONS):
        d = index + 1
        end_hour, end_minute = divmod(minutes, 60)
        outage(
            seeded,
            f"OUT-{index:02d}",
            asset=asset,
            starts=ts(d, 0),
            ends=ts(d + end_hour // 24, end_hour % 24, end_minute),
        )
        status, report, _ = loss(seeded, start=day(d), end=day(d + 1))
        assert status == 0, (asset, minutes)
        assert by_cause(report, "fault")["lost_wh"] == expected_wh, (asset, minutes)
        assert report["rollup"]["lost_wh"] == expected_wh
        kind = "solar_array" if asset == "PV-01" else "battery"
        assert by_kind(report, kind)["lost_wh"] == expected_wh
        assert by_site(report)["causes_wh"]["fault"] == expected_wh


def test_full_day_down_on_every_asset_is_total_loss(seeded: Runner) -> None:
    outage(seeded, "OUT-PV", starts=ts(1, 0), ends=ts(2, 0))
    outage(seeded, "OUT-BAT", asset="BAT-01", starts=ts(1, 0), ends=ts(2, 0), cause="weather")
    status, report, _ = loss(seeded)
    assert status == 0
    assert report["rollup"]["lost_wh"] == DAY_POTENTIAL_WH
    assert report["rollup"]["available_wh"] == 0
    assert report["rollup"]["loss_bp"] == 10_000
    assert report["rollup"]["availability_bp"] == 0
    assert by_cause(report, "fault")["share_of_loss_bp"] == 6667
    assert by_cause(report, "unplanned_outage")["share_of_loss_bp"] == 3333


def test_wh_rounding_is_half_up_once(seeded: Runner) -> None:
    # A 1 W asset: 1800s is exactly 0.5 Wh and must round up, 1799s down.
    add_asset(seeded, "TINY-01", kind="inverter", rated_kw="0.001")
    outage(seeded, "OUT-HALF", asset="TINY-01", starts=ts(1, 0), ends=ts(1, 0, 30))
    outage(seeded, "OUT-UNDER", asset="TINY-01", starts=ts(2, 0), ends=ts(2, 0, 29, 59))
    outage(seeded, "OUT-OVER", asset="TINY-01", starts=ts(3, 0), ends=ts(3, 0, 30, 1))
    outage(seeded, "OUT-EXACT", asset="TINY-01", starts=ts(4, 0), ends=ts(4, 1))
    for d, expected in ((1, 1), (2, 0), (3, 1), (4, 1)):
        status, report, _ = loss(seeded, start=day(d), end=day(d + 1))
        assert status == 0
        assert by_cause(report, "fault")["lost_wh"] == expected, d
        assert by_cause(report, "fault")["attributed_seconds"] > 0


def test_loss_bp_rounding_is_half_up(seeded: Runner) -> None:
    # One asset only in scope via --site: outage seconds over a
    # 20000-second window give exact half-basis-point cases.
    add_site(seeded, "SITE-02")
    add_asset(seeded, "WT-01", site="SITE-02", kind="wind_turbine", rated_kw="100")
    cases = [(199, 100), (200, 100), (201, 101), (1, 1), (0, 0), (10_000, 5_000)]
    for index, (seconds, expected_bp) in enumerate(cases):
        d = index + 1
        if seconds:
            end_minute, end_second = divmod(seconds, 60)
            outage(
                seeded,
                f"OUT-{index}",
                asset="WT-01",
                starts=ts(d, 0),
                ends=ts(d, end_minute // 60, end_minute % 60, end_second),
            )
        status, report, _ = loss(seeded, "--site", "SITE-02", start=ts(d, 0), end=ts(d, 5, 33, 20))
        assert status == 0, seconds
        assert report["window_seconds"] == 20_000
        assert report["rollup"]["loss_bp"] == expected_bp, seconds
        # Availability rounds independently, so at an exact half the
        # pair can sum to 10001 (199s: loss 99.5 -> 100, availability
        # 9900.5 -> 9901).
        expected_availability = int(Fraction(20_000 - seconds, 2) + Fraction(1, 2))
        assert report["rollup"]["availability_bp"] == expected_availability


def test_kwh_formatting(seeded: Runner) -> None:
    outage(seeded, "OUT-01", starts=ts(1, 10), ends=ts(1, 10, 1))
    status, report, _ = loss(seeded)
    assert status == 0
    row = by_cause(report, "fault")
    assert row["lost_wh"] == 8_333
    assert row["lost_kwh"] == "8.333"
    assert report["rollup"]["lost_kwh"] == "8.333"


# ------------------------------------------------------------- overlaps

# One record recipe per attribution category, all on PV-01.
RECIPES = {
    "fault": ("fault", False),
    "unplanned_outage": ("grid", False),
    "maintenance": ("maintenance", False),
    "curtailment": ("curtailment", False),
    "planned_outage": ("grid", True),
}
PRECEDENCE = list(CATEGORIES)  # already highest first


def recipe_outage(
    run: Runner,
    code: str,
    category: str,
    d: int,
    start_h: int,
    end_h: int,
    asset: str = "PV-01",
) -> None:
    cause, planned = RECIPES[category]
    outage(
        run,
        code,
        asset=asset,
        starts=ts(d, start_h),
        ends=ts(d, end_h),
        cause=cause,
        planned=planned,
    )


def test_every_category_pair_attributes_to_higher_precedence(seeded: Runner) -> None:
    pairs = [
        (PRECEDENCE[i], PRECEDENCE[j])
        for i in range(len(PRECEDENCE))
        for j in range(i + 1, len(PRECEDENCE))
    ]
    assert len(pairs) == 10
    for index, (winner, loser) in enumerate(pairs):
        d = index + 1
        recipe_outage(seeded, f"OUT-W{index:02d}", winner, d, 10, 12)
        recipe_outage(seeded, f"OUT-L{index:02d}", loser, d, 10, 12)
        status, report, _ = loss(seeded, start=day(d), end=day(d + 1))
        assert status == 0, (winner, loser)
        expected = {name: 0 for name in CATEGORIES}
        expected[winner] = 1_000_000
        assert causes_wh(report) == expected, (winner, loser)
        assert report["rollup"]["lost_wh"] == 1_000_000
        assert report["rollup"]["gross_lost_wh"] == 2_000_000
        assert report["rollup"]["overlap_removed_wh"] == 1_000_000
        assert by_cause(report, loser)["gross_lost_wh"] == 1_000_000
        assert by_cause(report, loser)["overlap_removed_wh"] == 1_000_000
        assert by_cause(report, loser)["attributed_seconds"] == 0
        assert event(report, f"OUT-L{index:02d}")["attributed_lost_wh"] == 0
        assert event(report, f"OUT-W{index:02d}")["attributed_lost_wh"] == 1_000_000


def test_partial_overlap_splits_at_the_boundary(seeded: Runner) -> None:
    # Fault 10-12, maintenance 11-13: fault keeps 10-12, maintenance 12-13.
    recipe_outage(seeded, "OUT-F", "fault", 1, 10, 12)
    recipe_outage(seeded, "OUT-M", "maintenance", 1, 11, 13)
    status, report, _ = loss(seeded)
    assert status == 0
    assert causes_wh(report)["fault"] == 1_000_000
    assert causes_wh(report)["maintenance"] == 500_000
    assert report["rollup"]["lost_wh"] == 1_500_000
    assert by_cause(report, "maintenance")["overlap_removed_wh"] == 500_000
    assert by_cause(report, "maintenance")["attributed_seconds"] == 3600


@pytest.mark.parametrize(
    ("winner_span", "loser_span", "winner_wh", "loser_wh"),
    [
        ((10, 12), (11, 13), 1_000_000, 500_000),
        ((11, 13), (10, 12), 1_000_000, 500_000),
        ((10, 14), (11, 12), 2_000_000, 0),
        ((11, 12), (10, 14), 500_000, 1_500_000),
        ((10, 11), (11, 12), 500_000, 500_000),
        ((10, 12), (12, 14), 1_000_000, 1_000_000),
        ((10, 12), (10, 11), 1_000_000, 0),
        ((10, 11), (10, 12), 500_000, 500_000),
        ((10, 12), (8, 10), 1_000_000, 1_000_000),
        ((10, 12), (8, 9), 1_000_000, 500_000),
    ],
)
def test_overlap_geometry(
    seeded: Runner,
    winner_span: tuple[int, int],
    loser_span: tuple[int, int],
    winner_wh: int,
    loser_wh: int,
) -> None:
    recipe_outage(seeded, "OUT-W", "fault", 1, *winner_span)
    recipe_outage(seeded, "OUT-L", "planned_outage", 1, *loser_span)
    status, report, _ = loss(seeded)
    assert status == 0
    assert causes_wh(report)["fault"] == winner_wh
    assert causes_wh(report)["planned_outage"] == loser_wh
    assert report["rollup"]["lost_wh"] == winner_wh + loser_wh


def test_same_category_overlap_tie_breaks_earliest_then_code(seeded: Runner) -> None:
    outage(seeded, "OUT-B", starts=ts(1, 10), ends=ts(1, 12))
    outage(seeded, "OUT-A", starts=ts(1, 10), ends=ts(1, 12))
    outage(seeded, "OUT-C", starts=ts(1, 9), ends=ts(1, 10))
    status, report, _ = loss(seeded)
    assert status == 0
    assert by_cause(report, "fault")["lost_wh"] == 1_500_000
    assert by_cause(report, "fault")["events"] == 3
    assert by_cause(report, "fault")["gross_lost_wh"] == 2_500_000
    # 09-10 belongs to OUT-C; the shared 10-12 to OUT-A (code order).
    assert event(report, "OUT-C")["attributed_lost_wh"] == 500_000
    assert event(report, "OUT-A")["attributed_lost_wh"] == 1_000_000
    assert event(report, "OUT-B")["attributed_lost_wh"] == 0
    assert event(report, "OUT-B")["overlap_removed_wh"] == 1_000_000


def test_three_way_overlap_and_nesting(seeded: Runner) -> None:
    recipe_outage(seeded, "OUT-P", "planned_outage", 1, 8, 16)
    recipe_outage(seeded, "OUT-M", "maintenance", 1, 10, 14)
    recipe_outage(seeded, "OUT-F", "fault", 1, 11, 12)
    status, report, _ = loss(seeded)
    assert status == 0
    # planned 8-10 + 14-16, maintenance 10-11 + 12-14, fault 11-12.
    assert causes_wh(report)["planned_outage"] == 2_000_000
    assert causes_wh(report)["maintenance"] == 1_500_000
    assert causes_wh(report)["fault"] == 500_000
    assert report["rollup"]["lost_wh"] == 4_000_000
    assert report["rollup"]["gross_lost_wh"] == 6_500_000
    assert report["rollup"]["overlap_removed_wh"] == 2_500_000


def test_overlaps_on_different_assets_do_not_dedup(seeded: Runner) -> None:
    outage(seeded, "OUT-PV", starts=ts(1, 10), ends=ts(1, 12))
    outage(seeded, "OUT-BAT", asset="BAT-01", starts=ts(1, 10), ends=ts(1, 12))
    status, report, _ = loss(seeded)
    assert status == 0
    assert by_cause(report, "fault")["lost_wh"] == 1_500_000
    assert by_cause(report, "fault")["attributed_seconds"] == 14_400
    assert by_cause(report, "fault")["overlap_removed_wh"] == 0


def test_sequential_outages_sum(seeded: Runner) -> None:
    for index, hour in enumerate((0, 4, 8, 12, 16, 20)):
        outage(seeded, f"OUT-{index}", starts=ts(1, hour), ends=ts(1, hour + 2))
    status, report, _ = loss(seeded)
    assert status == 0
    assert by_cause(report, "fault")["lost_wh"] == 6_000_000
    assert by_cause(report, "fault")["events"] == 6
    assert report["rollup"]["loss_bp"] == 3333


def test_planned_maintenance_loses_to_unplanned_fault_but_keeps_planned_split(
    seeded: Runner,
) -> None:
    outage(seeded, "OUT-M", starts=ts(1, 10), ends=ts(1, 13), cause="maintenance", planned=True)
    outage(seeded, "OUT-F", starts=ts(1, 11), ends=ts(1, 12), cause="fault")
    status, report, _ = loss(seeded)
    assert status == 0
    assert causes_wh(report)["maintenance"] == 1_000_000
    assert causes_wh(report)["fault"] == 500_000
    assert report["rollup"]["planned_lost_wh"] == 1_000_000
    assert report["rollup"]["unplanned_lost_wh"] == 500_000


# ----------------------------------------------------------- curtailment

# (limit kW, expected lost Wh over 2h) against 750 kW installed.
CURTAIL_LIMITS = [
    ("0", 1_500_000),
    ("100", 1_300_000),
    ("250", 1_000_000),
    ("500", 500_000),
    ("749", 2_000),
    ("750", 0),
    ("751", 0),
    ("1000", 0),
]


def test_curtailment_limit_against_installed_base(seeded: Runner) -> None:
    for index, (limit_kw, expected_wh) in enumerate(CURTAIL_LIMITS):
        d = index + 1
        curtail(seeded, f"CUR-{index}", starts=ts(d, 10), ends=ts(d, 12), limit_kw=limit_kw)
        status, report, _ = loss(seeded, start=day(d), end=day(d + 1))
        assert status == 0, limit_kw
        row = by_cause(report, "curtailment")
        assert row["lost_wh"] == expected_wh, limit_kw
        assert row["gross_lost_wh"] == expected_wh
        assert row["overlap_removed_wh"] == 0
        assert row["events"] == 1
        assert row["unplanned_events"] == 1
        assert row["attributed_seconds"] == (7200 if expected_wh else 0)
        assert event(report, f"CUR-{index}")["limit_w"] == int(limit_kw) * 1000
        assert event(report, f"CUR-{index}")["asset"] is None
        assert event(report, f"CUR-{index}")["source"] == "curtailment"


def test_cancelled_curtailment_is_only_counted(seeded: Runner) -> None:
    curtail(seeded, "CUR-X", limit_kw="0", cancel=True)
    curtail(seeded, "CUR-A", starts=ts(1, 14), ends=ts(1, 15), limit_kw="250")
    status, report, _ = loss(seeded)
    assert status == 0
    assert by_cause(report, "curtailment")["lost_wh"] == 500_000
    assert by_cause(report, "curtailment")["events"] == 1
    assert report["rollup"]["cancelled_curtailments"] == 1
    assert report["rollup"]["curtailment_events"] == 1
    assert [row["code"] for row in report["top_events"]] == ["CUR-A"]


def test_overlapping_curtailments_bind_at_lowest_limit(seeded: Runner) -> None:
    curtail(seeded, "CUR-HIGH", starts=ts(1, 10), ends=ts(1, 12), limit_kw="500")
    curtail(seeded, "CUR-LOW", starts=ts(1, 11), ends=ts(1, 13), limit_kw="250")
    status, report, _ = loss(seeded)
    assert status == 0
    # 10-11 excess 250kW, 11-13 excess 500kW.
    assert by_cause(report, "curtailment")["lost_wh"] == 1_250_000
    assert by_cause(report, "curtailment")["gross_lost_wh"] == 1_250_000
    assert event(report, "CUR-HIGH")["attributed_lost_wh"] == 250_000
    assert event(report, "CUR-HIGH")["gross_lost_wh"] == 500_000
    assert event(report, "CUR-LOW")["attributed_lost_wh"] == 1_000_000
    assert event(report, "CUR-LOW")["attributed_seconds"] == 7200


def test_equal_curtailment_limits_tie_break_earliest_then_code(seeded: Runner) -> None:
    curtail(seeded, "CUR-B", starts=ts(1, 10), ends=ts(1, 12), limit_kw="250")
    curtail(seeded, "CUR-A", starts=ts(1, 10), ends=ts(1, 12), limit_kw="250")
    curtail(seeded, "CUR-C", starts=ts(1, 9), ends=ts(1, 10), limit_kw="250")
    status, report, _ = loss(seeded)
    assert status == 0
    assert by_cause(report, "curtailment")["lost_wh"] == 1_500_000
    assert event(report, "CUR-C")["attributed_lost_wh"] == 500_000
    assert event(report, "CUR-A")["attributed_lost_wh"] == 1_000_000
    assert event(report, "CUR-B")["attributed_lost_wh"] == 0


# Curtailment 10-12 at each limit while PV-01 (500 kW) is fault-down
# 10-12, leaving 250 kW available: (limit kW, curtailment Wh, gross Wh).
CURTAIL_WITH_OUTAGE = [
    ("0", 500_000, 1_500_000),
    ("100", 300_000, 1_300_000),
    ("249", 2_000, 1_002_000),
    ("250", 0, 1_000_000),
    ("400", 0, 700_000),
    ("750", 0, 0),
]


def test_curtailment_charges_only_capacity_outages_have_not_taken(
    seeded: Runner,
) -> None:
    for index, (limit_kw, expected_wh, gross_wh) in enumerate(CURTAIL_WITH_OUTAGE):
        d = index + 1
        outage(seeded, f"OUT-{index}", starts=ts(d, 10), ends=ts(d, 12))
        curtail(seeded, f"CUR-{index}", starts=ts(d, 10), ends=ts(d, 12), limit_kw=limit_kw)
        status, report, _ = loss(seeded, start=day(d), end=day(d + 1))
        assert status == 0, limit_kw
        assert causes_wh(report)["fault"] == 1_000_000, limit_kw
        row = by_cause(report, "curtailment")
        assert row["lost_wh"] == expected_wh, limit_kw
        assert row["gross_lost_wh"] == gross_wh, limit_kw
        assert row["overlap_removed_wh"] == gross_wh - expected_wh, limit_kw
        assert report["rollup"]["lost_wh"] == 1_000_000 + expected_wh


def test_curtailment_after_outage_ends_charges_full_excess(seeded: Runner) -> None:
    outage(seeded, "OUT-01", starts=ts(1, 10), ends=ts(1, 12))
    curtail(seeded, "CUR-01", starts=ts(1, 11), ends=ts(1, 13), limit_kw="100")
    status, report, _ = loss(seeded)
    assert status == 0
    # 11-12 available 250kW excess 150kW; 12-13 available 750 excess 650.
    assert causes_wh(report)["curtailment"] == 800_000
    assert causes_wh(report)["fault"] == 1_000_000
    assert report["rollup"]["overlap_removed_wh"] == 500_000


def test_curtailment_with_everything_down_loses_nothing_extra(seeded: Runner) -> None:
    outage(seeded, "OUT-PV", starts=ts(1, 10), ends=ts(1, 12))
    outage(seeded, "OUT-BAT", asset="BAT-01", starts=ts(1, 10), ends=ts(1, 12), cause="weather")
    curtail(seeded, "CUR-01", starts=ts(1, 10), ends=ts(1, 12), limit_kw="0")
    status, report, _ = loss(seeded)
    assert status == 0
    assert causes_wh(report)["curtailment"] == 0
    assert by_cause(report, "curtailment")["gross_lost_wh"] == 1_500_000
    assert by_cause(report, "curtailment")["overlap_removed_wh"] == 1_500_000
    assert report["rollup"]["lost_wh"] == 1_500_000


def test_outage_cause_curtailment_and_site_curtailment_share_one_category(
    seeded: Runner,
) -> None:
    outage(seeded, "OUT-C", starts=ts(1, 10), ends=ts(1, 12), cause="curtailment")
    curtail(seeded, "CUR-01", starts=ts(1, 10), ends=ts(1, 12), limit_kw="100")
    status, report, _ = loss(seeded)
    assert status == 0
    # Asset down 500kW; available 250kW over a 100kW limit adds 150kW.
    assert causes_wh(report)["curtailment"] == 1_300_000
    row = by_cause(report, "curtailment")
    assert row["events"] == 2
    assert row["gross_lost_wh"] == 2_300_000
    assert row["overlap_removed_wh"] == 1_000_000
    assert event(report, "OUT-C")["attributed_lost_wh"] == 1_000_000
    assert event(report, "CUR-01")["attributed_lost_wh"] == 300_000


def test_planned_curtailment_outage_counts_as_planned(seeded: Runner) -> None:
    outage(seeded, "OUT-C", starts=ts(1, 10), ends=ts(1, 12), cause="curtailment", planned=True)
    curtail(seeded, "CUR-01", starts=ts(1, 10), ends=ts(1, 12), limit_kw="100")
    status, report, _ = loss(seeded)
    assert status == 0
    row = by_cause(report, "curtailment")
    assert row["planned_lost_wh"] == 1_000_000
    assert row["unplanned_lost_wh"] == 300_000
    assert row["planned_events"] == 1
    assert row["unplanned_events"] == 1


# ------------------------------------------------- clipping and scope

# (starts, ends, expected fault Wh in the 2026-06-02 day window)
CLIPPING = [
    (ts(1, 22), ts(2, 2), 1_000_000),
    (ts(2, 22), ts(3, 2), 1_000_000),
    (ts(1, 0), ts(4, 0), 12_000_000),
    (ts(2, 0), ts(3, 0), 12_000_000),
    (ts(1, 22), ts(2, 0), 0),
    (ts(3, 0), ts(3, 2), 0),
    (ts(2, 23, 59), ts(3, 0, 1), 8_333),
    (ts(2, 0), ts(2, 0, 1), 8_333),
    (ts(1, 12), ts(2, 12), 6_000_000),
]


def test_outage_clipping_to_window(seeded: Runner) -> None:
    for index, (starts, ends, expected_wh) in enumerate(CLIPPING):
        outage(seeded, f"OUT-{index}", starts=starts, ends=ends)
        status, report, _ = loss(seeded, start="2026-06-02", end="2026-06-03")
        assert status == 0, (starts, ends)
        # Earlier rows also overlap this window; check this row's event
        # only when it is inside, via a fresh top list each time.
        rows = {row["code"]: row for row in report["top_events"]}
        if expected_wh:
            assert rows[f"OUT-{index}"]["attributed_lost_wh"] <= expected_wh
        else:
            assert f"OUT-{index}" not in rows


def test_outage_clipping_exact_single_records(seeded: Runner) -> None:
    # Same geometry as CLIPPING, isolated on separate assets/days so
    # the category total is exact rather than shared.
    cases = [
        (ts(1, 22), ts(2, 2), 1_000_000),
        (ts(2, 22), ts(3, 2), 1_000_000),
        (ts(1, 0), ts(4, 0), 12_000_000),
        (ts(1, 12), ts(2, 12), 6_000_000),
    ]
    for index, (starts, ends, expected_wh) in enumerate(cases):
        add_asset(seeded, f"PV-{index + 2:02d}", rated_kw="500")
        outage(seeded, f"OUT-{index}", asset=f"PV-{index + 2:02d}", starts=starts, ends=ends)
        status, report, _ = loss(seeded, "--top", "100", start="2026-06-02", end="2026-06-03")
        assert status == 0
        row = event(report, f"OUT-{index}")
        assert row["gross_lost_wh"] == expected_wh, (starts, ends)
        assert row["attributed_lost_wh"] == expected_wh
        assert row["clipped_from"] >= "2026-06-02T00:00:00Z"
        assert row["clipped_to"] <= "2026-06-03T00:00:00Z"


def test_open_outage_clips_at_window_end(seeded: Runner) -> None:
    outage(seeded, "OUT-OPEN", starts=ts(1, 10), ends=None)
    status, report, _ = loss(seeded)
    assert status == 0
    assert by_cause(report, "fault")["lost_wh"] == 7_000_000
    assert by_cause(report, "fault")["open_events"] == 1
    assert report["rollup"]["open_outages"] == 1
    row = event(report, "OUT-OPEN")
    assert row["open"] is True
    assert row["clipped_to"] == "2026-06-02T00:00:00Z"
    assert row["duration_seconds"] == 14 * 3600
    # A later window sees it still down for the whole day.
    status, report, _ = loss(seeded, start="2026-06-03", end="2026-06-04")
    assert status == 0
    assert by_cause(report, "fault")["lost_wh"] == 12_000_000


def test_open_outage_started_before_window(seeded: Runner) -> None:
    outage(seeded, "OUT-OPEN", starts=ts(1, 10, month=5), ends=None)
    status, report, _ = loss(seeded)
    assert status == 0
    assert by_cause(report, "fault")["lost_wh"] == 12_000_000
    assert event(report, "OUT-OPEN")["clipped_from"] == "2026-06-01T00:00:00Z"


def test_curtailment_clipping(seeded: Runner) -> None:
    curtail(seeded, "CUR-01", starts=ts(1, 22, month=5), ends=ts(1, 2), limit_kw="250")
    curtail(seeded, "CUR-02", starts=ts(1, 22), ends=ts(2, 2), limit_kw="250")
    status, report, _ = loss(seeded)
    assert status == 0
    assert by_cause(report, "curtailment")["lost_wh"] == 2_000_000
    assert event(report, "CUR-01")["clipped_from"] == "2026-06-01T00:00:00Z"
    assert event(report, "CUR-02")["clipped_to"] == "2026-06-02T00:00:00Z"


@pytest.mark.parametrize(
    "status", ["installed", "operating", "maintenance", "faulted", "curtailed"]
)
def test_installed_base_statuses_count(seeded: Runner, db_path: Path, status: str) -> None:
    set_asset_status(db_path, "PV-01", status)
    outage(seeded, "OUT-01", starts=ts(1, 10), ends=ts(1, 12))
    code, report, _ = loss(seeded)
    assert code == 0
    assert report["rollup"]["rated_w"] == 750_000
    assert by_cause(report, "fault")["lost_wh"] == 1_000_000
    assert report["rollup"]["excluded_outages"] == 0


@pytest.mark.parametrize("status", ["planned", "decommissioned"])
def test_excluded_asset_statuses_drop_potential_and_outages(
    seeded: Runner, db_path: Path, status: str
) -> None:
    set_asset_status(db_path, "PV-01", status)
    outage(seeded, "OUT-01", starts=ts(1, 10), ends=ts(1, 12))
    code, report, _ = loss(seeded)
    assert code == 0
    assert report["rollup"]["assets"] == 1
    assert report["rollup"]["rated_w"] == 250_000
    assert report["rollup"]["potential_wh"] == 6_000_000
    assert by_cause(report, "fault")["lost_wh"] == 0
    assert by_cause(report, "fault")["events"] == 0
    assert report["rollup"]["excluded_outages"] == 1
    assert report["top_events"] == []
    assert by_kind(report, "solar_array")["assets"] == 0


def test_site_with_only_planned_assets_has_undefined_share(seeded: Runner) -> None:
    add_site(seeded, "SITE-02")
    add_asset(
        seeded, "WT-01", site="SITE-02", kind="wind_turbine", rated_kw="400", status="planned"
    )
    outage(seeded, "OUT-01", asset="WT-01", starts=ts(1, 10), ends=ts(1, 12))
    curtail(seeded, "CUR-01", site="SITE-02", limit_kw="0")
    status, report, _ = loss(seeded, "--site", "SITE-02", "--max-loss-bp", "0")
    assert status == 0
    site = by_site(report, "SITE-02")
    assert site["assets"] == 0
    assert site["potential_wh"] == 0
    assert site["lost_wh"] == 0
    assert site["loss_bp"] is None
    assert site["over_max_loss"] is False
    assert report["attention_required"] is False
    assert report["rollup"]["excluded_outages"] == 1
    assert by_cause(report, "curtailment")["events"] == 1
    assert by_cause(report, "curtailment")["lost_wh"] == 0


def test_empty_site_still_appears(seeded: Runner) -> None:
    add_site(seeded, "SITE-02")
    outage(seeded, "OUT-01", starts=ts(1, 10), ends=ts(1, 12))
    status, report, _ = loss(seeded)
    assert status == 0
    assert {row["site"] for row in report["by_site"]} == {"SITE-01", "SITE-02"}
    empty = by_site(report, "SITE-02")
    assert empty["lost_wh"] == 0
    assert empty["loss_bp"] is None
    assert report["by_site"][-1]["site"] == "SITE-02"


# ------------------------------------------------------ sites and kinds


def test_two_sites_rollup_and_filter(seeded: Runner) -> None:
    add_site(seeded, "SITE-02")
    add_asset(seeded, "WT-01", site="SITE-02", kind="wind_turbine", rated_kw="400")
    outage(seeded, "OUT-01", starts=ts(1, 10), ends=ts(1, 12))
    outage(seeded, "OUT-02", asset="WT-01", starts=ts(1, 10), ends=ts(1, 11), cause="weather")
    curtail(seeded, "CUR-02", site="SITE-02", starts=ts(1, 10), ends=ts(1, 12), limit_kw="100")
    status, report, _ = loss(seeded)
    assert status == 0
    assert report["rollup"]["site_count"] == 2
    assert report["rollup"]["rated_w"] == 1_150_000
    assert report["rollup"]["potential_wh"] == 27_600_000
    # SITE-02: WT down 400kW 10-11; curtailment excess 0 then 300kW 11-12.
    assert by_site(report, "SITE-01")["lost_wh"] == 1_000_000
    assert by_site(report, "SITE-02")["lost_wh"] == 700_000
    assert by_site(report, "SITE-02")["causes_wh"]["unplanned_outage"] == 400_000
    assert by_site(report, "SITE-02")["causes_wh"]["curtailment"] == 300_000
    assert report["rollup"]["lost_wh"] == 1_700_000
    assert [row["site"] for row in report["by_site"]] == ["SITE-01", "SITE-02"]

    status, filtered, _ = loss(seeded, "--site", "SITE-02")
    assert status == 0
    assert filtered["site"] == "SITE-02"
    assert filtered["rollup"]["site_count"] == 1
    assert filtered["rollup"]["lost_wh"] == 700_000
    assert [row["site"] for row in filtered["by_site"]] == ["SITE-02"]
    assert by_kind(filtered, "solar_array")["assets"] == 0
    assert by_kind(filtered, "wind_turbine")["lost_wh"] == 700_000
    assert {row["code"] for row in filtered["top_events"]} == {"OUT-02", "CUR-02"}


def test_kind_rollup_allocates_curtailment_pro_rata(seeded: Runner) -> None:
    add_asset(seeded, "WT-01", kind="wind_turbine", rated_kw="250")
    # Installed 1000 kW: solar 500, battery 250, wind 250.
    curtail(seeded, "CUR-01", starts=ts(1, 10), ends=ts(1, 11), limit_kw="600")
    status, report, _ = loss(seeded)
    assert status == 0
    assert by_cause(report, "curtailment")["lost_wh"] == 400_000
    assert by_kind(report, "solar_array")["causes_wh"]["curtailment"] == 200_000
    assert by_kind(report, "battery")["causes_wh"]["curtailment"] == 100_000
    assert by_kind(report, "wind_turbine")["causes_wh"]["curtailment"] == 100_000
    assert by_kind(report, "inverter")["lost_wh"] == 0
    assert sum(row["lost_wh"] for row in report["by_kind"]) == 400_000
    assert by_site_kind(report, "SITE-01", "solar_array")["lost_wh"] == 200_000


def test_kind_allocation_uses_available_not_installed(seeded: Runner) -> None:
    # PV down, so the 150 kW curtailment excess falls on battery only.
    outage(seeded, "OUT-01", starts=ts(1, 10), ends=ts(1, 12))
    curtail(seeded, "CUR-01", starts=ts(1, 10), ends=ts(1, 12), limit_kw="100")
    status, report, _ = loss(seeded)
    assert status == 0
    solar = by_kind(report, "solar_array")
    battery = by_kind(report, "battery")
    assert solar["causes_wh"] == {
        "fault": 1_000_000,
        "unplanned_outage": 0,
        "maintenance": 0,
        "curtailment": 0,
        "planned_outage": 0,
    }
    assert battery["causes_wh"]["curtailment"] == 300_000
    assert solar["lost_wh"] + battery["lost_wh"] == report["rollup"]["lost_wh"]


def test_kind_allocation_fractional_wh_rounds_within_one(seeded: Runner) -> None:
    # Excess 650 kW for 1h split 500:250 available -> 433333.33/216666.67.
    curtail(seeded, "CUR-01", starts=ts(1, 10), ends=ts(1, 11), limit_kw="100")
    status, report, _ = loss(seeded)
    assert status == 0
    assert by_cause(report, "curtailment")["lost_wh"] == 650_000
    assert by_kind(report, "solar_array")["lost_wh"] == 433_333
    assert by_kind(report, "battery")["lost_wh"] == 216_667
    assert sum(row["lost_wh"] for row in report["by_kind"]) == 650_000


def test_site_kind_rows_only_for_present_kinds_and_sorted(seeded: Runner) -> None:
    add_site(seeded, "SITE-02")
    add_asset(seeded, "WT-01", site="SITE-02", kind="wind_turbine", rated_kw="400")
    add_asset(seeded, "INV-01", site="SITE-02", kind="inverter", rated_kw="50")
    outage(seeded, "OUT-01", starts=ts(1, 10), ends=ts(1, 12))
    outage(seeded, "OUT-02", asset="WT-01", starts=ts(1, 10), ends=ts(1, 12))
    outage(seeded, "OUT-03", asset="INV-01", starts=ts(1, 10), ends=ts(1, 11))
    status, report, _ = loss(seeded)
    assert status == 0
    rows = report["by_site_kind"]
    assert [(r["site"], r["kind"], r["lost_wh"]) for r in rows] == [
        ("SITE-01", "solar_array", 1_000_000),
        ("SITE-02", "wind_turbine", 800_000),
        ("SITE-02", "inverter", 50_000),
        ("SITE-01", "battery", 0),
    ]
    assert by_site_kind(report, "SITE-02", "inverter")["rated_w"] == 50_000
    assert by_site_kind(report, "SITE-02", "inverter")["potential_wh"] == 1_200_000


def test_by_cause_sorted_by_loss_then_precedence(seeded: Runner) -> None:
    outage(seeded, "OUT-P", starts=ts(1, 0), ends=ts(1, 2), cause="grid", planned=True)
    outage(seeded, "OUT-F", asset="BAT-01", starts=ts(1, 0), ends=ts(1, 4))
    outage(seeded, "OUT-M", starts=ts(1, 4), ends=ts(1, 6), cause="maintenance")
    status, report, _ = loss(seeded)
    assert status == 0
    # fault 1,000,000; maintenance 1,000,000; planned 1,000,000; zeros last.
    assert [row["cause"] for row in report["by_cause"]] == [
        "fault",
        "maintenance",
        "planned_outage",
        "unplanned_outage",
        "curtailment",
    ]
    assert [row["precedence"] for row in report["by_cause"]] == [1, 3, 5, 2, 4]


# ------------------------------------------------------------ threshold


def test_threshold_exactly_at_passes_and_above_fails(seeded: Runner) -> None:
    outage(seeded, "OUT-01", starts=ts(1, 10), ends=ts(1, 12))
    # 1,000,000 / 18,000,000 = 555.55.. bp -> reported 556.
    for max_bp, expected_status in (("555", 1), ("556", 0), ("557", 0), ("0", 1)):
        status, report, _ = loss(seeded, "--max-loss-bp", max_bp)
        assert status == expected_status, max_bp
        assert report["rollup"]["loss_bp"] == 556
        assert report["attention_required"] is bool(expected_status)
        assert report["sites_over_max_loss"] == (["SITE-01"] if expected_status else [])


def test_no_threshold_never_fails_even_at_total_loss(seeded: Runner) -> None:
    outage(seeded, "OUT-PV", starts=ts(1, 0), ends=ts(2, 0))
    outage(seeded, "OUT-BAT", asset="BAT-01", starts=ts(1, 0), ends=ts(2, 0))
    status, report, _ = loss(seeded)
    assert status == 0
    assert report["rollup"]["loss_bp"] == 10_000
    status, report, _ = loss(seeded, "--max-loss-bp", "10000")
    assert status == 0
    status, report, _ = loss(seeded, "--max-loss-bp", "9999")
    assert status == 1


def test_site_over_threshold_fails_inside_healthy_fleet(seeded: Runner) -> None:
    add_site(seeded, "SITE-02")
    add_asset(seeded, "WT-01", site="SITE-02", kind="wind_turbine", rated_kw="100")
    outage(seeded, "OUT-02", asset="WT-01", starts=ts(1, 0), ends=ts(1, 12))
    status, report, _ = loss(seeded, "--max-loss-bp", "1000")
    assert status == 1
    assert report["rollup"]["loss_bp"] < 1000
    assert report["sites_over_max_loss"] == ["SITE-02"]
    assert by_site(report, "SITE-02")["loss_bp"] == 5000
    assert by_site(report, "SITE-01")["over_max_loss"] is False
    # Filtering to the healthy site passes.
    status, report, _ = loss(seeded, "--site", "SITE-01", "--max-loss-bp", "1000")
    assert status == 0
    assert report["sites_over_max_loss"] == []


def test_zero_threshold_with_no_loss_passes(seeded: Runner) -> None:
    status, report, _ = loss(seeded, "--max-loss-bp", "0")
    assert status == 0
    assert report["attention_required"] is False


def test_threshold_judges_reported_rounded_bp(seeded: Runner) -> None:
    add_site(seeded, "SITE-02")
    add_asset(seeded, "WT-01", site="SITE-02", kind="wind_turbine", rated_kw="100")
    # 201s of a 20000s window is 100.5bp exactly, reported 101.
    outage(seeded, "OUT-01", asset="WT-01", starts=ts(1, 0), ends=ts(1, 0, 3, 21))
    status, report, _ = loss(
        seeded,
        "--site",
        "SITE-02",
        "--max-loss-bp",
        "100",
        start=ts(1, 0),
        end=ts(1, 5, 33, 20),
    )
    assert status == 1
    assert report["rollup"]["loss_bp"] == 101
    status, report, _ = loss(
        seeded,
        "--site",
        "SITE-02",
        "--max-loss-bp",
        "101",
        start=ts(1, 0),
        end=ts(1, 5, 33, 20),
    )
    assert status == 0


# ------------------------------------------------------------ top events


def test_top_events_ordering_and_limit(seeded: Runner) -> None:
    outage(seeded, "OUT-SMALL", asset="BAT-01", starts=ts(1, 0), ends=ts(1, 1))
    outage(seeded, "OUT-BIG", starts=ts(1, 2), ends=ts(1, 6))
    outage(seeded, "OUT-MID", starts=ts(1, 8), ends=ts(1, 10), cause="weather")
    curtail(seeded, "CUR-01", starts=ts(1, 12), ends=ts(1, 13), limit_kw="250")
    status, report, _ = loss(seeded, "--top", "2")
    assert status == 0
    assert [row["code"] for row in report["top_events"]] == ["OUT-BIG", "OUT-MID"]
    status, report, _ = loss(seeded, "--top", "100")
    assert [row["code"] for row in report["top_events"]] == [
        "OUT-BIG",
        "OUT-MID",
        "CUR-01",
        "OUT-SMALL",
    ]
    status, report, _ = loss(seeded, "--top", "1")
    assert [row["code"] for row in report["top_events"]] == ["OUT-BIG"]


def test_top_events_tie_break_by_start_then_code(seeded: Runner) -> None:
    outage(seeded, "OUT-Z", starts=ts(1, 8), ends=ts(1, 9))
    outage(seeded, "OUT-A", starts=ts(1, 10), ends=ts(1, 11))
    outage(seeded, "OUT-B", asset="BAT-01", starts=ts(1, 8), ends=ts(1, 10))
    status, report, _ = loss(seeded)
    assert status == 0
    # All attribute 500,000 Wh; earliest start first, then code.
    assert [row["code"] for row in report["top_events"]] == ["OUT-B", "OUT-Z", "OUT-A"]


def test_zero_attributed_events_still_listed(seeded: Runner) -> None:
    outage(seeded, "OUT-F", starts=ts(1, 10), ends=ts(1, 12))
    outage(seeded, "OUT-P", starts=ts(1, 10), ends=ts(1, 12), cause="grid", planned=True)
    curtail(seeded, "CUR-01", starts=ts(1, 10), ends=ts(1, 12), limit_kw="750")
    status, report, _ = loss(seeded)
    assert status == 0
    assert {row["code"] for row in report["top_events"]} == {"OUT-F", "OUT-P", "CUR-01"}
    assert event(report, "OUT-P")["attributed_lost_wh"] == 0
    assert event(report, "CUR-01")["gross_lost_wh"] == 0


# --------------------------------------------------------------- context


def fault(
    run: Runner,
    code: str,
    *,
    asset: str = "PV-01",
    detected: str,
    severity: str = "major",
) -> None:
    status, payload, _ = run(
        "fault",
        "add",
        code,
        "--asset",
        asset,
        "--detected-at",
        detected,
        "--severity",
        severity,
        "--description",
        f"fault {code}",
    )
    assert status == 0, (code, payload)


def work(
    run: Runner,
    code: str,
    *,
    asset: str = "PV-01",
    kind: str = "preventive",
    starts: str | None = None,
    ends: str | None = None,
    cancel: bool = False,
) -> None:
    argv = ["work", "add", code, "--asset", asset, "--title", f"work {code}", "--kind", kind]
    if starts is not None:
        argv += ["--scheduled-start", starts]
    if ends is not None:
        argv += ["--scheduled-end", ends]
    status, payload, _ = run(*argv)
    assert status == 0, (code, payload)
    if cancel:
        status, payload, _ = run("work", "status", code, "cancelled")
        assert status == 0, (code, payload)


def resolve_fault_at(db_path: Path, code: str, resolved_at: str) -> None:
    """Historical resolution time; the CLI stamps resolution as now."""
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE faults SET status = 'resolved', resolved_at = ? WHERE code = ?",
            (resolved_at, code),
        )


def test_fault_context_counts_without_charging(seeded: Runner, db_path: Path) -> None:
    fault(seeded, "FLT-CRIT", detected=ts(1, 9), severity="critical")
    fault(seeded, "FLT-OPEN", asset="BAT-01", detected=ts(1, 10), severity="minor")
    fault(seeded, "FLT-DONE", detected=ts(1, 8), severity="major")
    resolve_fault_at(db_path, "FLT-DONE", ts(1, 20))
    fault(seeded, "FLT-BEFORE", detected=ts(1, 9, month=5), severity="critical")
    resolve_fault_at(db_path, "FLT-BEFORE", ts(2, 9, month=5))
    fault(seeded, "FLT-AFTER", detected=ts(5, 9), severity="critical")
    status, report, _ = loss(seeded)
    assert status == 0
    # Context only: no outage record, so no lost energy is charged.
    assert report["rollup"]["lost_wh"] == 0
    assert report["rollup"]["faults_overlapping"] == 3
    assert report["rollup"]["critical_faults_overlapping"] == 1
    assert report["rollup"]["faults_unresolved_at_end"] == 2
    site = by_site(report)
    assert site["faults_overlapping"] == 3
    assert site["critical_faults_overlapping"] == 1


def test_fault_resolved_exactly_at_bounds(seeded: Runner, db_path: Path) -> None:
    fault(seeded, "FLT-START", detected=ts(1, 9, month=5))
    resolve_fault_at(db_path, "FLT-START", ts(1, 0))
    fault(seeded, "FLT-END", detected=ts(1, 9))
    resolve_fault_at(db_path, "FLT-END", ts(2, 0))
    fault(seeded, "FLT-MID", asset="BAT-01", detected=ts(1, 9))
    resolve_fault_at(db_path, "FLT-MID", ts(1, 12))
    status, report, _ = loss(seeded)
    assert status == 0
    # Resolved at the window start does not overlap; resolved at the
    # end overlaps and was unresolved for the whole window.
    assert report["rollup"]["faults_overlapping"] == 2
    assert report["rollup"]["faults_unresolved_at_end"] == 1


def test_fault_on_excluded_asset_not_counted(seeded: Runner, db_path: Path) -> None:
    fault(seeded, "FLT-01", detected=ts(1, 9), severity="critical")
    set_asset_status(db_path, "PV-01", "decommissioned")
    status, report, _ = loss(seeded)
    assert status == 0
    assert report["rollup"]["faults_overlapping"] == 0


def test_work_context_counts_and_clipped_seconds(seeded: Runner) -> None:
    work(seeded, "WO-PREV", kind="preventive", starts=ts(1, 8), ends=ts(1, 12))
    work(
        seeded,
        "WO-CORR",
        asset="BAT-01",
        kind="corrective",
        starts=ts(1, 22, month=5),
        ends=ts(1, 2),
    )
    work(seeded, "WO-UPG", kind="upgrade", starts=ts(1, 8), ends=ts(1, 12))
    work(seeded, "WO-CANC", kind="preventive", starts=ts(1, 8), ends=ts(1, 12), cancel=True)
    work(seeded, "WO-NOSCHED", kind="preventive")
    work(seeded, "WO-AFTER", kind="corrective", starts=ts(5, 8), ends=ts(5, 12))
    status, report, _ = loss(seeded)
    assert status == 0
    assert report["rollup"]["lost_wh"] == 0
    assert report["rollup"]["maintenance_work_orders"] == 2
    assert report["rollup"]["preventive_work_orders"] == 1
    assert report["rollup"]["corrective_work_orders"] == 1
    # 4h preventive + 2h clipped corrective.
    assert report["rollup"]["scheduled_maintenance_seconds"] == 6 * 3600


def test_context_is_per_site_and_filtered(seeded: Runner) -> None:
    add_site(seeded, "SITE-02")
    add_asset(seeded, "WT-01", site="SITE-02", kind="wind_turbine", rated_kw="400")
    fault(seeded, "FLT-01", detected=ts(1, 9), severity="critical")
    fault(seeded, "FLT-02", asset="WT-01", detected=ts(1, 9), severity="minor")
    work(seeded, "WO-02", asset="WT-01", starts=ts(1, 8), ends=ts(1, 10))
    status, report, _ = loss(seeded)
    assert status == 0
    assert by_site(report, "SITE-01")["faults_overlapping"] == 1
    assert by_site(report, "SITE-02")["faults_overlapping"] == 1
    assert by_site(report, "SITE-02")["maintenance_work_orders"] == 1
    assert by_site(report, "SITE-01")["maintenance_work_orders"] == 0
    status, filtered, _ = loss(seeded, "--site", "SITE-02")
    assert status == 0
    assert filtered["rollup"]["faults_overlapping"] == 1
    assert filtered["rollup"]["critical_faults_overlapping"] == 0


# --------------------------------------------------- generated scenarios

# site -> asset -> (kind, rated W); matches the seeded fixture plus
# the SITE-02 assets the generated test adds.
FLEET = {
    "SITE-01": {"PV-01": ("solar_array", 500_000), "BAT-01": ("battery", 250_000)},
    "SITE-02": {"WT-01": ("wind_turbine", 400_000), "INV-01": ("inverter", 100_000)},
}
RECORD_CAUSES = ("fault", "maintenance", "grid", "weather", "curtailment", "other")


def oracle_category(cause: str, planned: bool) -> str:
    if cause in ("maintenance", "curtailment"):
        return cause
    if planned:
        return "planned_outage"
    return "fault" if cause == "fault" else "unplanned_outage"


def wh_half_up(watt_seconds: Fraction) -> int:
    return int(watt_seconds / 3600 + Fraction(1, 2))


def oracle(
    outages: list[tuple[str, str, str, bool, int, int]],
    curtails: list[tuple[str, int, int, int]],
) -> dict[str, object]:
    """Minute-by-minute reference sweep, independent of the report code.

    Outages are (site, asset, record cause, planned, start minute,
    end minute); curtailments are (site, limit W, start, end). All
    inside one day window.
    """
    rank = {name: index for index, name in enumerate(CATEGORIES)}
    cause_ws = {name: Fraction(0) for name in CATEGORIES}
    gross_ws = {name: Fraction(0) for name in CATEGORIES}
    kind_ws: dict[str, Fraction] = {}
    site_ws = {site: Fraction(0) for site in FLEET}
    planned_ws = Fraction(0)
    for site, asset, cause, planned, start_m, end_m in outages:
        rated = FLEET[site][asset][1]
        gross_ws[oracle_category(cause, planned)] += rated * (end_m - start_m) * 60
    for site, assets in FLEET.items():
        total_w = sum(rated for _, rated in assets.values())
        for minute in range(1440):
            down_w = 0
            down_by_kind: dict[str, int] = {}
            for asset, (kind, rated) in assets.items():
                covering = [
                    (oracle_category(cause, planned), planned, start_m)
                    for s, a, cause, planned, start_m, end_m in outages
                    if s == site and a == asset and start_m <= minute < end_m
                ]
                if not covering:
                    continue
                # Highest precedence, then earliest start (the
                # generator gives one asset unique start hours, so
                # the report's code tie-break never decides here).
                winner, planned_winner, _ = min(covering, key=lambda row: (rank[row[0]], row[2]))
                ws = Fraction(rated * 60)
                cause_ws[winner] += ws
                site_ws[site] += ws
                kind_ws[kind] = kind_ws.get(kind, Fraction(0)) + ws
                if planned_winner:
                    planned_ws += ws
                down_w += rated
                down_by_kind[kind] = down_by_kind.get(kind, 0) + rated
            limits = [
                limit
                for s, limit, start_m, end_m in curtails
                if s == site and start_m <= minute < end_m
            ]
            if not limits:
                continue
            limit = min(limits)
            gross_ws["curtailment"] += max(0, total_w - limit) * 60
            available_w = total_w - down_w
            excess_w = max(0, available_w - limit)
            if not excess_w:
                continue
            ws = Fraction(excess_w * 60)
            cause_ws["curtailment"] += ws
            site_ws[site] += ws
            for kind, rated in _kind_rated(site).items():
                kind_available = rated - down_by_kind.get(kind, 0)
                if kind_available > 0:
                    share = ws * kind_available / available_w
                    kind_ws[kind] = kind_ws.get(kind, Fraction(0)) + share
    return {
        "causes_wh": {name: wh_half_up(ws) for name, ws in cause_ws.items()},
        "gross_wh": wh_half_up(sum(gross_ws.values(), Fraction(0))),
        "lost_wh": wh_half_up(sum(cause_ws.values(), Fraction(0))),
        "planned_wh": wh_half_up(planned_ws),
        "site_wh": {site: wh_half_up(ws) for site, ws in site_ws.items()},
        "kind_wh": {kind: wh_half_up(ws) for kind, ws in kind_ws.items()},
    }


def _kind_rated(site: str) -> dict[str, int]:
    rated: dict[str, int] = {}
    for kind, watts in FLEET[site].values():
        rated[kind] = rated.get(kind, 0) + watts
    return rated


def generated_scenario(
    run: Runner, seed: int, d: int, month: int
) -> tuple[list[tuple[str, str, str, bool, int, int]], list[tuple[str, int, int, int]]]:
    rng = Random(seed)
    outages: list[tuple[str, str, str, bool, int, int]] = []
    curtails: list[tuple[str, int, int, int]] = []
    used_starts: dict[str, set[int]] = {}
    for index in range(rng.randrange(0, 7)):
        site = rng.choice(sorted(FLEET))
        asset = rng.choice(sorted(FLEET[site]))
        start_h = rng.randrange(0, 20)
        if start_h in used_starts.setdefault(asset, set()):
            continue
        used_starts[asset].add(start_h)
        end_h = start_h + rng.randrange(1, 5)
        cause = rng.choice(RECORD_CAUSES)
        planned = rng.random() < 0.35
        # No open-ended records here: scenarios share one database
        # on consecutive days, and an open outage would leak into
        # the next scenario's window (open outages are pinned in
        # their own tests above).
        outages.append((site, asset, cause, planned, start_h * 60, end_h * 60))
        outage(
            run,
            f"OUT-{seed}-{index}",
            asset=asset,
            starts=ts(d, start_h, month=month),
            ends=ts(d, end_h, month=month),
            cause=cause,
            planned=planned,
        )
    for index in range(rng.randrange(0, 4)):
        site = rng.choice(sorted(FLEET))
        start_h = rng.randrange(0, 20)
        end_h = start_h + rng.randrange(1, 5)
        limit_kw = rng.choice((0, 50, 100, 250, 400, 600, 900))
        curtails.append((site, limit_kw * 1000, start_h * 60, end_h * 60))
        curtail(
            run,
            f"CUR-{seed}-{index}",
            site=site,
            starts=ts(d, start_h, month=month),
            ends=ts(d, end_h, month=month),
            limit_kw=str(limit_kw),
        )
    return outages, curtails


def test_generated_scenarios_match_minute_oracle(seeded: Runner) -> None:
    add_site(seeded, "SITE-02")
    add_asset(seeded, "WT-01", site="SITE-02", kind="wind_turbine", rated_kw="400")
    add_asset(seeded, "INV-01", site="SITE-02", kind="inverter", rated_kw="100")
    for seed in range(24):
        d, month = seed % 28 + 1, 6 + seed // 28
        outages, curtails = generated_scenario(seeded, seed, d, month)
        expected = oracle(outages, curtails)
        status, report, _ = loss(
            seeded,
            "--top",
            "100",
            start=day(d, month),
            end=day(d + 1, month) if d < 28 else day(1, month + 1),
        )
        assert status == 0, seed
        assert causes_wh(report) == expected["causes_wh"], seed
        assert report["rollup"]["lost_wh"] == expected["lost_wh"], seed
        assert report["rollup"]["gross_lost_wh"] == expected["gross_wh"], seed
        assert report["rollup"]["planned_lost_wh"] == expected["planned_wh"], seed
        assert report["rollup"]["overlap_removed_wh"] == (
            expected["gross_wh"] - expected["lost_wh"]  # type: ignore[operator]
        ), seed
        for site, expected_wh in expected["site_wh"].items():  # type: ignore[attr-defined]
            assert by_site(report, site)["lost_wh"] == expected_wh, (seed, site)
        for kind, expected_wh in expected["kind_wh"].items():  # type: ignore[attr-defined]
            assert by_kind(report, kind)["lost_wh"] == expected_wh, (seed, kind)
        assert report["rollup"]["events"] == len(outages) + len(curtails), seed
        assert report["rollup"]["lost_wh"] <= report["rollup"]["potential_wh"], seed
        # A ceiling below the reported fleet share always fails; a
        # ceiling at 10000 never does. (Exactly-at is pinned above;
        # here a single site may legitimately sit over the fleet
        # share, so that call would not be a clean oracle.)
        loss_bp = report["rollup"]["loss_bp"]
        status, _, _ = loss(
            seeded,
            "--max-loss-bp",
            "10000",
            start=day(d, month),
            end=day(d + 1, month) if d < 28 else day(1, month + 1),
        )
        assert status == 0, (seed, loss_bp)
        if loss_bp > 0:
            status, _, _ = loss(
                seeded,
                "--max-loss-bp",
                str(loss_bp - 1),
                start=day(d, month),
                end=day(d + 1, month) if d < 28 else day(1, month + 1),
            )
            assert status == 1, (seed, loss_bp)
