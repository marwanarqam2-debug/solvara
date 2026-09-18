"""``errors trend``: per-day aggregation of the persistent error log.

Two layers, mirroring the implementation seam: direct unit tests
of the pure ``error_log.trend_entries`` aggregation (window
boundaries, grouping arithmetic, undated/corrupt tolerance), and
end-to-end tests through the real CLI entry point (exit-code
contract, text rendering, read-only behaviour).
"""

from __future__ import annotations

import copy
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from solvara import error_log, error_reports
from solvara.errors import ValidationError
from tests.conftest import Runner, assert_cli_surface

AS_OF = "2026-01-31"


def _entry(
    ts: object = "2026-01-31T12:00:00.000Z",
    *,
    code: str = "site_not_found",
    kind: str = "error",
    command: str = "site show",
) -> dict[str, object]:
    return {"ts": ts, "error": code, "kind": kind, "command": command}


def _on(day: str, **over: str) -> dict[str, object]:
    """An entry at midday UTC on ``day`` (YYYY-MM-DD)."""
    return _entry(f"{day}T12:00:00.000Z", **over)


def _trend(entries: list[dict[str, object]], **kw: object) -> dict:  # type: ignore[type-arg]
    kw.setdefault("as_of", AS_OF)
    return error_log.trend_entries(entries, **kw)  # type: ignore[arg-type,return-value]


# ---------------------------------------------------------------------------
# Pure aggregation: window shape and boundaries
# ---------------------------------------------------------------------------


def test_empty_log_is_a_flat_series_of_quiet_days() -> None:
    trend = _trend([], days=30)
    assert trend["days"] == 30
    assert trend["as_of"] == AS_OF
    assert trend["window_start"] == "2026-01-02"
    assert trend["window_end"] == AS_OF
    assert trend["total"] == 0
    assert trend["crashes"] == 0
    # No denominator, no share: None, never a fabricated 0%.
    assert trend["crash_share_bp"] is None
    assert trend["by_code"] == {}
    assert trend["by_kind"] == {}
    assert trend["by_command"] == {}
    assert trend["top_code"] is None
    assert trend["busiest_day"] is None
    assert trend["active_days"] == 0
    assert trend["quiet_days"] == 30
    assert trend["crash_days"] == 0
    assert trend["first_active_day"] is None
    assert trend["last_active_day"] is None
    assert trend["last_crash_day"] is None
    assert trend["trailing_quiet_days"] == 30
    assert trend["longest_quiet_streak_days"] == 30
    assert trend["previous_total"] == 0
    assert trend["change"] == 0
    assert trend["change_bp"] is None
    assert trend["entries_total"] == 0
    assert trend["before_window"] == 0
    assert trend["after_window"] == 0
    assert trend["undated"] == 0
    assert trend["corrupt_lines"] == 0
    # Every day gets a bucket, oldest first, zeros included: the
    # series is the trend, not only the days that broke.
    assert len(trend["by_day"]) == 30
    assert trend["by_day"][0]["date"] == "2026-01-02"
    assert trend["by_day"][-1]["date"] == AS_OF
    assert all(row["total"] == 0 for row in trend["by_day"])
    assert all(row["crash_share_bp"] is None for row in trend["by_day"])


def test_window_boundaries_are_inclusive_at_both_ends() -> None:
    entries = [
        _on("2026-01-01"),  # day before the 30-day window opens
        _on("2026-01-02"),  # first window day
        _on("2026-01-31"),  # as_of itself
        _on("2026-02-01"),  # day after as_of
    ]
    trend = _trend(entries, days=30)
    assert trend["total"] == 2
    assert trend["before_window"] == 1
    assert trend["after_window"] == 1
    assert trend["by_day"][0] == {
        "date": "2026-01-02",
        "total": 1,
        "crashes": 0,
        "crash_share_bp": 0,
        "by_code": {"site_not_found": 1},
        "by_kind": {"error": 1},
    }
    assert trend["by_day"][-1]["total"] == 1
    assert trend["first_active_day"] == "2026-01-02"
    assert trend["last_active_day"] == "2026-01-31"


def test_single_day_window() -> None:
    entries = [_on("2026-01-30"), _on("2026-01-31"), _on("2026-01-31", kind="crash")]
    trend = _trend(entries, days=1)
    assert trend["window_start"] == trend["window_end"] == AS_OF
    assert len(trend["by_day"]) == 1
    assert trend["total"] == 2
    assert trend["crashes"] == 1
    assert trend["crash_share_bp"] == 5000
    assert trend["previous_window_start"] == "2026-01-30"
    assert trend["previous_window_end"] == "2026-01-30"
    assert trend["previous_total"] == 1


