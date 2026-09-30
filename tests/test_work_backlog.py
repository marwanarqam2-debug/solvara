"""Work-order backlog aging: bands, rollups and cost exposure.

Seeding is through the CLI entry point throughout. The aging date
is 2026-04-01, so a scheduled start ``D`` days earlier is exactly
age ``D``: 2026-03-25 is 7 days, 2026-03-02 is 30, 2026-01-31 is
60, 2026-01-01 is 90 and 2025-12-31 is 91. Expected band counts,
means and shares below are that arithmetic written as literals.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from solvara import work_backlog
from solvara.cli import build_parser, leaf_commands
from solvara.cli_mutating import MUTATING
from solvara.store import Store
from solvara.timeutil import parse_day
from tests.conftest import Runner

AS_OF = "2026-04-01"


def _site(run: Runner, code: str = "SITE-01") -> None:
    status, payload, _ = run(
        "site", "add", code, "--name", code, "--kind", "solar", "--grid-limit-kw", "10000"
    )
    assert status == 0, payload


def _asset(run: Runner, code: str = "PV-01", *, site: str = "SITE-01") -> None:
    status, payload, _ = run(
        "asset",
        "add",
        code,
        "--site",
        site,
        "--kind",
        "solar_array",
        "--name",
        code,
        "--rated-kw",
        "500",
    )
    assert status == 0, payload


def _seeded(run: Runner) -> None:
    _site(run)
    _asset(run)


def _work(
    run: Runner,
    code: str,
    *,
    asset: str = "PV-01",
    start: str | None = "2026-03-25",
    end: str | None = None,
    priority: str = "normal",
    kind: str = "corrective",
    assigned_to: str | None = None,
    requires_permit: bool = False,
) -> None:
    argv = [
        "work",
        "add",
        code,
        "--asset",
        asset,
        "--title",
        f"Work {code}",
        "--kind",
        kind,
        "--priority",
        priority,
    ]
    if start is not None:
        argv += ["--scheduled-start", f"{start}T00:00:00Z"]
    if end is not None:
        argv += ["--scheduled-end", f"{end}T00:00:00Z"]
    if assigned_to is not None:
        argv += ["--assigned-to", assigned_to]
    if requires_permit:
        argv.append("--requires-permit")
    status, payload, _ = run(*argv)
    assert status == 0, payload


def _move_status(run: Runner, code: str, status: str, note: str | None = None) -> None:
    argv = ["work", "status", code, status]
    if note is not None:
        argv += ["--note", note]
    code_status, payload, _ = run(*argv)
    assert code_status == 0, payload


def _cost(
    run: Runner,
    code: str,
    work: str,
    amount_usd: str,
    *,
    status: str = "estimated",
    kind: str = "labour",
) -> None:
    # Quantity 1 at the amount as unit rate prices exactly that many
    # cents, so expected exposures are the seeded dollars as cents.
    exit_status, payload, _ = run(
        "cost",
        "add",
        code,
        "--work-order",
        work,
        "--kind",
        kind,
        "--description",
        f"Cost {code}",
        "--quantity",
        "1",
        "--unit-rate-usd",
        amount_usd,
        "--incurred-on",
        "2026-03-01",
        "--status",
        status,
    )
    assert exit_status == 0, payload


def _report(run: Runner, *extra: str) -> tuple[int, dict]:  # type: ignore[type-arg]
    status, payload, _ = run("work", "backlog", "--as-of", AS_OF, *extra)
    assert isinstance(payload, dict), payload
    return status, payload["work_backlog"]  # type: ignore[index,return-value]


def _bands(report: dict) -> dict:  # type: ignore[type-arg]
    return {row["band"]: row for row in report["bands"]}


def _items(report: dict) -> dict:  # type: ignore[type-arg]
    return {row["code"]: row for row in report["items"]}


def _rows(report: dict, key: str, field: str) -> dict:  # type: ignore[type-arg]
    return {row[field]: row for row in report[key]}


# ---------------------------------------------------------------- empty scopes


def test_empty_fleet_reports_zeroes_and_passes(run: Runner) -> None:
    status, report = _report(run)
    assert status == 0
    assert report["as_of"] == AS_OF
    assert report["site"] is None
    assert report["max_age_days"] == 90
    assert report["oldest_limit"] == 10
    assert report["open_count"] == 0
    assert report["status_counts"] == {"open": 0, "in_progress": 0, "on_hold": 0}
    assert report["priority_counts"] == {
        "low": 0,
        "normal": 0,
        "high": 0,
        "critical": 0,
    }
    assert report["kind_counts"] == {"preventive": 0, "corrective": 0, "upgrade": 0}
    assert report["estimated_cents"] == 0
    assert report["estimated_usd"] == "0.00"
    assert report["actual_cents"] == 0
    assert report["approved_cents"] == 0
    assert report["exposure_cents"] == 0
    assert report["exposure_usd"] == "0.00"
    assert report["unpriced_count"] == 0
    assert report["overdue_count"] == 0
    assert report["unscheduled_count"] == 0
    assert report["future_dated_count"] == 0
    assert report["unassigned_count"] == 0
    assert report["requires_permit_count"] == 0
    # No ages to average: undefined, not a flattering zero.
    assert report["mean_age_days"] is None
    assert report["median_age_days"] is None
    assert report["oldest_age_days"] is None
    assert report["oldest_code"] is None
    assert report["beyond_max_age_count"] == 0
    assert report["beyond_max_age"] == []
    assert report["attention_required"] is False
    assert report["by_site"] == []
    assert report["by_asset"] == []
    assert report["oldest_items"] == []
    assert report["items"] == []


def test_empty_bands_and_rollups_still_render_zero_buckets(run: Runner) -> None:
    _status, report = _report(run)
    assert [row["band"] for row in report["bands"]] == [
        "0_7",
        "8_30",
        "31_60",
        "61_90",
        "over_90",
    ]
    bounds = [(row["min_days"], row["max_days"]) for row in report["bands"]]
    assert bounds == [(0, 7), (8, 30), (31, 60), (61, 90), (91, None)]
    for row in report["bands"]:
        assert row["count"] == 0
        assert row["share_bp"] is None
        assert row["exposure_cents"] == 0
        assert row["oldest_age_days"] is None
        assert row["oldest_code"] is None
        assert row["status_counts"] == {"open": 0, "in_progress": 0, "on_hold": 0}
    assert [row["status"] for row in report["by_status"]] == [
        "open",
        "in_progress",
        "on_hold",
    ]
    assert [row["priority"] for row in report["by_priority"]] == [
        "low",
        "normal",
        "high",
        "critical",
    ]
    assert [row["kind"] for row in report["by_kind"]] == [
        "preventive",
        "corrective",
        "upgrade",
    ]
    assert all(row["count"] == 0 for row in report["by_status"])


def test_site_without_work_is_an_empty_scope(run: Runner) -> None:
    _seeded(run)
    status, report = _report(run, "--site", "SITE-01")
    assert status == 0
    assert report["site"] == "SITE-01"
    assert report["open_count"] == 0
    assert report["by_site"] == []


def test_unknown_site_is_an_error_not_an_empty_report(run: Runner) -> None:
    _seeded(run)
    status, payload, _ = run("work", "backlog", "--as-of", AS_OF, "--site", "SITE-99")
    assert status == 1
    assert payload["error"] == "site_not_found"  # type: ignore[index]


def test_malformed_site_code_is_a_validation_error(run: Runner) -> None:
    status, payload, _ = run("work", "backlog", "--as-of", AS_OF, "--site", "site 01")
    assert status == 2
    assert payload["error"] == "bad_code"  # type: ignore[index]


# ---------------------------------------------------------------- age bands


def test_band_boundaries_are_exact(run: Runner) -> None:
    _seeded(run)
    starts = {
        "WO-000": "2026-04-01",  # age 0
        "WO-007": "2026-03-25",  # age 7, top of 0_7
        "WO-008": "2026-03-24",  # age 8, bottom of 8_30
        "WO-030": "2026-03-02",  # age 30, top of 8_30
        "WO-031": "2026-03-01",  # age 31, bottom of 31_60
        "WO-060": "2026-01-31",  # age 60, top of 31_60
        "WO-061": "2026-01-30",  # age 61, bottom of 61_90
        "WO-090": "2026-01-01",  # age 90, top of 61_90
        "WO-091": "2025-12-31",  # age 91, over_90
    }
    for code, start in starts.items():
        _work(run, code, start=start)
    status, report = _report(run)
    # 91 days is older than the default 90-day ceiling.
    assert status == 1
    assert report["open_count"] == 9
    items = _items(report)
    expected_ages = {
        "WO-000": 0,
        "WO-007": 7,
        "WO-008": 8,
        "WO-030": 30,
        "WO-031": 31,
        "WO-060": 60,
        "WO-061": 61,
        "WO-090": 90,
        "WO-091": 91,
    }
    assert {code: items[code]["age_days"] for code in starts} == expected_ages
    assert items["WO-007"]["band"] == "0_7"
    assert items["WO-008"]["band"] == "8_30"
    assert items["WO-030"]["band"] == "8_30"
    assert items["WO-031"]["band"] == "31_60"
    assert items["WO-060"]["band"] == "31_60"
    assert items["WO-061"]["band"] == "61_90"
    assert items["WO-090"]["band"] == "61_90"
    assert items["WO-091"]["band"] == "over_90"
    bands = _bands(report)
    assert bands["0_7"]["count"] == 2
    assert bands["8_30"]["count"] == 2
    assert bands["31_60"]["count"] == 2
    assert bands["61_90"]["count"] == 2
    assert bands["over_90"]["count"] == 1
    # Shares of nine, half-up basis points: 2/9 = 2222, 1/9 = 1111.
    assert bands["0_7"]["share_bp"] == 2222
    assert bands["over_90"]["share_bp"] == 1111
    assert bands["0_7"]["oldest_code"] == "WO-007"
    assert bands["0_7"]["oldest_age_days"] == 7
    assert bands["over_90"]["oldest_code"] == "WO-091"
    assert report["oldest_age_days"] == 91
    assert report["oldest_code"] == "WO-091"
    # Ages sum to 378 over nine orders: mean 42, median the fifth (31).
    assert report["mean_age_days"] == 42
    assert report["median_age_days"] == 31
    assert report["beyond_max_age"] == ["WO-091"]
    assert report["beyond_max_age_count"] == 1
    assert report["attention_required"] is True
    # Items arrive oldest first.
    assert [row["code"] for row in report["items"]] == [
        "WO-091",
        "WO-090",
        "WO-061",
        "WO-060",
        "WO-031",
        "WO-030",
        "WO-008",
        "WO-007",
        "WO-000",
    ]


def test_item_shape_names_its_age_basis(run: Runner) -> None:
    _seeded(run)
    _work(
        run,
        "WO-01",
        start="2026-03-22",
        end="2026-03-29",
        priority="high",
        assigned_to="tech.a",
    )
    _status, report = _report(run)
    item = report["items"][0]
    assert item["code"] == "WO-01"
    assert item["asset"] == "PV-01"
    assert item["site"] == "SITE-01"
    assert item["title"] == "Work WO-01"
    assert item["kind"] == "corrective"
    assert item["priority"] == "high"
    assert item["status"] == "open"
    assert item["assigned_to"] == "tech.a"
    assert item["requires_permit"] is False
    assert item["scheduled_start"] == "2026-03-22T00:00:00Z"
    assert item["scheduled_end"] == "2026-03-29T00:00:00Z"
    assert item["age_basis"] == "scheduled_start"
    assert item["basis_at"] == "2026-03-22T00:00:00Z"
    assert item["age_days"] == 10
    assert item["band"] == "8_30"
    assert item["future_dated"] is False
    assert item["beyond_max_age"] is False
    assert item["cost_entries"] == 0
    assert item["exposure_cents"] == 0
    assert item["exposure_usd"] == "0.00"


def test_max_age_boundary_is_strictly_older(run: Runner) -> None:
    _seeded(run)
    _work(run, "WO-090", start="2026-01-01")  # exactly 90 days
    status, report = _report(run)
    assert status == 0
    assert report["beyond_max_age"] == []
    assert report["items"][0]["beyond_max_age"] is False
    # One day tighter and the same order breaches.
    status, report = _report(run, "--max-age-days", "89")
    assert status == 1
    assert report["max_age_days"] == 89
    assert report["beyond_max_age"] == ["WO-090"]
    assert report["bands"][3]["beyond_max_age_count"] == 1
    # A ceiling at the age itself never breaches.
    status, _report90 = _report(run, "--max-age-days", "90")
    assert status == 0


def test_max_age_zero_flags_any_aged_work(run: Runner) -> None:
    _seeded(run)
    _work(run, "WO-NEW", start="2026-04-01")  # age 0
    _work(run, "WO-OLD", start="2026-03-31")  # age 1
    status, report = _report(run, "--max-age-days", "0")
    assert status == 1
    assert report["beyond_max_age"] == ["WO-OLD"]


@pytest.mark.parametrize("flag", ["--max-age-days", "--oldest"])
def test_negative_thresholds_are_validation_errors(run: Runner, flag: str) -> None:
    status, payload, _ = run("work", "backlog", "--as-of", AS_OF, flag, "-1")
    assert status == 2
    assert payload["error"] == "negative_value"  # type: ignore[index]


def test_mean_and_median_round_half_up_on_even_counts(run: Runner) -> None:
    _seeded(run)
    # Ages 10, 11, 20, 21: mean 62/4 = 15.5, median (11+20)/2 = 15.5.
    for code, start in (
        ("WO-10", "2026-03-22"),
        ("WO-11", "2026-03-21"),
        ("WO-20", "2026-03-12"),
        ("WO-21", "2026-03-11"),
    ):
        _work(run, code, start=start)
    _status, report = _report(run)
    assert report["mean_age_days"] == 16
    assert report["median_age_days"] == 16


def test_share_bp_rounds_half_up(run: Runner) -> None:
    _seeded(run)
    _work(run, "WO-A", start="2026-04-01")
    _work(run, "WO-B", start="2026-03-31")
    _work(run, "WO-C", start="2026-03-02")  # age 30
    _status, report = _report(run)
    bands = _bands(report)
    # 2/3 = 6666.6.. -> 6667; 1/3 = 3333.3.. -> 3333.
    assert bands["0_7"]["share_bp"] == 6667
    assert bands["8_30"]["share_bp"] == 3333
    assert bands["31_60"]["share_bp"] == 0


# ---------------------------------------------------------------- statuses


def test_open_statuses_included_closed_excluded(run: Runner) -> None:
    _seeded(run)
    _work(run, "WO-OPEN", start="2026-03-25")
    _work(run, "WO-PROG", start="2026-03-02")
    _move_status(run, "WO-PROG", "in_progress")
    _work(run, "WO-HOLD", start="2026-01-31")
    _move_status(run, "WO-HOLD", "in_progress")
    _move_status(run, "WO-HOLD", "on_hold")
    _work(run, "WO-DONE", start="2025-12-31")
    _move_status(run, "WO-DONE", "in_progress")
    _move_status(run, "WO-DONE", "completed", note="fixed")
    _work(run, "WO-CANC", start="2025-12-02")
    _move_status(run, "WO-CANC", "cancelled")
    status, report = _report(run)
    # The 91- and 120-day orders are closed, so nothing breaches.
    assert status == 0
    assert report["open_count"] == 3
    assert report["status_counts"] == {"open": 1, "in_progress": 1, "on_hold": 1}
    assert [row["code"] for row in report["items"]] == ["WO-HOLD", "WO-PROG", "WO-OPEN"]
    by_status = _rows(report, "by_status", "status")
    assert by_status["open"]["oldest_age_days"] == 7
    assert by_status["in_progress"]["oldest_code"] == "WO-PROG"
    assert by_status["on_hold"]["count"] == 1
    assert by_status["on_hold"]["oldest_age_days"] == 60
    bands = _bands(report)
    assert bands["31_60"]["status_counts"] == {
        "open": 0,
        "in_progress": 0,
        "on_hold": 1,
    }
    assert bands["8_30"]["status_counts"]["in_progress"] == 1
    assert bands["over_90"]["count"] == 0


def test_priority_and_kind_rollups(run: Runner) -> None:
    _seeded(run)
    _work(run, "WO-CRIT", start="2026-01-01", priority="critical", kind="corrective")
    _work(run, "WO-HIGH", start="2026-03-02", priority="high", kind="preventive")
    _work(run, "WO-NORM", start="2026-03-25", priority="normal", kind="preventive")
    _work(run, "WO-LOW", start="2026-04-01", priority="low", kind="upgrade")
    _cost(run, "COST-01", "WO-CRIT", "100.00")
    _cost(run, "COST-02", "WO-HIGH", "50.00")
    status, report = _report(run)
    assert status == 0
    assert report["priority_counts"] == {
        "low": 1,
        "normal": 1,
        "high": 1,
        "critical": 1,
    }
    assert report["kind_counts"] == {"preventive": 2, "corrective": 1, "upgrade": 1}
    by_priority = _rows(report, "by_priority", "priority")
    assert by_priority["critical"]["exposure_cents"] == 10000
    assert by_priority["critical"]["oldest_age_days"] == 90
    assert by_priority["high"]["exposure_cents"] == 5000
    assert by_priority["normal"]["unpriced_count"] == 1
    assert by_priority["low"]["count"] == 1
    by_kind = _rows(report, "by_kind", "kind")
    assert by_kind["preventive"]["count"] == 2
    assert by_kind["preventive"]["exposure_cents"] == 5000
    assert by_kind["preventive"]["oldest_code"] == "WO-HIGH"
    assert by_kind["corrective"]["exposure_cents"] == 10000
    assert by_kind["upgrade"]["unpriced_count"] == 1
    bands = _bands(report)
    assert bands["61_90"]["priority_counts"]["critical"] == 1
    assert bands["0_7"]["priority_counts"]["low"] == 1
    assert bands["0_7"]["priority_counts"]["normal"] == 1


def test_assignment_and_permit_counts(run: Runner) -> None:
    _seeded(run)
    _work(run, "WO-A", start="2026-03-25", assigned_to="tech.a")
    _work(run, "WO-B", start="2026-03-24")
    _work(run, "WO-C", start="2026-03-02", requires_permit=True)
    _status, report = _report(run)
    assert report["unassigned_count"] == 2
    assert report["requires_permit_count"] == 1
    items = _items(report)
    assert items["WO-C"]["requires_permit"] is True
    assert items["WO-B"]["assigned_to"] == ""


# ---------------------------------------------------------------- cost exposure


def test_cost_exposure_uses_costing_semantics(run: Runner) -> None:
    _seeded(run)
    _work(run, "WO-01", start="2026-03-02")
    _cost(run, "COST-EST", "WO-01", "100.00")  # estimated
    _cost(run, "COST-ACT", "WO-01", "40.00", status="actual", kind="parts")
    _cost(run, "COST-APR", "WO-01", "25.00", status="actual", kind="travel")
    # Approval needs a second person.
    status, payload, _ = run("cost", "approve", "COST-APR", actor="finance.lead")
    assert status == 0, payload
    _cost(run, "COST-VOID", "WO-01", "999.00")
    status, payload, _ = run("cost", "void", "COST-VOID")
    assert status == 0, payload
    _work(run, "WO-02", start="2026-03-25")  # no costs at all
    status, report = _report(run)
    assert status == 0
    item = _items(report)["WO-01"]
    assert item["estimated_cents"] == 10000
    # Actual means actual plus approved: 40.00 + 25.00.
    assert item["actual_cents"] == 6500
    assert item["approved_cents"] == 2500
    # Exposure is estimated plus actual; the void 999.00 is nowhere.
    assert item["exposure_cents"] == 16500
    assert item["exposure_usd"] == "165.00"
    assert item["cost_entries"] == 3
    assert report["estimated_cents"] == 10000
    assert report["estimated_usd"] == "100.00"
    assert report["actual_cents"] == 6500
    assert report["approved_cents"] == 2500
    assert report["exposure_cents"] == 16500
    assert report["exposure_usd"] == "165.00"
    # WO-02 has no entry: unpriced, not free.
    assert report["unpriced_count"] == 1
    bands = _bands(report)
    assert bands["8_30"]["exposure_cents"] == 16500
    assert bands["8_30"]["estimated_cents"] == 10000
    assert bands["0_7"]["unpriced_count"] == 1


def test_actualized_estimate_moves_to_actual(run: Runner) -> None:
    _seeded(run)
    _work(run, "WO-01", start="2026-03-02")
    _cost(run, "COST-01", "WO-01", "80.00")
    status, payload, _ = run("cost", "actualize", "COST-01")
    assert status == 0, payload
    _status, report = _report(run)
    item = report["items"][0]
    assert item["estimated_cents"] == 0
    assert item["actual_cents"] == 8000
    assert item["exposure_cents"] == 8000
    assert item["cost_entries"] == 1
    assert report["unpriced_count"] == 0


def test_costs_on_closed_work_leave_the_backlog(run: Runner) -> None:
    _seeded(run)
    _work(run, "WO-DONE", start="2026-01-01")
    _cost(run, "COST-01", "WO-DONE", "500.00")
    _move_status(run, "WO-DONE", "in_progress")
    _move_status(run, "WO-DONE", "completed", note="done")
    _work(run, "WO-OPEN", start="2026-03-25")
    _cost(run, "COST-02", "WO-OPEN", "10.00")
    _status, report = _report(run)
    assert report["open_count"] == 1
    assert report["exposure_cents"] == 1000


def test_zero_priced_entry_is_priced_not_unpriced(run: Runner) -> None:
    _seeded(run)
    _work(run, "WO-01", start="2026-03-25")
    _cost(run, "COST-01", "WO-01", "0.00")
    _status, report = _report(run)
    assert report["items"][0]["cost_entries"] == 1
    assert report["items"][0]["exposure_cents"] == 0
    assert report["unpriced_count"] == 0


# ---------------------------------------------------------------- overdue / dating


def test_overdue_counts_whole_days_past_scheduled_end(run: Runner) -> None:
    _seeded(run)
    _work(run, "WO-LATE", start="2026-03-02", end="2026-03-22")  # 10 days late
    _work(run, "WO-DUE", start="2026-03-25", end="2026-04-01")  # due on as_of
    _work(run, "WO-EARLY", start="2026-03-25", end="2026-04-10")  # not yet due
    _work(run, "WO-OPEN-END", start="2026-03-25")  # no end at all
    _status, report = _report(run)
    items = _items(report)
    assert items["WO-LATE"]["overdue"] is True
    assert items["WO-LATE"]["days_overdue"] == 10
    assert items["WO-DUE"]["overdue"] is False
    assert items["WO-DUE"]["days_overdue"] == 0
    assert items["WO-EARLY"]["overdue"] is False
    assert items["WO-OPEN-END"]["overdue"] is False
    assert items["WO-OPEN-END"]["scheduled_end"] is None
    assert report["overdue_count"] == 1
    assert _bands(report)["8_30"]["overdue_count"] == 1
    assert _rows(report, "by_status", "status")["open"]["overdue_count"] == 1


def test_future_dated_work_clamps_to_zero_and_flags(run: Runner) -> None:
    _seeded(run)
    _work(run, "WO-FUTURE", start="2026-05-01", end="2026-05-10")
    _work(run, "WO-NOW", start="2026-04-01")
    status, report = _report(run)
    assert status == 0
    items = _items(report)
    assert items["WO-FUTURE"]["age_days"] == 0
    assert items["WO-FUTURE"]["band"] == "0_7"
    assert items["WO-FUTURE"]["future_dated"] is True
    assert items["WO-NOW"]["future_dated"] is False
    assert report["future_dated_count"] == 1
    assert report["mean_age_days"] == 0
    assert report["oldest_age_days"] == 0


def test_unscheduled_work_ages_from_creation(run: Runner) -> None:
    _seeded(run)
    _work(run, "WO-UNSCHED", start=None)
    # An as_of before any creation date clamps the created_at basis
    # to age zero; the basis naming is what this pins.
    status, payload, _ = run("work", "backlog", "--as-of", "2000-01-01")
    assert status == 0
    report = payload["work_backlog"]  # type: ignore[index]
    item = report["items"][0]
    assert item["age_basis"] == "created_at"
    assert item["basis_at"] == item["created_at"]
    assert item["scheduled_start"] is None
    assert item["age_days"] == 0
    assert item["future_dated"] is True
    assert report["unscheduled_count"] == 1
    assert report["future_dated_count"] == 1


def test_scheduled_start_wins_over_creation_date(run: Runner) -> None:
    _seeded(run)
    # Created today in wall-clock terms, but scheduled long before
    # as_of: the scheduled basis is the reported age.
    _work(run, "WO-01", start="2026-01-01")
    _status, report = _report(run)
    assert report["items"][0]["age_days"] == 90
    assert report["unscheduled_count"] == 0


# ---------------------------------------------------------------- site / asset rollup


def test_site_and_asset_rollups_worst_first(run: Runner) -> None:
    _site(run, "SITE-01")
    _site(run, "SITE-02")
    _asset(run, "PV-01", site="SITE-01")
    _asset(run, "PV-02", site="SITE-01")
    _asset(run, "WT-01", site="SITE-02")
    _work(run, "WO-A", asset="PV-01", start="2026-03-25")  # 7d
    _work(run, "WO-B", asset="PV-02", start="2026-03-02")  # 30d
    _work(run, "WO-C", asset="WT-01", start="2025-12-31")  # 91d
    _work(run, "WO-D", asset="WT-01", start="2026-03-24")  # 8d
    _cost(run, "COST-01", "WO-C", "200.00")
    _cost(run, "COST-02", "WO-B", "30.00")
    status, report = _report(run)
    assert status == 1
    assert [row["site"] for row in report["by_site"]] == ["SITE-02", "SITE-01"]
    sites = _rows(report, "by_site", "site")
    assert sites["SITE-02"]["count"] == 2
    assert sites["SITE-02"]["asset_count"] == 1
    assert sites["SITE-02"]["exposure_cents"] == 20000
    assert sites["SITE-02"]["oldest_code"] == "WO-C"
    assert sites["SITE-02"]["oldest_age_days"] == 91
    assert sites["SITE-02"]["beyond_max_age_count"] == 1
    assert sites["SITE-01"]["count"] == 2
    assert sites["SITE-01"]["asset_count"] == 2
    assert sites["SITE-01"]["exposure_cents"] == 3000
    assert sites["SITE-01"]["oldest_code"] == "WO-B"
    assert sites["SITE-01"]["unpriced_count"] == 1
    assert [row["asset"] for row in report["by_asset"]] == ["WT-01", "PV-02", "PV-01"]
    assets = _rows(report, "by_asset", "asset")
    assert assets["WT-01"]["site"] == "SITE-02"
    assert assets["WT-01"]["count"] == 2
    assert assets["PV-01"]["site"] == "SITE-01"
    assert assets["PV-01"]["oldest_age_days"] == 7


def test_site_filter_scopes_every_figure(run: Runner) -> None:
    _site(run, "SITE-01")
    _site(run, "SITE-02")
    _asset(run, "PV-01", site="SITE-01")
    _asset(run, "WT-01", site="SITE-02")
    _work(run, "WO-A", asset="PV-01", start="2026-03-25")
    _work(run, "WO-C", asset="WT-01", start="2025-12-31", priority="critical")
    _cost(run, "COST-01", "WO-C", "200.00")
    # The breaching order is at the other site: scoped report passes.
    status, report = _report(run, "--site", "SITE-01")
    assert status == 0
    assert report["open_count"] == 1
    assert report["exposure_cents"] == 0
    assert report["priority_counts"]["critical"] == 0
    assert [row["site"] for row in report["by_site"]] == ["SITE-01"]
    assert report["beyond_max_age"] == []
    status, report = _report(run, "--site", "SITE-02")
    assert status == 1
    assert report["open_count"] == 1
    assert report["exposure_cents"] == 20000
    assert report["beyond_max_age"] == ["WO-C"]


def test_site_rollup_ties_break_by_count_then_code(run: Runner) -> None:
    _site(run, "SITE-01")
    _site(run, "SITE-02")
    _site(run, "SITE-03")
    _asset(run, "PV-01", site="SITE-01")
    _asset(run, "PV-02", site="SITE-02")
    _asset(run, "PV-03", site="SITE-03")
    # All oldest ages 30; SITE-02 has two orders, the rest one.
    _work(run, "WO-A", asset="PV-01", start="2026-03-02")
    _work(run, "WO-B", asset="PV-02", start="2026-03-02")
    _work(run, "WO-C", asset="PV-02", start="2026-03-25")
    _work(run, "WO-D", asset="PV-03", start="2026-03-02")
    _status, report = _report(run)
    assert [row["site"] for row in report["by_site"]] == [
        "SITE-02",
        "SITE-01",
        "SITE-03",
    ]


# ---------------------------------------------------------------- oldest list


def test_oldest_limit_defaults_to_ten_and_truncates(run: Runner) -> None:
    _seeded(run)
    for index in range(12):
        # Ages 12 down to 1: WO-00 oldest, WO-11 youngest.
        _work(run, f"WO-{index:02d}", start=f"2026-03-{20 + index:02d}")
    _status, report = _report(run)
    assert report["open_count"] == 12
    assert len(report["items"]) == 12
    assert len(report["oldest_items"]) == 10
    assert report["oldest_items"][0]["code"] == "WO-00"
    assert report["oldest_items"][-1]["code"] == "WO-09"
    _status, report = _report(run, "--oldest", "3")
    assert report["oldest_limit"] == 3
    assert [row["code"] for row in report["oldest_items"]] == ["WO-00", "WO-01", "WO-02"]
    # The full item list is never truncated, only the chase list.
    assert len(report["items"]) == 12


def test_oldest_zero_lists_none_but_counts_hold(run: Runner) -> None:
    _seeded(run)
    _work(run, "WO-01", start="2025-12-31")
    status, report = _report(run, "--oldest", "0")
    assert status == 1
    assert report["oldest_items"] == []
    assert report["open_count"] == 1
    assert report["oldest_code"] == "WO-01"
    assert report["beyond_max_age"] == ["WO-01"]


def test_oldest_ties_break_by_code(run: Runner) -> None:
    _seeded(run)
    _work(run, "WO-ZULU", start="2026-03-02")
    _work(run, "WO-ALPHA", start="2026-03-02")
    _work(run, "WO-MIKE", start="2026-03-02")
    _status, report = _report(run)
    assert [row["code"] for row in report["items"]] == [
        "WO-ALPHA",
        "WO-MIKE",
        "WO-ZULU",
    ]
    assert report["oldest_code"] == "WO-ALPHA"
    assert _bands(report)["8_30"]["oldest_code"] == "WO-ALPHA"


def test_beyond_list_is_oldest_first(run: Runner) -> None:
    _seeded(run)
    _work(run, "WO-91", start="2025-12-31")
    _work(run, "WO-120", start="2025-12-02")
    _work(run, "WO-30", start="2026-03-02")
    status, report = _report(run, "--max-age-days", "30")
    assert status == 1
    # Age exactly 30 is not beyond a 30-day ceiling.
    assert report["beyond_max_age"] == ["WO-120", "WO-91"]
    assert report["beyond_max_age_count"] == 2
    assert _bands(report)["over_90"]["beyond_max_age_count"] == 2
    assert _bands(report)["8_30"]["beyond_max_age_count"] == 0


# ---------------------------------------------------------------- validation / surface


@pytest.mark.parametrize(
    "as_of",
    ["2026-13-01", "2026-02-30", "01-04-2026", "tomorrow", "2026/04/01"],
)
def test_bad_as_of_date_is_a_validation_error(run: Runner, as_of: str) -> None:
    status, payload, _ = run("work", "backlog", "--as-of", as_of)
    assert status == 2
    assert payload["error"] == "bad_date"  # type: ignore[index]


def test_as_of_is_required(run: Runner) -> None:
    with pytest.raises(SystemExit):
        run("work", "backlog")


def test_text_rendering_names_headline_bands_and_oldest(run: Runner) -> None:
    _seeded(run)
    _work(run, "WO-OLD", start="2025-12-31", end="2026-01-15", priority="critical")
    _cost(run, "COST-01", "WO-OLD", "200.00")
    _work(run, "WO-NEW", start="2026-03-25")
    status, _payload, text = run("work", "backlog", "--as-of", AS_OF, as_json=False)
    assert status == 1
    assert "fleet backlog as of 2026-04-01: 2 open" " (open 2, in progress 0, on hold 0)" in text
    assert "oldest 91d" in text
    assert "exposure 200.00 USD (estimated 200.00 USD)" in text
    assert "1 overdue, 1 unpriced, 1 beyond 90d" in text
    assert "over_90" in text
    assert "SITE-01" in text
    assert "beyond 90d: WO-OLD" in text
    assert (
        "oldest WO-OLD on PV-01 at SITE-01: 91d (over_90, open, critical)"
        " since 2025-12-31T00:00:00Z exposure 200.00 USD overdue 76d" in text
    )


def test_text_rendering_empty_fleet(run: Runner) -> None:
    status, _payload, text = run("work", "backlog", "--as-of", AS_OF, as_json=False)
    assert status == 0
    assert "fleet backlog as of 2026-04-01: 0 open" in text
    assert "beyond 90d:" not in text
    assert "oldest WO-" not in text


def test_leaf_is_a_documented_read() -> None:
    leaves = leaf_commands(build_parser())
    assert "work backlog" in leaves
    assert "work backlog" not in MUTATING
    docs = Path("docs/commands.md").read_text(encoding="utf-8")
    assert "`work backlog --as-of DATE [--site SITE]" in docs


def test_report_is_read_only(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _work(run, "WO-01", start="2025-12-31")
    _cost(run, "COST-01", "WO-01", "10.00")
    with Store(db_path) as store:
        before = {
            table: store.fetch_one(f"SELECT COUNT(*) AS n FROM {table}")["n"]  # noqa: S608
            for table in ("work_orders", "cost_entries", "audit_log")
        }
        report = work_backlog.backlog_report(store, as_of=parse_day(AS_OF))
        after = {
            table: store.fetch_one(f"SELECT COUNT(*) AS n FROM {table}")["n"]  # noqa: S608
            for table in ("work_orders", "cost_entries", "audit_log")
        }
    assert report["open_count"] == 1
    assert before == after


def test_queries_do_not_grow_with_backlog(run: Runner, db_path: Path) -> None:
    for index in range(1, 6):
        _site(run, f"SITE-{index:02d}")
        _asset(run, f"PV-{index:02d}", site=f"SITE-{index:02d}")
        for order in range(3):
            code = f"WO-{index}{order}"
            _work(run, code, asset=f"PV-{index:02d}", start="2026-03-02")
            _cost(run, f"COST-{index}{order}", code, "10.00")
    with Store(db_path) as store:
        statements: list[str] = []
        store.conn.set_trace_callback(statements.append)
        try:
            report = work_backlog.backlog_report(store, as_of=parse_day(AS_OF))
            scoped = work_backlog.backlog_report(store, as_of=parse_day(AS_OF), site_code="SITE-01")
        finally:
            store.conn.set_trace_callback(None)
    selects = [s for s in statements if s.lstrip().upper().startswith("SELECT")]
    assert report["open_count"] == 15
    assert len(report["by_site"]) == 5  # type: ignore[arg-type]
    assert scoped["open_count"] == 3
    # One batched query fleet-wide, plus one site lookup when scoped,
    # however many sites, assets, orders or cost entries exist.
    assert len(selects) == 3


def test_direct_report_defaults_match_cli(run: Runner, db_path: Path) -> None:
    _seeded(run)
    _work(run, "WO-01", start="2026-01-01")
    with Store(db_path) as store:
        report = work_backlog.backlog_report(store, as_of=parse_day(AS_OF))
    assert report["max_age_days"] == work_backlog.DEFAULT_MAX_AGE_DAYS == 90
    assert report["oldest_limit"] == work_backlog.DEFAULT_OLDEST_LIMIT == 10
    assert report["attention_required"] is False
    assert work_backlog.BANDS[0] == ("0_7", 0, 7)
    assert work_backlog.BANDS[-1] == ("over_90", 91, None)
    assert work_backlog.OPEN_STATUSES == ("open", "in_progress", "on_hold")


# ---------------------------------------------------------------- reconciliation


def test_every_grouping_reconciles_to_the_totals(run: Runner) -> None:
    _site(run, "SITE-01")
    _site(run, "SITE-02")
    _asset(run, "PV-01", site="SITE-01")
    _asset(run, "WT-01", site="SITE-02")
    seed = (
        ("WO-A", "PV-01", "2026-04-01", "low", "preventive", "10.00"),
        ("WO-B", "PV-01", "2026-03-02", "high", "corrective", "20.00"),
        ("WO-C", "WT-01", "2026-01-31", "critical", "corrective", "30.00"),
        ("WO-D", "WT-01", "2025-12-31", "normal", "upgrade", None),
    )
    for code, asset, start, priority, kind, amount in seed:
        _work(run, code, asset=asset, start=start, priority=priority, kind=kind)
        if amount is not None:
            _cost(run, f"COST-{code}", code, amount)
    _move_status(run, "WO-B", "in_progress")
    _move_status(run, "WO-C", "in_progress")
    _move_status(run, "WO-C", "on_hold")
    status, report = _report(run)
    assert status == 1
    assert report["open_count"] == 4
    assert report["exposure_cents"] == 6000
    for key in ("bands", "by_status", "by_priority", "by_kind", "by_site", "by_asset"):
        rows = report[key]
        assert sum(row["count"] for row in rows) == 4, key
        assert sum(row["exposure_cents"] for row in rows) == 6000, key
        assert sum(row["estimated_cents"] for row in rows) == 6000, key
        assert sum(row["unpriced_count"] for row in rows) == 1, key
        assert sum(row["beyond_max_age_count"] for row in rows) == 1, key
    # Band cross-counts reconcile with the headline counts too.
    for status_name in ("open", "in_progress", "on_hold"):
        assert (
            sum(row["status_counts"][status_name] for row in report["bands"])
            == report["status_counts"][status_name]
        )
    for priority in ("low", "normal", "high", "critical"):
        assert (
            sum(row["priority_counts"][priority] for row in report["bands"])
            == report["priority_counts"][priority]
        )
    assert sum(row["share_bp"] for row in report["bands"]) == 10000


def test_oldest_items_are_the_head_of_the_item_list(run: Runner) -> None:
    _seeded(run)
    for code, start in (
        ("WO-A", "2026-03-25"),
        ("WO-B", "2026-01-01"),
        ("WO-C", "2026-03-02"),
    ):
        _work(run, code, start=start)
    _status, report = _report(run, "--oldest", "2")
    assert report["oldest_items"] == report["items"][:2]
    assert [row["code"] for row in report["oldest_items"]] == ["WO-B", "WO-C"]


def test_band_cross_counts_cover_status_and_priority(run: Runner) -> None:
    _seeded(run)
    # Three orders in 8_30 with distinct status/priority pairs.
    _work(run, "WO-A", start="2026-03-24", priority="low")
    _work(run, "WO-B", start="2026-03-12", priority="high")
    _move_status(run, "WO-B", "in_progress")
    _work(run, "WO-C", start="2026-03-02", priority="high")
    _move_status(run, "WO-C", "in_progress")
    _move_status(run, "WO-C", "on_hold")
    _status, report = _report(run)
    band = _bands(report)["8_30"]
    assert band["count"] == 3
    assert band["status_counts"] == {"open": 1, "in_progress": 1, "on_hold": 1}
    assert band["priority_counts"] == {
        "low": 1,
        "normal": 0,
        "high": 2,
        "critical": 0,
    }
    assert band["share_bp"] == 10000
    assert band["oldest_code"] == "WO-C"


def test_on_hold_and_in_progress_breach_like_open(run: Runner) -> None:
    _seeded(run)
    _work(run, "WO-HOLD", start="2025-12-31")
    _move_status(run, "WO-HOLD", "in_progress")
    _move_status(run, "WO-HOLD", "on_hold")
    _work(run, "WO-PROG", start="2025-12-02")
    _move_status(run, "WO-PROG", "in_progress")
    status, report = _report(run)
    assert status == 1
    assert report["beyond_max_age"] == ["WO-PROG", "WO-HOLD"]
    by_status = _rows(report, "by_status", "status")
    assert by_status["on_hold"]["beyond_max_age_count"] == 1
    assert by_status["in_progress"]["beyond_max_age_count"] == 1
    assert by_status["open"]["beyond_max_age_count"] == 0


def test_leap_day_counts_in_age(run: Runner) -> None:
    _seeded(run)
    _work(run, "WO-LEAP", start="2024-02-28")
    status, payload, _ = run("work", "backlog", "--as-of", "2024-03-01")
    assert status == 0
    report = payload["work_backlog"]  # type: ignore[index]
    # 2024 is a leap year: Feb 28 -> Feb 29 -> Mar 1 is two days.
    assert report["items"][0]["age_days"] == 2
    assert report["items"][0]["band"] == "0_7"


def test_age_uses_the_calendar_date_not_the_clock(run: Runner) -> None:
    _seeded(run)
    status, payload, _ = run(
        "work",
        "add",
        "WO-LATE-DAY",
        "--asset",
        "PV-01",
        "--title",
        "Late start",
        "--scheduled-start",
        "2026-03-25T23:59:59Z",
        "--scheduled-end",
        "2026-03-31T23:59:59Z",
    )
    assert status == 0, payload
    _status, report = _report(run)
    item = report["items"][0]
    # Whole calendar days: Mar 25 to Apr 1 is 7 however late in the
    # day the start falls, and a Mar 31 end is one day overdue.
    assert item["age_days"] == 7
    assert item["days_overdue"] == 1
    assert item["overdue"] is True


def test_as_of_before_everything_ages_nothing(run: Runner) -> None:
    _seeded(run)
    _work(run, "WO-A", start="2026-03-25", end="2026-03-29")
    _work(run, "WO-B", start="2026-01-01")
    _cost(run, "COST-01", "WO-B", "10.00")
    status, payload, _ = run("work", "backlog", "--as-of", "2025-01-01")
    assert status == 0
    report = payload["work_backlog"]  # type: ignore[index]
    assert report["open_count"] == 2
    assert report["future_dated_count"] == 2
    assert report["overdue_count"] == 0
    assert report["oldest_age_days"] == 0
    assert report["exposure_cents"] == 1000
    assert _bands(report)["0_7"]["count"] == 2


def test_multiple_estimates_sum_per_order(run: Runner) -> None:
    _seeded(run)
    _work(run, "WO-01", start="2026-03-02")
    _cost(run, "COST-01", "WO-01", "10.00", kind="labour")
    _cost(run, "COST-02", "WO-01", "2.50", kind="parts")
    _cost(run, "COST-03", "WO-01", "0.25", kind="travel")
    _status, report = _report(run)
    item = report["items"][0]
    assert item["estimated_cents"] == 1275
    assert item["exposure_usd"] == "12.75"
    assert item["cost_entries"] == 3
    assert report["estimated_usd"] == "12.75"
