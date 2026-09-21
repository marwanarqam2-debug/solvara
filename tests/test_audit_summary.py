"""``audit summary``: windowed audit-log aggregation via the CLI.

Entries are seeded by real mutating commands (site/asset adds and
status changes) with the audit clock pinned per command, so the
window, grouping and busiest-day arithmetic is checked against
entries the tool itself wrote, at known instants:

- 2026-03-01 09:00 ops.lead  site.add     SITE-01
- 2026-03-01 10:00 ops.lead  asset.add    PV-01
- 2026-03-02 09:00 ops.two   asset.status PV-01
- 2026-03-02 11:00 ops.two   asset.add    PV-02
- 2026-03-03 09:00 hr.lead   site.status  SITE-01
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from solvara.cli import main
from tests.conftest import Runner, assert_cli_surface, ok

MARCH = "--from 2026-03-01T00:00:00Z --to 2026-04-01T00:00:00Z"


class Clock:
    """Mutable audit stamp; ``store.audit`` reads it via now_stamp."""

    def __init__(self) -> None:
        self.stamp = "2026-03-01T09:00:00Z"


def pin_clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    pinned = Clock()
    monkeypatch.setattr("solvara.store.now_stamp", lambda: pinned.stamp)
    return pinned


@pytest.fixture()
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    return pin_clock(monkeypatch)


def seed(run: Runner, clock: Clock) -> None:
    """Five audit entries over three days, three actors, two entities."""
    clock.stamp = "2026-03-01T09:00:00Z"
    ok(run, "site add SITE-01 --name North --kind solar --grid-limit-kw 100")
    clock.stamp = "2026-03-01T10:00:00Z"
    ok(run, "asset add PV-01 --site SITE-01 --kind solar_array --name A --rated-kw 50")
    clock.stamp = "2026-03-02T09:00:00Z"
    ok(run, "asset status PV-01 installed", actor="ops.two")
    clock.stamp = "2026-03-02T11:00:00Z"
    ok(
        run,
        "asset add PV-02 --site SITE-01 --kind solar_array --name B --rated-kw 60",
        actor="ops.two",
    )
    clock.stamp = "2026-03-03T09:00:00Z"
    ok(run, "site status SITE-01 commissioning", actor="hr.lead")


def summary(run: Runner, args: str = MARCH) -> dict:  # type: ignore[type-arg]
    return ok(run, f"audit summary {args}")["audit_summary"]


def counts(items: list[dict]) -> dict[str, int]:  # type: ignore[type-arg]
    return {item["name"]: item["count"] for item in items}


def test_grouping_arithmetic_over_the_whole_window(run: Runner, clock: Clock) -> None:
    seed(run, clock)
    report = summary(run)
    assert report["from"] == "2026-03-01T00:00:00Z"
    assert report["to"] == "2026-04-01T00:00:00Z"
    assert report["days"] is None and report["as_of"] is None
    assert report["entity"] is None and report["code"] is None
    assert report["total"] == 5
    assert report["distinct_actors"] == 3
    assert report["distinct_actions"] == 4
    assert report["distinct_entities"] == 2
    assert report["distinct_entity_codes"] == 3
    assert report["active_days"] == 3
    assert counts(report["by_actor"]) == {"ops.lead": 2, "ops.two": 2, "hr.lead": 1}
    assert counts(report["by_action"]) == {
        "asset.add": 2,
        "asset.status": 1,
        "site.add": 1,
        "site.status": 1,
    }
    assert counts(report["by_entity"]) == {"asset": 3, "site": 2}
    # Every grouping partitions the total exactly.
    for dimension in ("by_actor", "by_action", "by_entity", "by_day"):
        assert sum(item["count"] for item in report[dimension]) == report["total"], dimension
    # Sorted by count descending, then name ascending on ties.
    assert [item["name"] for item in report["by_actor"]] == ["ops.lead", "ops.two", "hr.lead"]
    assert [item["name"] for item in report["by_action"]] == [
        "asset.add",
        "asset.status",
        "site.add",
        "site.status",
    ]
    assert [item["name"] for item in report["by_entity"]] == ["asset", "site"]
    # Shares are exact basis points of the window total here.
    shares = {item["name"]: item["share_bp"] for item in report["by_actor"]}
    assert shares == {"ops.lead": 4000, "ops.two": 4000, "hr.lead": 2000}
    assert sum(item["share_bp"] for item in report["by_entity"]) == 10000


def test_by_day_busiest_and_first_last_entries(run: Runner, clock: Clock) -> None:
    seed(run, clock)
    report = summary(run)
    assert report["by_day"] == [
        {"day": "2026-03-01", "count": 2, "share_bp": 4000},
        {"day": "2026-03-02", "count": 2, "share_bp": 4000},
        {"day": "2026-03-03", "count": 1, "share_bp": 2000},
    ]
    # 03-01 and 03-02 tie at two entries; the earliest day wins.
    assert report["busiest_day"] == {"day": "2026-03-01", "count": 2}
    assert report["first_at"] == "2026-03-01T09:00:00Z"
    assert report["last_at"] == "2026-03-03T09:00:00Z"
    first = report["first_entry"]
    assert first["actor"] == "ops.lead" and first["action"] == "site.add"
    assert first["entity"] == "site" and first["entity_code"] == "SITE-01"
    assert first["at"] == report["first_at"]
    last = report["last_entry"]
    assert last["actor"] == "hr.lead" and last["action"] == "site.status"
    assert last["entity"] == "site" and last["entity_code"] == "SITE-01"
    assert last["at"] == report["last_at"]
    assert last["id"] > first["id"]


def test_instant_window_is_half_open(run: Runner, clock: Clock) -> None:
    seed(run, clock)
    # An entry exactly at --from belongs to the window; one exactly
    # at --to belongs to the next. 10:00 on 03-01 is the asset add,
    # 09:00 on 03-02 the asset status.
    report = summary(run, "--from 2026-03-01T10:00:00Z --to 2026-03-02T09:00:00Z")
    assert report["total"] == 1
    assert report["first_entry"]["action"] == "asset.add"
    assert report["last_entry"]["action"] == "asset.add"
    # A one-second window around a single entry captures only it.
    report = summary(run, "--from 2026-03-02T09:00:00Z --to 2026-03-02T09:00:01Z")
    assert report["total"] == 1
    assert counts(report["by_actor"]) == {"ops.two": 1}
    # The window after the last entry is empty, not an error.
    report = summary(run, "--from 2026-03-03T09:00:01Z --to 2026-03-04T00:00:00Z")
    assert report["total"] == 0
    # Offsets are honoured: 12:00+02:00 is 10:00Z, the asset add.
    report = summary(run, "--from 2026-03-01T12:00:00+02:00 --to 2026-03-01T13:00:00+02:00")
    assert report["from"] == "2026-03-01T10:00:00Z"
    assert report["total"] == 1


@pytest.mark.parametrize(
    ("args", "total", "busiest"),
    [
        ("--days 1 --as-of 2026-03-01", 2, {"day": "2026-03-01", "count": 2}),
        ("--days 1 --as-of 2026-03-02", 2, {"day": "2026-03-02", "count": 2}),
        ("--days 2 --as-of 2026-03-02", 4, {"day": "2026-03-01", "count": 2}),
        ("--days 3 --as-of 2026-03-03", 5, {"day": "2026-03-01", "count": 2}),
        ("--days 30 --as-of 2026-03-03", 5, {"day": "2026-03-01", "count": 2}),
        ("--days 1 --as-of 2026-03-04", 0, None),
        ("--days 2 --as-of 2026-03-05", 0, None),
    ],
)
def test_days_window_is_calendar_days_ending_on_as_of(
    run: Runner,
    clock: Clock,
    args: str,
    total: int,
    busiest: dict | None,  # type: ignore[type-arg]
) -> None:
    seed(run, clock)
    report = summary(run, args)
    assert report["total"] == total
    assert report["busiest_day"] == busiest
    assert report["as_of"] == args.rsplit(" ", 1)[-1]


def test_days_window_bounds_are_midnight_utc(run: Runner, clock: Clock) -> None:
    seed(run, clock)
    report = summary(run, "--days 2 --as-of 2026-03-02")
    assert report["days"] == 2
    assert report["from"] == "2026-03-01T00:00:00Z"
    assert report["to"] == "2026-03-03T00:00:00Z"
    # --as-of alone still uses the 30-day default length.
    report = summary(run, "--as-of 2026-03-03")
    assert report["days"] == 30
    assert report["from"] == "2026-02-02T00:00:00Z"
    assert report["to"] == "2026-03-04T00:00:00Z"
    assert report["total"] == 5


def test_default_window_is_thirty_days_ending_today(
    run: Runner, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(run, clock)
    monkeypatch.setattr("solvara.audit_summary.date_or_today", lambda text, field: date(2026, 3, 3))
    report = ok(run, "audit summary")["audit_summary"]
    assert report["days"] == 30 and report["as_of"] == "2026-03-03"
    assert report["total"] == 5


def test_empty_log_and_empty_window(run: Runner, clock: Clock) -> None:
    # Nothing seeded at all: a clean zero report, exit 0.
    status, payload, _ = run("audit", "summary", "--days", "7", "--as-of", "2026-03-03")
    assert status == 0
    report = payload["audit_summary"]  # type: ignore[index]
    assert report["total"] == 0
    assert report["distinct_actors"] == 0
    assert report["distinct_actions"] == 0
    assert report["distinct_entities"] == 0
    assert report["distinct_entity_codes"] == 0
    assert report["active_days"] == 0
    assert report["first_at"] is None and report["last_at"] is None
    assert report["first_entry"] is None and report["last_entry"] is None
    assert report["busiest_day"] is None
    assert report["by_actor"] == [] and report["by_action"] == []
    assert report["by_entity"] == [] and report["by_day"] == []
    assert report["watch"]["tripped"] is False
    assert report["watch"]["matched"] == 0
    # Seeded log, window before every entry: same zero shape.
    seed(run, clock)
    report = summary(run, "--days 7 --as-of 2026-02-01")
    assert report["total"] == 0 and report["by_actor"] == []


def test_entity_and_code_scope_like_the_listing(run: Runner, clock: Clock) -> None:
    seed(run, clock)
    report = summary(run, f"{MARCH} --entity asset")
    assert report["total"] == 3
    assert report["entity"] == "asset" and report["code"] is None
    assert counts(report["by_entity"]) == {"asset": 3}
    assert report["distinct_entities"] == 1
    assert report["distinct_entity_codes"] == 2
    assert counts(report["by_actor"]) == {"ops.lead": 1, "ops.two": 2}
    assert report["first_entry"]["action"] == "asset.add"
    assert report["last_entry"]["entity_code"] == "PV-02"

    report = summary(run, f"{MARCH} --code PV-01")
    assert report["total"] == 2
    assert counts(report["by_action"]) == {"asset.add": 1, "asset.status": 1}
    assert report["distinct_actors"] == 2

    report = summary(run, f"{MARCH} --entity site --code SITE-01")
    assert report["total"] == 2
    assert counts(report["by_actor"]) == {"ops.lead": 1, "hr.lead": 1}

    # Scope that matches nothing is an empty summary, not an error,
    # exactly like `audit --entity nope` in the listing.
    report = summary(run, f"{MARCH} --entity nope")
    assert report["total"] == 0 and report["by_actor"] == []
    report = summary(run, f"{MARCH} --entity asset --code SITE-01")
    assert report["total"] == 0


def test_summary_is_read_only_and_bare_audit_still_lists(run: Runner, clock: Clock) -> None:
    seed(run, clock)
    before = ok(run, "audit --limit 100")
    assert before["count"] == 5
    summary(run)
    status, _, _ = run(
        "audit", "summary", "--days", "3", "--as-of", "2026-03-03", "--watch-actor", "ops.lead"
    )
    assert status == 1  # watch tripped; still wrote nothing
    after = ok(run, "audit --limit 100")
    # The summary wrote no audit entry of its own.
    assert after == before
    # The bare listing keeps its filters and limit beside the summary.
    assert ok(run, "audit --entity asset")["count"] == 3
    limited = ok(run, "audit --limit 1")
    assert limited["count"] == 1
    assert limited["audit"][0]["action"] == "site.status"


def test_text_rendering(run: Runner, clock: Clock) -> None:
    seed(run, clock)
    status, _, text = run("audit", "summary", "--days", "3", "--as-of", "2026-03-03", as_json=False)
    assert status == 0
    assert "audit summary 2026-03-01T00:00:00Z..2026-03-04T00:00:00Z" in text
    assert "5 entries, 3 actors, 4 actions, 2 entities (3 codes), 3 active days" in text
    assert "first 2026-03-01T09:00:00Z last 2026-03-03T09:00:00Z" in text
    assert "busiest day 2026-03-01: 2 entries" in text
    assert "by actor" in text and "ops.lead" in text and "40.00%" in text
    assert "by action" in text and "asset.add" in text
    assert "by entity" in text and "by day" in text and "2026-03-02" in text
    # No watch rules named: no watch verdict line.
    assert "watch" not in text.lower().replace("audit summary", "")


def test_text_rendering_empty_and_scoped(run: Runner, clock: Clock) -> None:
    status, _, text = run("audit", "summary", "--days", "1", "--as-of", "2026-03-01", as_json=False)
    assert status == 0
    assert "0 entries" in text and "no audit entries in window" in text
    assert "(none)" in text
    seed(run, clock)
    status, _, text = run(
        "audit",
        "summary",
        "--days",
        "3",
        "--as-of",
        "2026-03-03",
        "--entity",
        "asset",
        "--code",
        "PV-01",
        as_json=False,
    )
    assert status == 0
    assert "entity=asset code=PV-01" in text
    assert "2 entries" in text


def test_same_second_entries_order_by_id(run: Runner, clock: Clock) -> None:
    # Two mutations inside one second: first/last follow id order,
    # the order the bare listing presents them in.
    clock.stamp = "2026-03-01T09:00:00Z"
    ok(run, "site add SITE-01 --name North --kind solar --grid-limit-kw 100")
    ok(run, "asset add PV-01 --site SITE-01 --kind solar_array --name A --rated-kw 50")
    report = summary(run, "--days 1 --as-of 2026-03-01")
    assert report["total"] == 2
    assert report["first_at"] == report["last_at"] == "2026-03-01T09:00:00Z"
    assert report["first_entry"]["action"] == "site.add"
    assert report["last_entry"]["action"] == "asset.add"
    assert report["busiest_day"] == {"day": "2026-03-01", "count": 2}


def test_summary_leaf_is_a_documented_read() -> None:
    assert_cli_surface(set(), {"audit", "audit summary"})


def test_summary_without_actor_on_fresh_database(db_path: Path, clock: Clock) -> None:
    # A read: no --actor needed while no users exist (bootstrap).
    assert main(["--db", str(db_path), "audit", "summary", "--days", "1"]) == 0


def test_share_bp_rounding_on_thirds(run: Runner, clock: Clock) -> None:
    clock.stamp = "2026-03-01T09:00:00Z"
    ok(run, "site add SITE-01 --name North --kind solar --grid-limit-kw 100")
    ok(run, "asset add PV-01 --site SITE-01 --kind solar_array --name A --rated-kw 50")
    ok(
        run,
        "asset add PV-02 --site SITE-01 --kind solar_array --name B --rated-kw 60",
        actor="ops.two",
    )
    report = summary(run, "--days 1 --as-of 2026-03-01")
    shares = {item["name"]: item["share_bp"] for item in report["by_actor"]}
    # Half-up basis points: 2/3 -> 6667, 1/3 -> 3333.
    assert shares == {"ops.lead": 6667, "ops.two": 3333}
    assert sum(shares.values()) == 10000


def test_day_window_edges_at_midnight(run: Runner, clock: Clock) -> None:
    # Entries at the first second of the first day, the last second
    # of the last day, and the first second after the window.
    clock.stamp = "2026-03-01T00:00:00Z"
    ok(run, "site add SITE-01 --name North --kind solar --grid-limit-kw 100")
    clock.stamp = "2026-03-02T23:59:59Z"
    ok(run, "asset add PV-01 --site SITE-01 --kind solar_array --name A --rated-kw 50")
    clock.stamp = "2026-03-03T00:00:00Z"
    ok(run, "asset add PV-02 --site SITE-01 --kind solar_array --name B --rated-kw 60")
    report = summary(run, "--days 2 --as-of 2026-03-02")
    assert report["total"] == 2
    assert report["first_at"] == "2026-03-01T00:00:00Z"
    assert report["last_at"] == "2026-03-02T23:59:59Z"
    assert [item["day"] for item in report["by_day"]] == ["2026-03-01", "2026-03-02"]


def test_by_day_lists_only_active_days(run: Runner, clock: Clock) -> None:
    clock.stamp = "2026-03-01T09:00:00Z"
    ok(run, "site add SITE-01 --name North --kind solar --grid-limit-kw 100")
    clock.stamp = "2026-03-03T09:00:00Z"
    ok(run, "asset add PV-01 --site SITE-01 --kind solar_array --name A --rated-kw 50")
    report = summary(run, "--days 3 --as-of 2026-03-03")
    assert report["active_days"] == 2
    assert [item["day"] for item in report["by_day"]] == ["2026-03-01", "2026-03-03"]
    # Tied at one entry each; the earliest day is busiest.
    assert report["busiest_day"] == {"day": "2026-03-01", "count": 1}


def test_calendar_edges_leap_day_and_year_boundary(run: Runner, clock: Clock) -> None:
    clock.stamp = "2024-02-29T12:00:00Z"
    ok(run, "site add SITE-01 --name North --kind solar --grid-limit-kw 100")
    clock.stamp = "2025-12-31T23:00:00Z"
    ok(run, "asset add PV-01 --site SITE-01 --kind solar_array --name A --rated-kw 50")
    clock.stamp = "2026-01-01T01:00:00Z"
    ok(run, "asset add PV-02 --site SITE-01 --kind solar_array --name B --rated-kw 60")
    leap = summary(run, "--days 2 --as-of 2024-03-01")
    assert leap["from"] == "2024-02-29T00:00:00Z" and leap["total"] == 1
    new_year = summary(run, "--days 2 --as-of 2026-01-01")
    assert new_year["from"] == "2025-12-31T00:00:00Z"
    assert new_year["to"] == "2026-01-02T00:00:00Z"
    assert new_year["total"] == 2
    assert [item["day"] for item in new_year["by_day"]] == ["2025-12-31", "2026-01-01"]


def test_summary_agrees_with_the_bare_listing(run: Runner, clock: Clock) -> None:
    seed(run, clock)
    entries = ok(run, "audit --limit 100")["audit"]
    report = summary(run)
    assert report["total"] == len(entries)
    for dimension, key in (
        ("by_actor", "actor"),
        ("by_action", "action"),
        ("by_entity", "entity"),
    ):
        expected: dict[str, int] = {}
        for entry in entries:
            expected[entry[key]] = expected.get(entry[key], 0) + 1
        assert counts(report[dimension]) == expected, dimension
    assert report["distinct_actors"] == len({entry["actor"] for entry in entries})
    assert report["distinct_entity_codes"] == len({entry["entity_code"] for entry in entries})
    assert report["first_entry"] == entries[0]
    assert report["last_entry"] == entries[-1]


def test_summary_agrees_with_portfolio_audit_slice(run: Runner, clock: Clock) -> None:
    seed(run, clock)
    report = summary(run)
    slice_report = ok(run, "portfolio audit --from 2026-03-01T00:00:00Z --to 2026-04-01T00:00:00Z")[
        "audit"
    ]
    assert report["total"] == slice_report["total"]
    assert report["first_at"] == slice_report["first_at"]
    assert report["last_at"] == slice_report["last_at"]
    for dimension in ("by_actor", "by_action", "by_entity"):
        assert counts(report[dimension]) == counts(slice_report[dimension]), dimension


def test_bulk_grouping_arithmetic(run: Runner, clock: Clock) -> None:
    # One site plus twelve assets: three actors round-robin over
    # four days, three assets a day. Every aggregate is known.
    actors = ["ops.lead", "ops.two", "hr.lead"]
    clock.stamp = "2026-03-01T08:00:00Z"
    ok(run, "site add SITE-01 --name North --kind solar --grid-limit-kw 1000")
    for index in range(12):
        clock.stamp = f"2026-03-0{1 + index // 3}T09:00:00Z"
        ok(
            run,
            f"asset add PV-{index + 1:02d} --site SITE-01 --kind solar_array"
            f" --name A{index} --rated-kw 50",
            actor=actors[index % 3],
        )
    report = summary(run, "--days 4 --as-of 2026-03-04")
    assert report["total"] == 13
    assert counts(report["by_actor"]) == {"ops.lead": 5, "ops.two": 4, "hr.lead": 4}
    assert counts(report["by_action"]) == {"asset.add": 12, "site.add": 1}
    assert counts(report["by_entity"]) == {"asset": 12, "site": 1}
    assert report["distinct_entity_codes"] == 13
    assert [item["count"] for item in report["by_day"]] == [4, 3, 3, 3]
    assert report["busiest_day"] == {"day": "2026-03-01", "count": 4}
    for dimension in ("by_actor", "by_action", "by_entity", "by_day"):
        assert sum(item["count"] for item in report[dimension]) == 13, dimension


def test_payload_shape_is_stable(run: Runner, clock: Clock) -> None:
    seed(run, clock)
    report = summary(run)
    assert set(report) == {
        "from",
        "to",
        "days",
        "as_of",
        "entity",
        "code",
        "total",
        "distinct_actors",
        "distinct_actions",
        "distinct_entities",
        "distinct_entity_codes",
        "active_days",
        "first_at",
        "last_at",
        "first_entry",
        "last_entry",
        "busiest_day",
        "by_actor",
        "by_action",
        "by_entity",
        "by_day",
        "watch",
    }
    assert set(report["watch"]) == {
        "actors",
        "actions",
        "matched",
        "tripped",
        "by_actor",
        "by_action",
    }
    assert set(report["first_entry"]) == {
        "id",
        "at",
        "actor",
        "action",
        "entity",
        "entity_code",
        "detail",
    }


def test_scope_matching_is_exact(run: Runner, clock: Clock) -> None:
    seed(run, clock)
    assert summary(run, f"{MARCH} --entity Asset")["total"] == 0
    assert summary(run, f"{MARCH} --entity ass")["total"] == 0
    assert summary(run, f"{MARCH} --code pv-01")["total"] == 0