def test_window_crosses_month_year_and_leap_day() -> None:
    trend = _trend([_on("2024-02-29")], days=3, as_of="2024-03-01")
    assert trend["window_start"] == "2024-02-28"
    assert [row["date"] for row in trend["by_day"]] == [
        "2024-02-28",
        "2024-02-29",
        "2024-03-01",
    ]
    assert trend["total"] == 1
    assert trend["by_day"][1]["total"] == 1

    trend = _trend([_on("2025-12-31")], days=4, as_of="2026-01-02")
    assert trend["window_start"] == "2025-12-30"
    assert [row["date"] for row in trend["by_day"]] == [
        "2025-12-30",
        "2025-12-31",
        "2026-01-01",
        "2026-01-02",
    ]
    assert trend["total"] == 1


def test_previous_window_is_the_equal_span_before() -> None:
    # 15 days ending 2026-03-15: window Mar 1..15, previous
    # Feb 14..28 (2026 is not a leap year).
    entries = [
        _on("2026-02-13"),  # older than previous
        _on("2026-02-14"),  # first previous day
        _on("2026-02-28", kind="crash"),  # last previous day
        _on("2026-03-01"),  # first window day
    ]
    trend = _trend(entries, days=15, as_of="2026-03-15")
    assert trend["window_start"] == "2026-03-01"
    assert trend["previous_window_start"] == "2026-02-14"
    assert trend["previous_window_end"] == "2026-02-28"
    assert trend["previous_total"] == 2
    assert trend["previous_crashes"] == 1
    assert trend["before_window"] == 3
    assert trend["older_than_previous"] == 1
    assert trend["total"] == 1
    assert trend["change"] == -1
    assert trend["change_bp"] == -5000


@pytest.mark.parametrize(
    ("previous", "current", "change", "change_bp"),
    [
        (4, 6, 2, 5000),
        (4, 3, -1, -2500),
        (4, 4, 0, 0),
        (0, 3, 3, None),  # growth from nothing has no ratio
        (3, 0, -3, -10000),
        (3, 4, 1, 3333),
        (3, 2, -1, -3333),
    ],
)
def test_change_against_previous_window(
    previous: int, current: int, change: int, change_bp: int | None
) -> None:
    entries = [_on("2025-12-15")] * previous + [_on("2026-01-31")] * current
    trend = _trend(entries, days=30)
    assert trend["previous_total"] == previous
    assert trend["total"] == current
    assert trend["change"] == change
    assert trend["change_bp"] == change_bp


# ---------------------------------------------------------------------------
# Pure aggregation: grouping arithmetic
# ---------------------------------------------------------------------------


def _mixed_entries() -> list[dict[str, object]]:
    """A hand-counted mixture across days, codes, kinds, commands."""
    return [
        # In window (Jan 2..31): 9 entries, 3 crashes.
        _on("2026-01-02"),
        _on("2026-01-02"),
        _on("2026-01-02", code="internal_error", kind="crash", command="site list"),
        _on("2026-01-10", code="asset_not_found", command="asset show"),
        _on("2026-01-10", code="asset_not_found", command="asset show"),
        _on("2026-01-10", code="internal_error", kind="crash", command="asset show"),
        _on("2026-01-10", code="internal_error", kind="crash", command="site list"),
        _on("2026-01-31", code="validation_failed", command="site add"),
        _on("2026-01-31"),
        # Previous window (Dec 3..Jan 1): 2 entries, 1 crash.
        _on("2025-12-25"),
        _on("2026-01-01", code="internal_error", kind="crash"),
        # Older, after, undated: one each.
        _on("2025-11-01"),
        _on("2026-02-14"),
        _entry("not-a-timestamp"),
    ]


def test_grouping_arithmetic_over_mixed_entries() -> None:
    entries = _mixed_entries()
    trend = _trend(entries, days=30, corrupt_lines=2)
    assert trend["total"] == 9
    assert trend["crashes"] == 3
    assert trend["crash_share_bp"] == 3333
    assert trend["by_code"] == {
        "site_not_found": 3,
        "internal_error": 3,
        "asset_not_found": 2,
        "validation_failed": 1,
    }
    assert trend["by_kind"] == {"error": 6, "crash": 3}
    assert trend["by_command"] == {
        "site show": 3,
        "site list": 2,
        "asset show": 3,
        "site add": 1,
    }
    assert trend["top_code"] == {"code": "site_not_found", "count": 3, "share_bp": 3333}
    assert trend["active_days"] == 3
    assert trend["quiet_days"] == 27
    assert trend["crash_days"] == 2
    assert trend["last_crash_day"] == "2026-01-10"
    assert trend["busiest_day"] == {"date": "2026-01-10", "total": 4, "crashes": 2}
    assert trend["previous_total"] == 2
    assert trend["previous_crashes"] == 1
    assert trend["change"] == 7
    assert trend["change_bp"] == 35000
    assert trend["corrupt_lines"] == 2
    # Every entry accounted for exactly once.
    assert trend["entries_total"] == len(entries)
    assert (
        trend["total"] + trend["before_window"] + trend["after_window"] + trend["undated"]
        == trend["entries_total"]
    )
    assert trend["before_window"] == 3
    assert trend["older_than_previous"] == 1
    assert trend["after_window"] == 1
    assert trend["undated"] == 1
    # The breakdowns and the series agree with each other.
    assert sum(row["total"] for row in trend["by_day"]) == trend["total"]
    assert sum(row["crashes"] for row in trend["by_day"]) == trend["crashes"]
    assert sum(trend["by_code"].values()) == trend["total"]
    assert sum(trend["by_kind"].values()) == trend["total"]
    assert sum(trend["by_command"].values()) == trend["total"]
    for row in trend["by_day"]:
        assert sum(row["by_code"].values()) == row["total"]
        assert sum(row["by_kind"].values()) == row["total"]
        assert row["crashes"] == row["by_kind"].get("crash", 0)


