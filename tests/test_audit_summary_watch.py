"""``audit summary`` watch rules, window validation and access.

Watch semantics under test (see ``solvara.audit_summary``): rules
are alerting, not narrowing — an entry trips when its actor matches
any watched actor **or** its action matches any watched action, the
command exits 1, and ``matched`` counts each tripping entry once.
Seeding is the shared five-entry scenario from
``tests.test_audit_summary``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from solvara.cli import main
from tests.conftest import Runner, err_status, ok
from tests.test_audit_summary import MARCH, Clock, counts, pin_clock, seed, summary


@pytest.fixture()
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    return pin_clock(monkeypatch)


def watched(run: Runner, args: str) -> tuple[int, dict]:  # type: ignore[type-arg]
    status, payload, _ = run("audit", "summary", *args.split())
    return status, payload["audit_summary"]  # type: ignore[index,return-value]


def test_watch_actor_trips_and_exits_1(run: Runner, clock: Clock) -> None:
    seed(run, clock)
    status, report = watched(run, f"{MARCH} --watch-actor ops.two")
    assert status == 1
    watch = report["watch"]
    assert watch["actors"] == ["ops.two"] and watch["actions"] == []
    assert watch["tripped"] is True and watch["matched"] == 2
    assert watch["by_actor"] == [{"name": "ops.two", "count": 2}]
    assert watch["by_action"] == []
    # The counts still describe the whole window, not just the hits.
    assert report["total"] == 5


def test_watch_action_trips_and_exits_1(run: Runner, clock: Clock) -> None:
    seed(run, clock)
    status, report = watched(run, f"{MARCH} --watch-action site.status")
    assert status == 1
    assert report["watch"]["matched"] == 1
    assert report["watch"]["by_action"] == [{"name": "site.status", "count": 1}]


def test_watch_is_a_union_not_an_intersection(run: Runner, clock: Clock) -> None:
    seed(run, clock)
    # hr.lead never performed asset.add, so an intersection would
    # match nothing; the union matches hr.lead's one entry plus the
    # two asset.add entries.
    status, report = watched(run, f"{MARCH} --watch-actor hr.lead --watch-action asset.add")
    assert status == 1
    assert report["watch"]["matched"] == 3
    assert report["watch"]["by_actor"] == [{"name": "hr.lead", "count": 1}]
    assert report["watch"]["by_action"] == [{"name": "asset.add", "count": 2}]


def test_watch_overlap_counts_each_entry_once(run: Runner, clock: Clock) -> None:
    seed(run, clock)
    # ops.lead wrote site.add and asset.add; asset.add also matches
    # the action rule. Three distinct entries trip, not four, while
    # each rule is credited with both of its hits.
    status, report = watched(run, f"{MARCH} --watch-actor ops.lead --watch-action asset.add")
    assert status == 1
    assert report["watch"]["matched"] == 3
    assert report["watch"]["by_actor"] == [{"name": "ops.lead", "count": 2}]
    assert report["watch"]["by_action"] == [{"name": "asset.add", "count": 2}]


def test_watch_multiple_rules_and_quiet_rules_listed(run: Runner, clock: Clock) -> None:
    seed(run, clock)
    status, report = watched(
        run,
        f"{MARCH} --watch-actor ops.lead --watch-actor ghost"
        " --watch-action asset.status --watch-action user.add",
    )
    assert status == 1
    watch = report["watch"]
    # Rules are de-duplicated and sorted; quiet rules show count 0
    # so the operator sees they were armed, not dropped.
    assert watch["actors"] == ["ghost", "ops.lead"]
    assert watch["actions"] == ["asset.status", "user.add"]
    assert counts(watch["by_actor"]) == {"ghost": 0, "ops.lead": 2}
    assert counts(watch["by_action"]) == {"asset.status": 1, "user.add": 0}
    assert watch["matched"] == 3


def test_watch_duplicates_and_whitespace_normalise(run: Runner, clock: Clock) -> None:
    seed(run, clock)
    status, payload, _ = run(
        "audit",
        "summary",
        "--days",
        "3",
        "--as-of",
        "2026-03-03",
        "--watch-actor",
        " ops.lead ",
        "--watch-actor",
        "ops.lead",
    )
    assert status == 1
    watch = payload["audit_summary"]["watch"]  # type: ignore[index]
    assert watch["actors"] == ["ops.lead"]
    assert watch["by_actor"] == [{"name": "ops.lead", "count": 2}]


def test_watch_clear_exits_0(run: Runner, clock: Clock) -> None:
    seed(run, clock)
    status, report = watched(run, f"{MARCH} --watch-actor ghost --watch-action user.add")
    assert status == 0
    assert report["watch"]["tripped"] is False
    assert report["watch"]["matched"] == 0
    assert report["total"] == 5


def test_watch_respects_window_and_scope(run: Runner, clock: Clock) -> None:
    seed(run, clock)
    # hr.lead appears on 03-03 only: clear in the 03-01 window.
    status, report = watched(run, "--days 1 --as-of 2026-03-01 --watch-actor hr.lead")
    assert status == 0 and report["watch"]["matched"] == 0
    status, report = watched(run, "--days 1 --as-of 2026-03-03 --watch-actor hr.lead")
    assert status == 1 and report["watch"]["matched"] == 1
    # ops.two wrote only asset entries: scoping to sites clears it,
    # scoping to assets trips with both entries.
    status, report = watched(run, f"{MARCH} --entity site --watch-actor ops.two")
    assert status == 0 and report["total"] == 2
    status, report = watched(run, f"{MARCH} --entity asset --watch-actor ops.two")
    assert status == 1 and report["watch"]["matched"] == 2
    # Code scope narrows the watch population the same way.
    status, report = watched(run, f"{MARCH} --code PV-02 --watch-action asset.add")
    assert status == 1 and report["watch"]["matched"] == 1
    status, report = watched(run, f"{MARCH} --code PV-02 --watch-action asset.status")
    assert status == 0 and report["watch"]["matched"] == 0


def test_watch_on_empty_log_is_clear(run: Runner) -> None:
    status, report = watched(run, "--days 7 --as-of 2026-03-03 --watch-actor ops.lead")
    assert status == 0
    assert report["total"] == 0
    assert report["watch"]["by_actor"] == [{"name": "ops.lead", "count": 0}]


def test_watch_text_verdicts(run: Runner, clock: Clock) -> None:
    seed(run, clock)
    status, _, text = run(
        "audit",
        "summary",
        "--days",
        "3",
        "--as-of",
        "2026-03-03",
        "--watch-actor",
        "ops.two",
        "--watch-action",
        "user.add",
        as_json=False,
    )
    assert status == 1
    assert "WATCH TRIPPED: 2 matching entries (actor ops.two: 2; action user.add: 0)" in text
    status, _, text = run(
        "audit",
        "summary",
        "--days",
        "3",
        "--as-of",
        "2026-03-03",
        "--watch-actor",
        "ghost",
        as_json=False,
    )
    assert status == 0
    assert "watch clear: 0 matching entries (actor ghost: 0)" in text


@pytest.mark.parametrize(
    ("args", "code"),
    [
        ("--from garbage --to 2026-03-02T00:00:00Z", "bad_timestamp"),
        ("--from 2026-03-01T00:00:00Z --to garbage", "bad_timestamp"),
        ("--from 2026-03-01 --to 2026-03-02T00:00:00Z", "naive_timestamp"),
        ("--from 2026-03-01T00:00:00 --to 2026-03-02T00:00:00Z", "naive_timestamp"),
        ("--from 2026-03-02T00:00:00Z --to 2026-03-01T00:00:00Z", "bad_period"),
        ("--from 2026-03-01T00:00:00Z --to 2026-03-01T00:00:00Z", "bad_period"),
        ("--from 2026-03-01T00:00:00Z", "bad_period"),
        ("--to 2026-03-02T00:00:00Z", "bad_period"),
        (f"{MARCH} --days 7", "bad_period"),
        (f"{MARCH} --as-of 2026-03-03", "bad_period"),
        ("--days 0", "non_positive_value"),
        ("--days=-5", "non_positive_value"),
        ("--days 3661", "days_out_of_range"),
        ("--days 7 --as-of 2026-13-01", "bad_date"),
        ("--days 7 --as-of 2026-02-30", "bad_date"),
        ("--days 7 --as-of tomorrow", "bad_date"),
        ("--as-of 0001-01-01 --days 30", "out_of_range"),
    ],
)
def test_bad_windows_are_validation_errors(run: Runner, args: str, code: str) -> None:
    assert err_status(run, f"audit summary {args}") == (2, code)


def test_days_bounds_accepted(run: Runner, clock: Clock) -> None:
    seed(run, clock)
    report = summary(run, "--days 3660 --as-of 2026-03-03")
    assert report["days"] == 3660 and report["total"] == 5
    report = summary(run, "--days 1 --as-of 9999-12-31")
    assert report["to"] == "9999-12-31T24:00:00Z" and report["total"] == 0


def test_blank_watch_values_are_refused(run: Runner) -> None:
    # A watch that can never match must not report a false all-clear.
    for flag in ("--watch-actor", "--watch-action"):
        status, payload, _ = run("audit", "summary", flag, "   ")
        assert status == 2, flag
        assert payload["error"] == "blank_value"  # type: ignore[index]


def test_non_integer_days_is_an_argparse_error(run: Runner) -> None:
    with pytest.raises(SystemExit):
        run("audit", "summary", "--days", "many")


def test_viewer_may_read_summary_but_unknown_actor_may_not(
    run: Runner, clock: Clock, db_path: Path
) -> None:
    seed(run, clock)
    ok(run, "user add ADMIN-01 --name Admin --role admin")
    ok(run, "user add VIEW-01 --name Vera --role viewer", actor="ADMIN-01")
    # Read-only leaf: a viewer gets the summary, watch exit included.
    status, payload, _ = run(
        "audit", "summary", "--days", "30", "--as-of", "2026-03-03", actor="VIEW-01"
    )
    assert status == 0
    assert payload["audit_summary"]["total"] >= 5  # type: ignore[index]
    status, _, _ = run(
        "audit",
        "summary",
        "--days",
        "30",
        "--as-of",
        "2026-03-03",
        "--watch-actor",
        "ops.lead",
        actor="VIEW-01",
    )
    assert status == 1
    # Once users exist, an unknown named actor is refused even for
    # reads, and no actor at all still reads (documented behaviour).
    status, payload, _ = run("audit", "summary", actor="ghost")
    assert status == 1
    assert payload["error"] == "unknown_actor"  # type: ignore[index]
    assert main(["--db", str(db_path), "audit", "summary", "--days", "1"]) == 0


def test_watch_matching_is_exact_not_prefix(run: Runner, clock: Clock) -> None:
    seed(run, clock)
    # Prefixes and substrings never trip a watch: matching is the
    # exact actor/action string the log recorded.
    status, report = watched(run, f"{MARCH} --watch-actor ops --watch-action asset")
    assert status == 0 and report["watch"]["matched"] == 0
    status, report = watched(run, f"{MARCH} --watch-actor OPS.LEAD")
    assert status == 0 and report["watch"]["matched"] == 0


def test_watch_both_rules_on_one_entry(run: Runner, clock: Clock) -> None:
    seed(run, clock)
    # Scoped to SITE-01 there are two entries; ops.lead's site.add
    # trips both rules but is one matched entry, hr.lead's
    # site.status trips neither.
    status, report = watched(
        run, f"{MARCH} --code SITE-01 --watch-actor ops.lead --watch-action site.add"
    )
    assert status == 1
    assert report["total"] == 2
    assert report["watch"]["matched"] == 1
    assert report["watch"]["by_actor"] == [{"name": "ops.lead", "count": 1}]
    assert report["watch"]["by_action"] == [{"name": "site.add", "count": 1}]


def test_watch_many_rules_at_once(run: Runner, clock: Clock) -> None:
    seed(run, clock)
    status, report = watched(
        run,
        f"{MARCH} --watch-actor ops.lead --watch-actor ops.two --watch-actor hr.lead"
        " --watch-action site.add --watch-action asset.add",
    )
    assert status == 1
    # Every entry's actor is watched, so all five match exactly once.
    assert report["watch"]["matched"] == 5
    assert counts(report["watch"]["by_actor"]) == {
        "ops.lead": 2,
        "ops.two": 2,
        "hr.lead": 1,
    }


def test_help_names_the_watch_and_window_flags(
    db_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["--db", str(db_path), "audit", "summary", "--help"])
    assert excinfo.value.code == 0
    help_text = capsys.readouterr().out
    for flag in ("--from", "--to", "--days", "--as-of", "--entity", "--code"):
        assert flag in help_text, flag
    assert "--watch-actor" in help_text and "--watch-action" in help_text
    assert "exit 1" in help_text


def test_watch_flag_without_value_is_an_argparse_error(run: Runner) -> None:
    with pytest.raises(SystemExit):
        run("audit", "summary", "--watch-actor")