def test_by_day_rows_carry_their_own_breakdowns() -> None:
    trend = _trend(_mixed_entries(), days=30)
    by_date = {row["date"]: row for row in trend["by_day"]}
    assert by_date["2026-01-02"]["by_code"] == {"site_not_found": 2, "internal_error": 1}
    assert by_date["2026-01-02"]["by_kind"] == {"error": 2, "crash": 1}
    assert by_date["2026-01-02"]["crash_share_bp"] == 3333
    assert by_date["2026-01-10"]["total"] == 4
    assert by_date["2026-01-10"]["crash_share_bp"] == 5000
    assert by_date["2026-01-31"]["by_code"] == {"validation_failed": 1, "site_not_found": 1}
    assert by_date["2026-01-15"]["total"] == 0
    assert by_date["2026-01-15"]["by_code"] == {}


def test_by_code_is_most_frequent_first() -> None:
    entries = (
        [_on("2026-01-31", code="rare")]
        + [_on("2026-01-31", code="common")] * 3
        + [_on("2026-01-31", code="mid")] * 2
    )
    trend = _trend(entries, days=7)
    assert list(trend["by_code"]) == ["common", "mid", "rare"]
    assert trend["top_code"] == {"code": "common", "count": 3, "share_bp": 5000}


def test_entry_order_does_not_change_the_aggregate() -> None:
    entries = _mixed_entries()
    forward = _trend(entries, days=30)
    backward = _trend(list(reversed(entries)), days=30)
    for key in ("total", "crashes", "by_kind", "busiest_day", "previous_total", "undated"):
        assert forward[key] == backward[key], key
    assert [row["total"] for row in forward["by_day"]] == [
        row["total"] for row in backward["by_day"]
    ]


def test_aggregation_is_pure_and_repeatable() -> None:
    entries = _mixed_entries()
    snapshot = copy.deepcopy(entries)
    first = _trend(entries, days=30)
    second = _trend(entries, days=30)
    assert entries == snapshot
    assert first == second


@pytest.mark.parametrize(
    ("crashes", "total", "share_bp"),
    [
        (0, 5, 0),
        (5, 5, 10000),
        (1, 3, 3333),
        (2, 3, 6667),
        (1, 8, 1250),
        (1, 16, 625),
        (1, 160, 63),  # 62.5 bp rounds half-up, not to even
        (3, 160, 188),
    ],
)
def test_crash_share_basis_points(crashes: int, total: int, share_bp: int) -> None:
    entries = [_on(AS_OF, kind="crash")] * crashes + [_on(AS_OF)] * (total - crashes)
    trend = _trend(entries, days=1)
    assert trend["crashes"] == crashes
    assert trend["crash_share_bp"] == share_bp


def test_busiest_day_tie_names_the_earliest() -> None:
    entries = [_on("2026-01-05")] * 2 + [_on("2026-01-20", kind="crash")] * 2
    trend = _trend(entries, days=30)
    assert trend["busiest_day"] == {"date": "2026-01-05", "total": 2, "crashes": 0}


def test_quiet_streaks() -> None:
    # Totals per day over 8 days: 0 0 1 0 0 0 2 0
    entries = [_on("2026-01-26")] + [_on("2026-01-30")] * 2
    trend = _trend(entries, days=8)
    assert [row["total"] for row in trend["by_day"]] == [0, 0, 1, 0, 0, 0, 2, 0]
    assert trend["active_days"] == 2
    assert trend["quiet_days"] == 6
    assert trend["trailing_quiet_days"] == 1
    assert trend["longest_quiet_streak_days"] == 3
    # Activity on as_of itself ends the trailing streak.
    trend = _trend([*entries, _on(AS_OF)], days=8)
    assert trend["trailing_quiet_days"] == 0
    assert trend["longest_quiet_streak_days"] == 3


def test_missing_and_odd_fields_bucket_under_empty_strings() -> None:
    # read_entries guarantees an "error" key, but kind/command may
    # be absent in a hand-edited line; summarize() stringifies the
    # same way, so the trend agrees with the summary's buckets.
    entries = [
        {"ts": "2026-01-31T00:00:00Z"},
        _on(AS_OF, kind="Crash"),  # kind match is exact, not folded
        _on(AS_OF, kind="crash"),
    ]
    trend = _trend(entries, days=1)
    assert trend["total"] == 3
    assert trend["crashes"] == 1
    assert trend["by_code"] == {"": 1, "site_not_found": 2}
    assert trend["by_kind"] == {"": 1, "Crash": 1, "crash": 1}
    assert trend["by_command"] == {"": 1, "site show": 2}


# ---------------------------------------------------------------------------
# Pure aggregation: timestamp tolerance
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "ts",
    [
        None,
        "",
        "   ",
        "not-a-timestamp",
        "2026-13-01T00:00:00Z",  # month 13
        "2026-02-30",  # February 30th
        "2026-01-31T12:00:00",  # naive: timezone nobody recorded
        "31/01/2026",
        1767225600,  # epoch seconds are not the log's format
        1767225600.0,
        True,
        ["2026-01-31"],
        {"day": "2026-01-31"},
    ],
)
def test_unparseable_ts_is_undated_not_fatal(ts: object) -> None:
    trend = _trend([_entry(ts), _on(AS_OF)], days=30)
    assert trend["undated"] == 1
    assert trend["total"] == 1
    assert trend["entries_total"] == 2


def test_missing_ts_key_is_undated() -> None:
    trend = _trend([{"error": "site_not_found", "kind": "crash"}], days=30)
    assert trend["undated"] == 1
    assert trend["total"] == 0
    # An undated crash is not a crash in the window.
    assert trend["crashes"] == 0


@pytest.mark.parametrize(
    ("ts", "bucket"),
    [
        ("2026-01-31T12:00:00.000Z", "2026-01-31"),  # the written format
        ("2026-01-31T23:59:59.999Z", "2026-01-31"),
        ("2026-01-31T00:00:00Z", "2026-01-31"),
        ("2026-01-31", "2026-01-31"),  # bare date, hand-edited
        (" 2026-01-31T12:00:00Z ", "2026-01-31"),  # surrounding space
        # Offsets convert to UTC before bucketing: these two are
        # the same instant seen from either side of midnight.
        ("2026-02-01T01:30:00+02:00", "2026-01-31"),
        ("2026-01-31T23:30:00-02:00", "2026-02-01"),
        ("2026-01-31T01:30:00+02:00", "2026-01-30"),
    ],
)
def test_ts_forms_bucket_by_utc_day(ts: str, bucket: str) -> None:
    trend = _trend([_entry(ts)], days=3, as_of="2026-02-01")
    assert trend["undated"] == 0
    assert trend["total"] == 1
    by_date = {row["date"]: row["total"] for row in trend["by_day"]}
    assert by_date[bucket] == 1


# ---------------------------------------------------------------------------
# Pure aggregation: validation and calendar edges
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("days", [0, -1, -30])
def test_non_positive_days_refused(days: int) -> None:
    with pytest.raises(ValidationError) as caught:
        _trend([], days=days)
    assert caught.value.code == "non_positive_value"


def test_days_above_the_cap_refused() -> None:
    with pytest.raises(ValidationError) as caught:
        _trend([], days=error_log.MAX_TREND_DAYS + 1)
    assert caught.value.code == "days_out_of_range"


def test_days_at_the_cap_is_accepted() -> None:
    trend = _trend([], days=error_log.MAX_TREND_DAYS)
    assert len(trend["by_day"]) == error_log.MAX_TREND_DAYS
    assert trend["quiet_days"] == error_log.MAX_TREND_DAYS


def test_negative_corrupt_count_refused() -> None:
    with pytest.raises(ValidationError) as caught:
        _trend([], days=30, corrupt_lines=-1)
    assert caught.value.code == "negative_value"


@pytest.mark.parametrize("as_of", ["garbage", "2026-13-01", "2026-01-31T12:00:00Z", "31-01-2026"])
def test_bad_as_of_refused(as_of: str) -> None:
    with pytest.raises(ValidationError) as caught:
        error_log.trend_entries([], days=30, as_of=as_of)
    assert caught.value.code == "bad_date"


def test_window_reaching_before_year_one_is_a_typed_refusal() -> None:
    with pytest.raises(ValidationError) as caught:
        error_log.trend_entries([], days=10, as_of="0001-01-05")
    assert caught.value.code == "out_of_range"


def test_window_starting_at_year_one_clamps_the_previous_window() -> None:
    entries = [_on("0001-01-01"), _on("0001-01-10", kind="crash")]
    trend = error_log.trend_entries(entries, days=10, as_of="0001-01-10")
    assert trend["window_start"] == "0001-01-01"
    assert trend["total"] == 2
    assert trend["crashes"] == 1
    # Nothing can precede the window, so the previous window is
    # empty rather than an overflow.
    assert trend["previous_total"] == 0
    assert trend["previous_window_end"] is None
    assert trend["before_window"] == 0


def test_window_ending_at_the_last_representable_day() -> None:
    trend = error_log.trend_entries([_on("9999-12-31")], days=2, as_of="9999-12-31")
    assert trend["window_start"] == "9999-12-30"
    assert trend["total"] == 1
    assert trend["after_window"] == 0


def test_default_as_of_is_today_utc() -> None:
    before = datetime.now(timezone.utc).date().isoformat()
    trend = error_log.trend_entries([], days=7)
    after = datetime.now(timezone.utc).date().isoformat()
    assert trend["as_of"] in (before, after)
    assert trend["days"] == 7


def test_default_days_is_thirty() -> None:
    trend = error_log.trend_entries([], as_of=AS_OF)
    assert trend["days"] == 30 == error_log.DEFAULT_TREND_DAYS


# ---------------------------------------------------------------------------
# Directory wrapper: corrupt lines and missing logs
# ---------------------------------------------------------------------------


def test_trend_of_missing_directory_is_empty(tmp_path: Path) -> None:
    trend = error_log.trend(tmp_path / "never-written", days=30, as_of=AS_OF)
    assert trend["total"] == 0
    assert trend["corrupt_lines"] == 0
    assert trend["log_file"] == str(tmp_path / "never-written" / "errors.jsonl")


def test_trend_directory_counts_corrupt_lines_separately(tmp_path: Path) -> None:
    lines = [
        json.dumps(_on(AS_OF)),
        "{not json",
        json.dumps({"no_error_field": True}),
        "",
        json.dumps(_on(AS_OF, code="internal_error", kind="crash")),
        json.dumps(_entry("garbage-ts")),
    ]
    error_log.log_path(tmp_path).write_text("\n".join(lines) + "\n", encoding="utf-8")
    trend = error_log.trend(tmp_path, days=30, as_of=AS_OF)
    assert trend["corrupt_lines"] == 2
    assert trend["entries_total"] == 3
    assert trend["total"] == 2
    assert trend["crashes"] == 1
    assert trend["undated"] == 1
    assert trend["log_file"] == str(error_log.log_path(tmp_path))


def test_trend_directory_tolerates_non_utf8_bytes(tmp_path: Path) -> None:
    error_log.log_path(tmp_path).write_bytes(
        b'\xff\xfe torn\n{"error": "site_not_found", "ts": "2026-01-31T00:00:00Z"}\n'
    )
    trend = error_log.trend(tmp_path, days=30, as_of=AS_OF)
    assert trend["corrupt_lines"] == 1
    assert trend["total"] == 1


# ---------------------------------------------------------------------------
# CLI end to end
# ---------------------------------------------------------------------------


def _log_dir(db_path: Path) -> Path:
    return db_path.with_name(db_path.name + ".errors")


def _seed_log(db_path: Path, entries: list[dict[str, object]]) -> Path:
    """Append crafted entries where the failure funnel writes."""
    directory = _log_dir(db_path)
    directory.mkdir(parents=True, exist_ok=True)
    for index, entry in enumerate(entries):
        report = {"report_id": f"trend-{index}", "actor": "ops.lead", **entry}
        assert error_log.append_error(directory, report, f"r{index}.json")
    return directory


def test_cli_trend_empty_log_answers_zero(seeded: Runner, db_path: Path) -> None:
    status, payload, _ = seeded("errors", "trend", "--days", "30", "--as-of", AS_OF)
    assert status == 0
    trend = payload["error_trend"]  # type: ignore[index]
    assert trend["total"] == 0
    assert trend["crashes"] == 0
    assert trend["window_start"] == "2026-01-02"
    assert trend["log_file"] == str(_log_dir(db_path) / "errors.jsonl")
    status, _, text = seeded("errors", "trend", "--days", "30", "--as-of", AS_OF, as_json=False)
    assert status == 0
    assert "0 errors (0 crashes, no entries) in 30 days 2026-01-02..2026-01-31" in text
    assert "previous 30 days: 0 (0 crashes), change +0 (n/a)" in text


def test_cli_trend_crash_in_window_exits_one(seeded: Runner, db_path: Path) -> None:
    _seed_log(
        db_path,
        [
            _on("2026-01-30"),
            _on("2026-01-30"),
            _on("2026-01-31", code="internal_error", kind="crash", command="site list"),
            _entry("garbage-ts"),
        ],
    )
    status, payload, _ = seeded("errors", "trend", "--days", "7", "--as-of", AS_OF)
    assert status == 1
    trend = payload["error_trend"]  # type: ignore[index]
    assert trend["total"] == 3
    assert trend["crashes"] == 1
    assert trend["crash_share_bp"] == 3333
    assert trend["by_code"] == {"site_not_found": 2, "internal_error": 1}
    assert trend["by_kind"] == {"error": 2, "crash": 1}
    assert trend["busiest_day"] == {"date": "2026-01-30", "total": 2, "crashes": 0}
    assert trend["undated"] == 1
    status, _, text = seeded("errors", "trend", "--days", "7", "--as-of", AS_OF, as_json=False)
    assert status == 1
    assert "3 errors (1 crashes, 33.3% crashes) in 7 days 2026-01-25..2026-01-31" in text
    assert "busiest 2026-01-30: 2 (0 crashes), 2 active days, 5 quiet" in text
    assert "site_not_found: 2" in text
    assert "2026-01-31: 1 (1 crashes) internal_error 1" in text
    assert "undated 1, corrupt_lines 0 (counted, not bucketed)" in text
    # Quiet days are in the JSON series, not spelled out in text.
    assert "2026-01-25:" not in text


def test_cli_trend_typed_refusals_alone_exit_zero(seeded: Runner, db_path: Path) -> None:
    _seed_log(db_path, [_on(AS_OF), _on(AS_OF, code="asset_not_found")])
    status, payload, _ = seeded("errors", "trend", "--as-of", AS_OF)
    assert status == 0
    assert payload["error_trend"]["total"] == 2  # type: ignore[index]
    assert payload["error_trend"]["days"] == 30  # type: ignore[index]


def test_cli_trend_crash_that_aged_out_stops_alerting(seeded: Runner, db_path: Path) -> None:
    # The distinction from `errors summary`: summary keeps
    # alerting on any crash on record, trend only on crashes
    # inside its window, so a wrapper polling trend goes quiet
    # again once the crash ages out.
    _seed_log(
        db_path,
        [
            _on("2025-12-01", code="internal_error", kind="crash"),
            _on(AS_OF),
        ],
    )
    status, payload, _ = seeded("errors", "trend", "--days", "30", "--as-of", AS_OF)
    assert status == 0
    trend = payload["error_trend"]  # type: ignore[index]
    assert trend["crashes"] == 0
    assert trend["before_window"] == 1
    status, payload, _ = seeded("errors", "summary")
    assert status == 1
    assert payload["error_summary"]["crashes"] == 1  # type: ignore[index]


def test_cli_trend_crash_after_as_of_does_not_alert(seeded: Runner, db_path: Path) -> None:
    _seed_log(db_path, [_on("2026-02-10", code="internal_error", kind="crash")])
    status, payload, _ = seeded("errors", "trend", "--days", "30", "--as-of", AS_OF)
    assert status == 0
    trend = payload["error_trend"]  # type: ignore[index]
    assert trend["total"] == 0
    assert trend["after_window"] == 1


def test_cli_trend_undated_crash_does_not_alert(seeded: Runner, db_path: Path) -> None:
    _seed_log(db_path, [_entry("whenever", code="internal_error", kind="crash")])
    status, payload, _ = seeded("errors", "trend", "--as-of", AS_OF)
    assert status == 0
    trend = payload["error_trend"]  # type: ignore[index]
    assert trend["undated"] == 1
    assert trend["crashes"] == 0


def test_cli_trend_days_flag_moves_the_window(seeded: Runner, db_path: Path) -> None:
    _seed_log(db_path, [_on("2026-01-10"), _on(AS_OF)])
    status, payload, _ = seeded("errors", "trend", "--days", "7", "--as-of", AS_OF)
    assert status == 0
    assert payload["error_trend"]["total"] == 1  # type: ignore[index]
    assert payload["error_trend"]["previous_total"] == 0  # type: ignore[index]
    status, payload, _ = seeded("errors", "trend", "--days", "30", "--as-of", AS_OF)
    assert payload["error_trend"]["total"] == 2  # type: ignore[index]
    status, payload, _ = seeded("errors", "trend", "--days", "1", "--as-of", AS_OF)
    trend = payload["error_trend"]  # type: ignore[index]
    assert trend["total"] == 1
    assert len(trend["by_day"]) == 1


def test_cli_trend_defaults_cover_a_real_failure_today(seeded: Runner) -> None:
    status, _, _ = seeded("site", "show", "NOPE-01")
    assert status == 1
    before = datetime.now(timezone.utc).date().isoformat()
    status, payload, _ = seeded("errors", "trend")
    after = datetime.now(timezone.utc).date().isoformat()
    assert status == 0  # a typed refusal, not a crash
    trend = payload["error_trend"]  # type: ignore[index]
    assert trend["days"] == 30
    assert trend["as_of"] in (before, after)
    assert trend["total"] == 1
    assert trend["by_code"] == {"site_not_found": 1}
    assert trend["last_active_day"] in (before, after)


def test_cli_trend_real_crash_report_alerts(seeded: Runner, db_path: Path) -> None:
    error_reports.write_error_report(
        command="site list",
        actor="ops.lead",
        request_id="trend-crash",
        error_code="internal_error",
        message="boom",
        exit_status=2,
        started=time.monotonic(),
        db_path=db_path,
        exc=RuntimeError("boom"),
    )
    status, payload, _ = seeded("errors", "trend")
    assert status == 1
    trend = payload["error_trend"]  # type: ignore[index]
    assert trend["crashes"] == 1
    assert trend["crash_share_bp"] == 10000
    assert trend["by_kind"] == {"crash": 1}


def test_cli_trend_corrupt_lines_counted_not_fatal(seeded: Runner, db_path: Path) -> None:
    directory = _seed_log(db_path, [_on(AS_OF)])
    with error_log.log_path(directory).open("a", encoding="utf-8") as handle:
        handle.write("{torn\n")
        handle.write(json.dumps({"no_error_field": True}) + "\n")
    status, payload, text = seeded("errors", "trend", "--as-of", AS_OF, as_json=False)
    assert status == 0
    assert "undated 0, corrupt_lines 2 (counted, not bucketed)" in text
    status, payload, _ = seeded("errors", "trend", "--as-of", AS_OF)
    assert payload["error_trend"]["corrupt_lines"] == 2  # type: ignore[index]
    assert payload["error_trend"]["total"] == 1  # type: ignore[index]


def test_cli_trend_is_read_only(seeded: Runner, db_path: Path) -> None:
    directory = _seed_log(
        db_path,
        [_on(AS_OF), _on(AS_OF, code="internal_error", kind="crash")],
    )
    log_file = error_log.log_path(directory)
    before = log_file.read_bytes()
    # Even the exit-1 negative answer appends nothing: it is an
    # answer, not a failed command for the funnel to record.
    assert seeded("errors", "trend", "--as-of", AS_OF)[0] == 1
    assert seeded("errors", "trend", "--as-of", AS_OF, as_json=False)[0] == 1
    assert log_file.read_bytes() == before
    entries, corrupt = error_log.read_entries(directory)
    assert len(entries) == 2
    assert corrupt == 0


@pytest.mark.parametrize(
    ("argv", "code"),
    [
        (("errors", "trend", "--days", "0"), "non_positive_value"),
        (("errors", "trend", "--days=-3"), "non_positive_value"),
        (("errors", "trend", "--days", "3661"), "days_out_of_range"),
        (("errors", "trend", "--as-of", "garbage"), "bad_date"),
        (("errors", "trend", "--as-of", "2026-02-30"), "bad_date"),
        (("errors", "trend", "--days", "10", "--as-of", "0001-01-05"), "out_of_range"),
    ],
)
def test_cli_trend_refuses_unusable_input(seeded: Runner, argv: tuple[str, ...], code: str) -> None:
    status, payload, _ = seeded(*argv)
    assert status == 2
    assert payload["error"] == code  # type: ignore[index]


def test_cli_trend_non_numeric_days_is_an_argparse_refusal(seeded: Runner) -> None:
    with pytest.raises(SystemExit) as caught:
        seeded("errors", "trend", "--days", "many")
    assert caught.value.code == 2


def test_cli_trend_needs_no_actor(db_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # A read: no --actor, no writer role demanded.
    from solvara.cli import main

    status = main(["--db", str(db_path), "--json", "errors", "trend", "--as-of", AS_OF])
    assert status == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["error_trend"]["total"] == 0


def test_errors_trend_is_a_documented_read_leaf() -> None:
    assert_cli_surface(set(), {"errors trend"})


def test_trend_agrees_with_summary_when_window_covers_the_log(tmp_path: Path) -> None:
    # Same log, two views: with a window covering every dated
    # entry, trend totals must reconcile with summarize() once
    # the undated entries (which summary counts and trend cannot
    # bucket) are accounted for.
    entries = _mixed_entries()
    for index, entry in enumerate(entries):
        report = {"report_id": f"agree-{index}", **entry}
        assert error_log.append_error(tmp_path, report, f"r{index}.json")
    summary = error_log.summarize(tmp_path)
    trend = error_log.trend(tmp_path, days=400, as_of="2026-02-28")
    assert trend["entries_total"] == summary["total"]
    assert trend["total"] + trend["undated"] == summary["total"]
    assert trend["crashes"] == summary["crashes"]
    assert trend["corrupt_lines"] == summary["corrupt_lines"]
    for code, count in trend["by_code"].items():
        assert summary["by_code"][code] >= count
    assert sum(trend["by_code"].values()) == trend["total"]


def test_generated_log_matches_an_independent_recount() -> None:
    # Deterministic pseudo-varied log over 90 days; the expected
    # numbers are recounted here with plain loops, not by calling
    # the aggregation twice.
    codes = ["site_not_found", "asset_not_found", "internal_error", "validation_failed"]
    entries: list[dict[str, object]] = []
    for index in range(400):
        day_offset = (index * 37) % 90  # 0..89 days before as_of, scrambled
        month_day = 31 - day_offset
        if month_day >= 1:
            day = f"2026-01-{month_day:02d}"
        elif month_day >= -30:
            day = f"2025-12-{month_day + 31:02d}"
        else:
            day = f"2025-11-{month_day + 61:02d}"
        entries.append(
            _on(
                day,
                code=codes[index % len(codes)],
                kind="crash" if index % 7 == 0 else "error",
                command=f"cmd {index % 5}",
            )
        )
    trend = _trend(entries, days=30)
    in_window = [e for e in entries if "2026-01-02" <= str(e["ts"])[:10] <= AS_OF]
    previous = [e for e in entries if "2025-12-03" <= str(e["ts"])[:10] <= "2026-01-01"]
    assert trend["total"] == len(in_window)
    assert trend["previous_total"] == len(previous)
    assert trend["crashes"] == sum(1 for e in in_window if e["kind"] == "crash")
    assert trend["previous_crashes"] == sum(1 for e in previous if e["kind"] == "crash")
    for code in codes:
        assert trend["by_code"].get(code, 0) == sum(1 for e in in_window if e["error"] == code)
    for row in trend["by_day"]:
        assert row["total"] == sum(1 for e in in_window if str(e["ts"])[:10] == row["date"])
    assert trend["total"] + trend["before_window"] + trend["after_window"] + trend["undated"] == 400
    assert trend["after_window"] == 0
    assert trend["undated"] == 0


@pytest.mark.parametrize("days", [1, 2, 7, 14, 30, 31, 60, 90, 365])
def test_accounting_identity_holds_at_every_window_length(days: int) -> None:
    entries = _mixed_entries()
    trend = _trend(entries, days=days)
    assert len(trend["by_day"]) == days
    assert (
        trend["total"] + trend["before_window"] + trend["after_window"] + trend["undated"]
        == trend["entries_total"]
    )
    assert trend["active_days"] + trend["quiet_days"] == days
    assert sum(row["total"] for row in trend["by_day"]) == trend["total"]
    assert trend["older_than_previous"] == trend["before_window"] - trend["previous_total"]
    assert trend["older_than_previous"] >= 0


def test_cli_trend_text_reports_previous_window_change(seeded: Runner, db_path: Path) -> None:
    _seed_log(
        db_path,
        [_on("2026-01-01")] * 4 + [_on(AS_OF)] * 6,
    )
    status, _, text = seeded("errors", "trend", "--days", "30", "--as-of", AS_OF, as_json=False)
    assert status == 0
    assert "previous 30 days: 4 (0 crashes), change +2 (+50.0%)" in text
    status, payload, _ = seeded("errors", "trend", "--days", "30", "--as-of", AS_OF)
    trend = payload["error_trend"]  # type: ignore[index]
    assert trend["previous_window_start"] == "2025-12-03"
    assert trend["previous_window_end"] == "2026-01-01"
    assert trend["change_bp"] == 5000


def test_cli_trend_reads_the_configured_error_report_dir(
    db_path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The trend reads exactly where the failure funnel writes:
    # an explicit --error-report-dir wins over <db>.errors, so a
    # wrapper that relocated the reports still polls the right log.
    from solvara.cli import main

    custom = tmp_path / "elsewhere"
    custom.mkdir()
    report = {"report_id": "custom-1", **_on(AS_OF, kind="crash", code="internal_error")}
    assert error_log.append_error(custom, report, "r.json")
    status = main(
        [
            "--db",
            str(db_path),
            "--json",
            "--error-report-dir",
            str(custom),
            "errors",
            "trend",
            "--as-of",
            AS_OF,
        ]
    )
    assert status == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["error_trend"]["crashes"] == 1
    assert payload["error_trend"]["log_file"] == str(custom / "errors.jsonl")
    # Without the flag the same database has no log beside it.
    status = main(["--db", str(db_path), "--json", "errors", "trend", "--as-of", AS_OF])
    assert status == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["error_trend"]["total"] == 0


def test_cli_trend_help_names_its_options() -> None:
    from solvara.cli import build_parser

    parser = build_parser()
    subparsers = [
        action
        for action in parser._actions
        if hasattr(action, "choices") and action.choices and "errors" in action.choices
    ]
    assert len(subparsers) == 1
    errors_parser = subparsers[0].choices["errors"]
    help_text = " ".join(errors_parser.format_help().split())
    assert "trend" in help_text
    assert "exit 1 if crashes in window" in help_text
